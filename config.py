"""Общие настройки проекта Yoursanctuary Growth.

Все секреты читаются только из .env, который исключён из git.
"""
from __future__ import annotations

import os
import re
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, List

BASE_DIR = Path(__file__).resolve().parent
ENV_PATH = BASE_DIR / ".env"


def _parse_env_file(path: Path) -> None:
    """Минимальный запасной парсер .env, если python-dotenv не установлен."""
    if not path.exists():
        return
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except OSError:
        return
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if not key or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            quote = value[0]
            value = value[1:-1]
            if quote == '"':
                value = value.replace("\\n", "\n").replace("\\r", "\r")
        else:
            value = re.sub(r"\s+#.*$", "", value).strip()
        # Уже заданные переменные окружения имеют приоритет.
        os.environ.setdefault(key, value)


def load_env() -> None:
    """Загружает .env один раз, не перезаписывая переменные окружения."""
    if not ENV_PATH.exists():
        return
    try:
        from dotenv import load_dotenv  # type: ignore

        load_dotenv(dotenv_path=ENV_PATH, override=False, encoding="utf-8")
    except ImportError:
        _parse_env_file(ENV_PATH)


def env(name: str, default: str = "") -> str:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip()


def env_int(name: str, default: int) -> int:
    try:
        return int(env(name, str(default)))
    except (TypeError, ValueError):
        return default


def env_float(name: str, default: float) -> float:
    try:
        return float(env(name, str(default)).replace(",", "."))
    except (TypeError, ValueError):
        return default


def env_bool(name: str, default: bool = False) -> bool:
    raw = env(name, "1" if default else "0").lower()
    return raw in {"1", "true", "yes", "on", "да", "истина"}


def env_list(name: str, default: Iterable[str] = ()) -> List[str]:
    raw = env(name)
    if not raw:
        return [item for item in default if item]
    return [item.strip() for item in raw.split(",") if item.strip()]


def db_path() -> Path:
    raw = env("GROWTH_DB_PATH", str(BASE_DIR / "state" / "growth.db"))
    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = BASE_DIR / path
    return path


def cloudflare_credentials() -> tuple[str, str] | None:
    account = env("CLOUDFLARE_ACCOUNT_ID")
    token = env("CLOUDFLARE_API_TOKEN")
    if not re.fullmatch(r"[0-9a-fA-F]{32}", account) or not token:
        return None
    return account, token


def ensure_runtime_dirs() -> None:
    (BASE_DIR / "logs").mkdir(parents=True, exist_ok=True)
    (BASE_DIR / "state").mkdir(parents=True, exist_ok=True)


def mask_secret(value: str) -> str:
    if not value:
        return "не задан"
    if len(value) <= 8:
        return "***"
    return f"{value[:4]}…{value[-4:]}"


BASE_RUN_LIMITS = {
    "max_tasks": 3,
    "max_ms": 40 * 60 * 1000,
    # A Reels cycle is ~33-69k tokens; leave room for one targeted repair.
    "token_budget": 80000,
    "max_daily_tokens": 150000,
}


def run_limits_at(now: datetime | None = None) -> dict:
    """Owner-authorized, dated override; missing/invalid/expired policy uses baseline."""
    limits = dict(BASE_RUN_LIMITS)
    try:
        policy = json.loads((BASE_DIR / "agent" / "temporary-token-budget.json").read_text())
        start = datetime.fromisoformat(policy["starts_at"].replace("Z", "+00:00"))
        end = datetime.fromisoformat(policy["expires_at"].replace("Z", "+00:00"))
        now = now if now is not None else datetime.now(timezone.utc)
        if start <= now < end and 0 < (end - start).total_seconds() <= 86400:
            # Owner-approved one-day exception for the 2026-12-17 UTC test:
            # cover already spent tokens without changing the permanent base.
            owner_test_window = (
                policy["starts_at"] == "2026-12-17T22:00:00Z"
                and policy["expires_at"] == "2026-12-18T00:00:00Z"
            )
            for key in ("token_budget", "max_daily_tokens"):
                ceiling = 2 * BASE_RUN_LIMITS[key]
                if key == "max_daily_tokens" and owner_test_window:
                    ceiling = 800000
                if type(policy[key]) is not int or not BASE_RUN_LIMITS[key] <= policy[key] <= ceiling:
                    return dict(BASE_RUN_LIMITS)
            limits.update(token_budget=policy["token_budget"], max_daily_tokens=policy["max_daily_tokens"])
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    return limits


# Snapshot at worker startup. New runs after expiry use the original caps.
RUN_LIMITS = run_limits_at()


def model_routing_config(
    *,
    has_deepseek: bool | None = None,
    has_openai: bool | None = None,
    has_gemini: bool | None = None,
) -> dict:
    """Конфигурация разведения моделей и жёстких лимитов токенов."""
    if has_deepseek is None:
        has_deepseek = bool(env("DEEPSEEK_API_KEY"))
    if has_openai is None:
        has_openai = bool(env("OPENAI_API_KEY"))
    if has_gemini is None:
        has_gemini = bool(env("GEMINI_FREE_API_KEY"))

    default_light = (
        "deepseek-chat"
        if (has_deepseek or not has_openai)
        else (env("OPENAI_MODEL", "gpt-4o-mini") or "gpt-4o-mini")
    )
    default_strong = (
        env("OPENAI_STRONG_MODEL", "gpt-4o")
        if has_openai
        else env("DEEPSEEK_STRONG_MODEL", "deepseek-reasoner")
    )
    default_vision = (
        env("OPENAI_VISION_MODEL", "gpt-4o-mini")
        if has_openai
        else (env("GEMINI_VISION_MODEL", "gemini-2.5-flash") if has_gemini else "")
    )
    return {
        "light_model": env("AI_MODEL_LIGHT", default_light),
        "strong_model": env("AI_MODEL_STRONG", default_strong),
        "vision_model": env("AI_MODEL_VISION", default_vision),
        "token_budget": int(RUN_LIMITS["token_budget"]),
        "max_daily_tokens": int(RUN_LIMITS["max_daily_tokens"]),
        "max_tokens_route": max(150, min(600, env_int("AI_MAX_TOKENS_ROUTE", 350))),
        "max_tokens_light": max(200, min(1500, env_int("AI_MAX_TOKENS_LIGHT", 900))),
        "max_tokens_strong": max(300, min(8000, env_int("AI_MAX_TOKENS_STRONG", 4000 if not has_openai else 1600))),
        "max_tokens_vision": max(200, min(1000, env_int("AI_MAX_TOKENS_VISION", 550))),
    }
