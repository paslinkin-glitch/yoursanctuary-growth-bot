"""Клиенты ИИ, роутер моделей по ролям и жёсткий учёт usage.total_tokens."""
from __future__ import annotations

import base64
import json
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

import requests

from config import RUN_LIMITS, env, model_routing_config

log = logging.getLogger(__name__)


class DeepSeekError(RuntimeError):
    pass


class TokenBudgetExceeded(DeepSeekError):
    """Останавливает вызовы ИИ при достижении RUN_LIMITS.token_budget."""


def extract_json_object(text: str) -> Dict[str, Any]:
    """Достаёт первый JSON-объект из ответа модели."""
    raw = (text or "").strip()
    tick = chr(96)
    if raw.startswith(tick * 3):
        raw = raw.lstrip(tick)
        if raw.startswith("json"):
            raw = raw[4:]
    if raw.endswith(tick * 3):
        raw = raw.rstrip(tick)
    raw = raw.strip()
    start = raw.find("{")
    end = raw.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise DeepSeekError("в ответе модели нет JSON-объекта")
    candidate = raw[start : end + 1]
    try:
        data = json.loads(candidate)
    except json.JSONDecodeError as exc:
        raise DeepSeekError(f"не удалось разобрать JSON модели: {exc}") from None
    if not isinstance(data, dict):
        raise DeepSeekError("Модель вернула JSON не в виде объекта")
    return data


@dataclass(frozen=True)
class AIUsage:
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    model: str
    provider: str
    role: str
    estimated: bool = False
    stage: str = ""
    attempt: int = 0

    def as_dict(self) -> Dict[str, Any]:
        return {
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.total_tokens,
            "model": self.model,
            "provider": self.provider,
            "role": self.role,
            "estimated": self.estimated,
            "stage": self.stage,
            "attempt": self.attempt,
        }


@dataclass(frozen=True)
class AIResult:
    text: str
    usage: AIUsage


@dataclass
class TokenBudgetTracker:
    """Строгий трекер токенов на запуск и на сутки (без tokens_used: null)."""

    run_budget: int = RUN_LIMITS["token_budget"]
    daily_budget: int = RUN_LIMITS["max_daily_tokens"]
    daily_used_start: int = 0
    used_tokens: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    history: List[Dict[str, Any]] = field(default_factory=list)

    def remaining_run_tokens(self) -> int:
        return max(0, int(self.run_budget) - int(self.used_tokens))

    def remaining_daily_tokens(self) -> int:
        return max(0, int(self.daily_budget) - int(self.daily_used_start) - int(self.used_tokens))

    def ensure_available(self, min_reserve: int = 150) -> None:
        if self.used_tokens >= self.run_budget or self.remaining_run_tokens() < min_reserve:
            raise TokenBudgetExceeded(
                f"Исчерпан лимит токенов запуска ({self.used_tokens}/{self.run_budget}); "
                f"нужно ещё {int(min_reserve)}, осталось {self.remaining_run_tokens()}"
            )
        if (
            self.daily_used_start + self.used_tokens >= self.daily_budget
            or self.remaining_daily_tokens() < min_reserve
        ):
            raise TokenBudgetExceeded(
                f"Исчерпан суточный лимит токенов ({self.daily_used_start + self.used_tokens}/{self.daily_budget}); "
                f"нужно ещё {int(min_reserve)}, осталось {self.remaining_daily_tokens()}"
            )

    def record(
        self,
        usage_payload: Optional[Dict[str, Any]],
        *,
        model: str,
        provider: str,
        role: str,
        prompt_text: str = "",
        completion_text: str = "",
        stage: str = "",
        attempt: int = 0,
    ) -> AIUsage:
        usage = usage_payload if isinstance(usage_payload, dict) else {}
        p_tok = usage.get("prompt_tokens")
        c_tok = usage.get("completion_tokens")
        t_tok = usage.get("total_tokens")
        if p_tok is None and "promptTokenCount" in usage:
            p_tok = usage.get("promptTokenCount")
        if c_tok is None and "candidatesTokenCount" in usage:
            c_tok = usage.get("candidatesTokenCount")
        if t_tok is None and "totalTokenCount" in usage:
            t_tok = usage.get("totalTokenCount")

        estimated = False
        if isinstance(t_tok, int) and t_tok >= 0:
            p_val = int(p_tok) if isinstance(p_tok, int) and p_tok >= 0 else 0
            c_val = int(c_tok) if isinstance(c_tok, int) and c_tok >= 0 else max(0, int(t_tok) - p_val)
            total_val = int(t_tok)
        elif isinstance(p_tok, int) and p_tok >= 0 and isinstance(c_tok, int) and c_tok >= 0:
            p_val = int(p_tok)
            c_val = int(c_tok)
            total_val = p_val + c_val
        else:
            estimated = True
            p_val = max(1, len(prompt_text) // 3)
            c_val = max(1, len(completion_text) // 3)
            total_val = p_val + c_val

        self.prompt_tokens += p_val
        self.completion_tokens += c_val
        self.used_tokens += total_val
        entry = AIUsage(
            prompt_tokens=p_val,
            completion_tokens=c_val,
            total_tokens=total_val,
            model=model,
            provider=provider,
            role=role,
            estimated=estimated,
            stage=stage or role,
            attempt=max(0, int(attempt)),
        )
        self.history.append(entry.as_dict())
        return entry

    def summary(self) -> Dict[str, Any]:
        by_stage: Dict[str, int] = {}
        for entry in self.history:
            key = str(entry.get("stage") or entry.get("role") or "other")
            by_stage[key] = by_stage.get(key, 0) + int(entry.get("total_tokens") or 0)
        return {
            "tokens_used": int(self.used_tokens),
            "prompt_tokens": int(self.prompt_tokens),
            "completion_tokens": int(self.completion_tokens),
            "token_budget": int(self.run_budget),
            "remaining_tokens": self.remaining_run_tokens(),
            "daily_tokens_used": int(self.daily_used_start + self.used_tokens),
            "daily_token_budget": int(self.daily_budget),
            "remaining_daily_tokens": self.remaining_daily_tokens(),
            "calls": len(self.history),
            "reserved_usd": round(getattr(self,"reserved_usd",0.0),6),
            "estimated_openai_usd": round(sum((e["prompt_tokens"]*(8 if e["model"]=="gpt-6.3-astra" else .4)+e["completion_tokens"]*(40 if e["model"]=="gpt-6.3-astra" else 1.6))/1_000_000 for e in self.history if e["provider"]=="openai"),6),
            "stage_totals": by_stage,
            "breakdown": list(self.history),
        }


class DeepSeekClient:
    def __init__(
        self,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
        base_url: Optional[str] = None,
        *,
        tracker: Optional[TokenBudgetTracker] = None,
        session: Optional[requests.Session] = None,
    ):
        self.api_key = (api_key if api_key is not None else env("DEEPSEEK_API_KEY")).strip()
        self.model = (model or env("DEEPSEEK_MODEL", "deepseek-chat")).strip()
        self.base_url = (
            base_url or env("DEEPSEEK_BASE_URL", "https://api.deepseek.com")
        ).rstrip("/")
        self.session = session or requests.Session()
        self.tracker = tracker or TokenBudgetTracker()
        self.last_usage: Optional[AIUsage] = None

    @property
    def available(self) -> bool:
        return bool(self.api_key)

    def chat_with_usage(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        temperature: float = 0.9,
        max_tokens: int = 800,
        timeout: int = 90,
        model_override: Optional[str] = None,
        role: str = "chat",
    ) -> AIResult:
        if not self.available:
            raise DeepSeekError("DEEPSEEK_API_KEY не задан")
        self.tracker.ensure_available(min_reserve=min(200, max(50, max_tokens // 4)))

        chosen_model = (model_override or self.model).strip()
        payload: Dict[str, Any] = {
            "model": chosen_model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "max_tokens": max_tokens,
            "stream": False,
        }
        if "reasoner" not in chosen_model.lower():
            payload["temperature"] = temperature

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        last_error = ""
        for attempt in range(3):
            try:
                response = self.session.post(
                    f"{self.base_url}/chat/completions",
                    headers=headers,
                    json=payload,
                    timeout=(15, timeout),
                )
            except requests.RequestException as exc:
                last_error = str(exc)
                if attempt < 2:
                    time.sleep(2 + attempt * 3)
                    continue
                raise DeepSeekError(f"Сеть DeepSeek недоступна: {last_error}") from None

            if response.status_code == 401:
                raise DeepSeekError("DeepSeek отклонил API-ключ (401). Проверьте DEEPSEEK_API_KEY.")
            if response.status_code == 402:
                raise DeepSeekError("На балансе DeepSeek недостаточно средств (402).")
            if response.status_code == 429 or response.status_code >= 500:
                last_error = f"HTTP {response.status_code}: {response.text[:180]}"
                if attempt < 2:
                    time.sleep(5 + attempt * 5)
                    continue
                raise DeepSeekError(f"DeepSeek временно недоступен: {last_error}") from None
            if response.status_code >= 400:
                raise DeepSeekError(
                    f"DeepSeek вернул HTTP {response.status_code}: {response.text[:300]}"
                )

            try:
                data = response.json()
                content = data["choices"][0]["message"]["content"]
            except (ValueError, KeyError, IndexError, TypeError):
                raise DeepSeekError("Неожиданный формат ответа DeepSeek") from None

            content = (content or "").strip()
            usage = self.tracker.record(
                data.get("usage"),
                model=chosen_model,
                provider="deepseek",
                role=role,
                prompt_text=system_prompt + user_prompt,
                completion_text=content,
            )
            self.last_usage = usage
            if not content:
                raise DeepSeekError("DeepSeek вернул пустой текст")
            return AIResult(text=content, usage=usage)

        raise DeepSeekError(last_error or "DeepSeek не ответил")

    def chat(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        temperature: float = 0.9,
        max_tokens: int = 800,
        timeout: int = 90,
    ) -> str:
        return self.chat_with_usage(
            system_prompt,
            user_prompt,
            temperature=temperature,
            max_tokens=max_tokens,
            timeout=timeout,
        ).text


LIGHT_ROLES = {"route", "draft", "rewrite", "stock_tags"}
STRONG_ROLES = {"qa_text", "complex"}


class ModelRouter:
    """Разводит лёгкие и сильные/vision модели с общим бюджетом токенов."""

    def __init__(
        self,
        *,
        deepseek_key: Optional[str] = None,
        openai_key: Optional[str] = None,
        gemini_key: Optional[str] = None,
        deepseek_base: Optional[str] = None,
        openai_base: Optional[str] = None,
        tracker: Optional[TokenBudgetTracker] = None,
        session: Optional[requests.Session] = None,
        routing: Optional[Dict[str, Any]] = None,
    ):
        self.deepseek_key = (deepseek_key if deepseek_key is not None else env("DEEPSEEK_API_KEY")).strip()
        self.openai_key = (openai_key if openai_key is not None else env("OPENAI_API_KEY")).strip()
        self.gemini_key = (gemini_key if gemini_key is not None else env("GEMINI_FREE_API_KEY")).strip()
        cfg = routing or model_routing_config(
            has_deepseek=bool(self.deepseek_key),
            has_openai=bool(self.openai_key),
            has_gemini=bool(self.gemini_key),
        )
        self.deepseek_base = (deepseek_base or env("DEEPSEEK_BASE_URL", "https://api.deepseek.com")).rstrip("/")
        self.openai_base = (openai_base or env("OPENAI_BASE_URL", "https://api.openai.com/v1")).rstrip("/")
        self.session = session or requests.Session()
        self.tracker = tracker or TokenBudgetTracker(
            run_budget=int(cfg["token_budget"]),
            daily_budget=int(cfg["max_daily_tokens"]),
        )
        self.light_model = str(cfg["light_model"])
        self.strong_model = str(cfg["strong_model"])
        self.vision_model = str(cfg["vision_model"])
        self.max_tokens_map = {
            "route": int(cfg["max_tokens_route"]),
            "stock_tags": int(cfg["max_tokens_route"]),
            "draft": int(cfg["max_tokens_light"]),
            "rewrite": int(cfg["max_tokens_light"]),
            "qa_text": int(cfg["max_tokens_strong"]),
            "complex": int(cfg["max_tokens_strong"]),
            "qa_vision": int(cfg["max_tokens_vision"]),
        }

    @property
    def has_text_model(self) -> bool:
        return bool(self.deepseek_key or self.openai_key or self.gemini_key)

    @property
    def has_vision_model(self) -> bool:
        return bool(self.openai_key or self.gemini_key)

    def _provider_for_model(self, model_name: str, prefer_strong: bool = False) -> tuple[str, str]:
        m = model_name.strip()
        low = m.lower()
        if "deepseek" in low and self.deepseek_key:
            return "deepseek", m
        if (low.startswith(("gpt-", "o1", "o3", "o4")) or "openai" in low) and self.openai_key:
            return "openai", m
        if "gemini" in low and self.gemini_key:
            return "gemini", m
        if prefer_strong:
            if self.openai_key:
                return "openai", env("OPENAI_STRONG_MODEL", "gpt-4o")
            if self.deepseek_key:
                return "deepseek", env("DEEPSEEK_STRONG_MODEL", "deepseek-reasoner")
            if self.gemini_key:
                return "gemini", env("GEMINI_STRONG_MODEL", "gemini-2.5-flash")
        else:
            if self.deepseek_key:
                return "deepseek", env("DEEPSEEK_MODEL", "deepseek-chat")
            if self.openai_key:
                return "openai", env("OPENAI_MODEL", "gpt-4o-mini")
            if self.gemini_key:
                return "gemini", env("GEMINI_LIGHT_MODEL", "gemini-2.5-flash")
        raise DeepSeekError("Не задан ни один ключ ИИ (DEEPSEEK_API_KEY / OPENAI_API_KEY / GEMINI_FREE_API_KEY)")

    def resolve_route(self, role: str) -> tuple[str, str, int]:
        if role not in self.max_tokens_map:
            raise ValueError(f"Неизвестная роль маршрутизатора: {role}")
        max_tok = self.max_tokens_map[role]
        if env("YS_ASTRA_REELS") == "1" and self.openai_key and role == "qa_text":
            return "openai", "gpt-4.1-mini", max_tok
        if role == "qa_vision":
            if self.openai_key:
                model = self.vision_model if "gpt" in self.vision_model.lower() else "gpt-4o-mini"
                return "openai", model, max_tok
            if self.gemini_key:
                model = self.vision_model if "gemini" in self.vision_model.lower() else "gemini-2.5-flash"
                return "gemini", model, max_tok
            raise DeepSeekError("Нет vision-ключа (OPENAI_API_KEY или GEMINI_FREE_API_KEY)")
        if role in STRONG_ROLES:
            # Стараемся использовать сильную модель (а при наличии обоих ключей — ещё и другой провайдер для QA).
            if role == "qa_text" and self.openai_key and self.deepseek_key:
                return "openai", env("OPENAI_STRONG_MODEL", "gpt-4o"), max_tok
            provider, model = self._provider_for_model(self.strong_model, prefer_strong=True)
            if role == "qa_text" and provider == "deepseek" and not self.openai_key:
                return "deepseek", env("DEEPSEEK_MODEL", "deepseek-chat") or "deepseek-chat", min(max_tok, 1200)
            return provider, model, max_tok
        provider, model = self._provider_for_model(self.light_model, prefer_strong=False)
        return provider, model, max_tok

    def _call_openai_compat(
        self,
        *,
        base_url: str,
        api_key: str,
        provider: str,
        model: str,
        role: str,
        messages: List[Dict[str, Any]],
        temperature: float,
        max_tokens: int,
        timeout: int,
        response_json: bool = False,
    ) -> AIResult:
        self.tracker.ensure_available(min_reserve=min(200, max(50, max_tokens // 4)))
        payload: Dict[str, Any] = {
            "model": model,
            "messages": messages,
            "max_tokens": max_tokens,
            "stream": False,
        }
        astra = model == "gpt-6.3-astra"
        hybrid = env("YS_ASTRA_REELS") == "1" and provider == "openai"
        if astra:
            payload.pop("max_tokens")
            payload["max_completion_tokens"] = max_tokens
            payload["reasoning_effort"] = "low"
        if not astra and not any(tag in model.lower() for tag in ("reasoner", "o1", "o3", "o4")):
            payload["temperature"] = temperature
        if response_json and provider == "openai":
            payload["response_format"] = {"type": "json_object"}

        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        last_error = ""
        if hybrid:
            # Conservative reservation before dispatch: UTF-8 text bytes + image token allowance.
            # Account-level credits remain the final limit; do not retry a possibly billed request.
            rates = {"gpt-6.3-astra": (8,40), "gpt-4.1-mini": (.4,1.6)}
            if model not in rates:
                raise DeepSeekError("Модель вне установленного бюджета")
            inp, out = rates[model]
            units = 64
            for m in messages:
                c = m["content"]
                units += len(c.encode("utf-8")) if isinstance(c,str) else sum(
                    len(p.get("text","").encode("utf-8")) if p["type"]=="text" else 4096 for p in c)
                units += 16
            reserve = (units*inp + max_tokens*out)/1_000_000
            spent = getattr(self.tracker,"reserved_usd",0.0)
            if spent + reserve > .60 or self.tracker.daily_used_start*40/1_000_000 + spent + reserve > 1.25:
                raise TokenBudgetExceeded("Достигнут денежный резерв запуска ($0.60) или суток ($1.25)")
            self.tracker.reserved_usd = spent + reserve
        for attempt in range(1 if hybrid else 2):
            try:
                response = self.session.post(
                    f"{base_url}/chat/completions",
                    headers=headers,
                    json=payload,
                    timeout=(15, timeout),
                )
            except requests.RequestException as exc:
                last_error = str(exc)
                if attempt == 0 and not hybrid:
                    time.sleep(2)
                    continue
                raise DeepSeekError(f"{provider} сеть недоступна: {last_error}") from None
            if response.status_code == 401:
                raise DeepSeekError(f"{provider} отклонил ключ (401)")
            if response.status_code == 402:
                raise DeepSeekError(f"{provider} недостаточно средств (402)")
            if response.status_code == 429 or response.status_code >= 500:
                last_error = f"HTTP {response.status_code}"
                if attempt == 0 and not hybrid:
                    time.sleep(3)
                    continue
                raise DeepSeekError(f"{provider} временно недоступен: {last_error}") from None
            if response.status_code >= 400:
                raise DeepSeekError(f"{provider} вернул HTTP {response.status_code}: {response.text[:250]}")

            try:
                data = response.json()
                content = str(data["choices"][0]["message"]["content"] or "").strip()
            except (ValueError, KeyError, IndexError, TypeError):
                raise DeepSeekError(f"Неожиданный формат ответа {provider}") from None
            prompt_len_hint = json.dumps(messages, ensure_ascii=False)[:4000]
            usage = self.tracker.record(
                data.get("usage"),
                model=model,
                provider=provider,
                role=role,
                prompt_text=prompt_len_hint,
                completion_text=content,
            )
            if not content:
                raise DeepSeekError(f"{provider} вернул пустой ответ")
            if hybrid:
                # Settle only a complete metered response. Keep the full reservation
                # on missing usage, network errors and ambiguous billing.
                bill = data.get("usage") or {}
                counts = [bill.get(k) for k in ("prompt_tokens", "completion_tokens", "total_tokens")]
                if (all(type(n) is int and n > 0 for n in counts)
                        and counts[0] + counts[1] == counts[2]):
                    actual = (counts[0] * inp + counts[1] * out) / 1_000_000
                    self.tracker.reserved_usd = spent + actual
            return AIResult(text=content, usage=usage)
        raise DeepSeekError(last_error or f"{provider} не ответил")

    def _call_gemini(
        self,
        *,
        model: str,
        role: str,
        system_prompt: str,
        parts: List[Dict[str, Any]],
        temperature: float,
        max_tokens: int,
        timeout: int,
        response_json: bool = False,
    ) -> AIResult:
        self.tracker.ensure_available(min_reserve=min(200, max(50, max_tokens // 4)))
        gen_cfg: Dict[str, Any] = {
            "temperature": temperature,
            "maxOutputTokens": max_tokens,
        }
        if response_json:
            gen_cfg["responseMimeType"] = "application/json"
        body = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": parts}],
            "generationConfig": gen_cfg,
        }
        response = self.session.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
            headers={"x-goog-api-key": self.gemini_key, "Content-Type": "application/json"},
            json=body,
            timeout=(10, timeout),
        )
        if response.status_code != 200:
            raise DeepSeekError(f"Gemini HTTP {response.status_code}: {response.text[:250]}")
        data = response.json()
        out_parts = data["candidates"][0]["content"]["parts"]
        text = "".join(p.get("text", "") for p in out_parts if not p.get("thought")).strip()
        usage = self.tracker.record(
            data.get("usageMetadata"),
            model=model,
            provider="gemini",
            role=role,
            prompt_text=system_prompt,
            completion_text=text,
        )
        if not text:
            raise DeepSeekError("Gemini вернул пустой ответ")
        return AIResult(text=text, usage=usage)

    def complete(
        self,
        role: str,
        system_prompt: str,
        user_prompt: str,
        *,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        response_json: bool = False,
        timeout: int = 90,
    ) -> AIResult:
        provider, model, default_max = self.resolve_route(role)
        tok_limit = int(max_tokens or default_max)
        temp = 0.2 if role in {"route", "stock_tags", "qa_text"} and temperature is None else (0.7 if temperature is None else temperature)

        if provider == "gemini":
            return self._call_gemini(
                model=model,
                role=role,
                system_prompt=system_prompt,
                parts=[{"text": user_prompt}],
                temperature=temp,
                max_tokens=tok_limit,
                timeout=timeout,
                response_json=response_json,
            )

        base_url = self.deepseek_base if provider == "deepseek" else self.openai_base
        api_key = self.deepseek_key if provider == "deepseek" else self.openai_key
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]
        try:
            return self._call_openai_compat(
                base_url=base_url,
                api_key=api_key,
                provider=provider,
                model=model,
                role=role,
                messages=messages,
                temperature=temp,
                max_tokens=tok_limit,
                timeout=timeout,
                response_json=response_json,
            )
        except DeepSeekError:
            # Если strong-модель DeepSeek (deepseek-reasoner) недоступна на аккаунте — fallback на light-модель.
            if provider == "deepseek" and model != "deepseek-chat":
                return self._call_openai_compat(
                    base_url=base_url,
                    api_key=api_key,
                    provider=provider,
                    model="deepseek-chat",
                    role=role,
                    messages=messages,
                    temperature=temp,
                    max_tokens=min(tok_limit, 1200),
                    timeout=timeout,
                    response_json=response_json,
                )
            raise

    def vision_check(
        self,
        system_prompt: str,
        user_prompt: str,
        image_paths: Sequence[Path | str],
        *,
        max_tokens: Optional[int] = None,
        timeout: int = 90,
    ) -> Optional[AIResult]:
        if not self.has_vision_model:
            return None
        provider, model, default_max = self.resolve_route("qa_vision")
        tok_limit = int(max_tokens or default_max)
        encoded: List[tuple[str, str]] = []
        for p in image_paths[:4]:
            path = Path(p)
            if not path.is_file():
                continue
            ext = path.suffix.lower()
            mime = "image/png" if ext == ".png" else ("image/webp" if ext == ".webp" else "image/jpeg")
            b64 = base64.b64encode(path.read_bytes()).decode("ascii")
            encoded.append((mime, b64))
        if not encoded:
            return None

        if provider == "openai":
            user_content: List[Dict[str, Any]] = [{"type": "text", "text": user_prompt}]
            for mime, b64 in encoded:
                user_content.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}", "detail": "high" if model == "gpt-6.3-astra" else "low"}})
            return self._call_openai_compat(
                base_url=self.openai_base,
                api_key=self.openai_key,
                provider="openai",
                model=model,
                role="qa_vision",
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_content},
                ],
                temperature=0.1,
                max_tokens=tok_limit,
                timeout=timeout,
                response_json=True,
            )

        parts: List[Dict[str, Any]] = [{"text": user_prompt}]
        for mime, b64 in encoded:
            parts.append({"inlineData": {"mimeType": mime, "data": b64}})
        return self._call_gemini(
            model=model,
            role="qa_vision",
            system_prompt=system_prompt,
            parts=parts,
            temperature=0.1,
            max_tokens=tok_limit,
            timeout=timeout,
            response_json=True,
        )
