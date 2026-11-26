"""Минимальный клиент DeepSeek API и разбор JSON-ответов."""
from __future__ import annotations

import json
import logging
import re
import time
from typing import Any, Dict, Optional

import requests

from config import env

log = logging.getLogger(__name__)


class DeepSeekError(RuntimeError):
    pass


def extract_json_object(text: str) -> Dict[str, Any]:
    """Достаёт первый JSON-объект из ответа модели."""
    raw = (text or "").strip()
    tick = chr(96)
    if raw.startswith(tick * 3):
        raw = raw[3:]
    if raw.endswith(tick * 3):
        raw = raw[:-3]
    raw = raw.strip()
    start = raw.find("{")
    end = raw.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise DeepSeekError("в ответе DeepSeek нет JSON-объекта")
    candidate = raw[start : end + 1]
    try:
        data = json.loads(candidate)
    except json.JSONDecodeError as exc:
        raise DeepSeekError(f"не удалось разобрать JSON DeepSeek: {exc}") from None
    if not isinstance(data, dict):
        raise DeepSeekError("DeepSeek вернул JSON не в виде объекта")
    return data


class DeepSeekClient:
    def __init__(
        self,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
        base_url: Optional[str] = None,
    ):
        self.api_key = (api_key if api_key is not None else env("DEEPSEEK_API_KEY")).strip()
        self.model = (model or env("DEEPSEEK_MODEL", "deepseek-chat")).strip()
        self.base_url = (
            base_url or env("DEEPSEEK_BASE_URL", "https://api.deepseek.com")
        ).rstrip("/")
        self.session = requests.Session()

    @property
    def available(self) -> bool:
        return bool(self.api_key)

    def chat(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        temperature: float = 0.9,
        max_tokens: int = 800,
        timeout: int = 90,
    ) -> str:
        if not self.available:
            raise DeepSeekError("DEEPSEEK_API_KEY не задан")

        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": False,
        }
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
            if not content:
                raise DeepSeekError("DeepSeek вернул пустой текст")
            return content

        raise DeepSeekError(last_error or "DeepSeek не ответил")
