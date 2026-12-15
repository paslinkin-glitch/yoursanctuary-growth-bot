"""Synchronize decisions made by the Cloudflare Telegram webhook with GrowthDB."""
from __future__ import annotations

import argparse
import hashlib
import hmac
from urllib.parse import urlsplit

import requests

from config import db_path, env, load_env
from db import GrowthDB
from telegram_client import TelegramAPI

AUDIENCE = "ys-growth-telegram-review"


def review_key(token: str, purpose: str) -> str:
    if not token:
        raise RuntimeError("TG_BOT_TOKEN required for review synchronization")
    return hmac.new(token.encode(), f"yoursanctuary-{purpose}-v1".encode(), hashlib.sha256).hexdigest()


class WebhookBridge:
    def __init__(self, url: str):
        parsed = urlsplit(url)
        if parsed.scheme != "https" or not parsed.hostname or parsed.path not in {"", "/"} or parsed.query or parsed.fragment:
            raise RuntimeError("Invalid review webhook URL")
        self.url = url.rstrip("/")
        self._token = ""

    @classmethod
    def from_env(cls):
        url = env("YS_REVIEW_WEBHOOK_URL")
        return cls(url) if url else None

    def _identity(self) -> str:
        if not self._token:
            url = env("ACTIONS_ID_TOKEN_REQUEST_URL")
            authorization = env("ACTIONS_ID_TOKEN_REQUEST_TOKEN")
            if not url or not authorization:
                raise RuntimeError("GitHub Actions OIDC is required for review synchronization")
            try:
                result = requests.get(
                    url, params={"audience": AUDIENCE},
                    headers={"Authorization": f"Bearer {authorization}"},
                    timeout=(5, 15), allow_redirects=False,
                )
                if result.status_code != 200:
                    raise RuntimeError(f"GitHub OIDC rejected the request (HTTP {result.status_code})")
                self._token = result.json()["value"]
            except (requests.RequestException, KeyError, ValueError):
                raise RuntimeError("GitHub OIDC identity could not be obtained") from None
        return self._token

    def _call(self, method: str, name: str, payload: dict | None = None) -> dict:
        headers = {"X-Review-Key": review_key(env("TG_BOT_TOKEN"), "review-bridge")}
        for attempt in range(2):
            try:
                if name == "configure":
                    headers["Authorization"] = f"Bearer {self._identity()}"
                result = requests.request(
                    method, f"{self.url}/internal/{name}", json=payload,
                    headers=headers,
                    timeout=(5, 15), allow_redirects=False,
                )
                if result.status_code == 403 and attempt == 0 and name == "configure":
                    self._token = ""
                    continue
                if result.status_code != 200:
                    raise RuntimeError(f"Review Worker {name} failed (HTTP {result.status_code})")
                return result.json()
            except (requests.RequestException, ValueError):
                raise RuntimeError(f"Review Worker {name} unavailable") from None
        raise RuntimeError(f"Review Worker {name} authorization failed")

    def register(self, items: list[tuple[str, str]]) -> None:
        for start in range(0, len(items), 100):
            self._call("POST", "register", {
                "items": [{"kind": kind, "item": item} for kind, item in items[start:start + 100]],
            })

    def activate(self, telegram: TelegramAPI, db: GrowthDB) -> None:
        if telegram.get_chat(telegram.admin_chat_id).get("type") != "private":
            raise RuntimeError("Telegram review needs a private administrator chat")
        key = review_key(telegram.token, "telegram-review")
        self._call("POST", "configure", {
            "admin": telegram.admin_chat_id, "secret": key,
            "bridge_key": review_key(telegram.token, "review-bridge"),
        })
        self.register(db.pending_review_items())
        expected = f"{self.url}/telegram"
        current = telegram.get_webhook_info().get("url")
        if current and current != expected:
            raise RuntimeError("A different Telegram webhook is already active")
        if current != expected:
            telegram.api_call("setWebhook", {
                "url": expected,
                "secret_token": key,
                "allowed_updates": '["callback_query"]',
                "drop_pending_updates": "false",
                "max_connections": 10,
            })
        if telegram.get_webhook_info().get("url") != expected:
            raise RuntimeError("Telegram has not confirmed the review webhook")
        print("WEBHOOK_ACTIVE")

    def enable_agent_messages(self, telegram: TelegramAPI) -> bool:
        """Enable new message delivery only after the live Worker reports the queue."""
        current = telegram.get_webhook_info()
        expected = self.url + "/telegram"
        if current.get("url") != expected:
            return False
        if set(current.get("allowed_updates") or []) == {"callback_query", "message"}:
            return True
        try:
            health = requests.get(self.url + "/health", timeout=(5, 15), allow_redirects=False)
            if health.status_code != 200 or health.json().get("agent_queue") is not True:
                return False
        except (requests.RequestException, ValueError):
            return False
        telegram.api_call("setWebhook", {
            "url": expected,
            "secret_token": review_key(telegram.token, "telegram-review"),
            "allowed_updates": '["callback_query","message"]',
            "drop_pending_updates": "false",
            "max_connections": 10,
        })
        verified = telegram.get_webhook_info()
        if verified.get("url") != expected or set(verified.get("allowed_updates") or []) != {"callback_query", "message"}:
            raise RuntimeError("Telegram did not confirm agent message routing")
        return True

    def sync(self, db: GrowthDB) -> dict:
        decisions = self._call("GET", "pending")["decisions"]
        if env("GITHUB_REF_NAME") != "main":
            decisions = [row for row in decisions if row["kind"] == "test"]
        if not decisions:
            return {"received": 0, "applied": 0}
        applied = sum(db.apply_webhook_decision(row) for row in decisions)
        # Acknowledge only after SQLite survives the runner. Both operations are idempotent.
        db.persist_cloud_state(env("GITHUB_REF_NAME"))
        self._call("POST", "ack", {"updates": [row["update_id"] for row in decisions]})
        return {"received": len(decisions), "applied": applied}


def main() -> int:
    parser = argparse.ArgumentParser(description="Manage the private Telegram review webhook")
    parser.add_argument("mode", choices=["activate", "probe", "sync"])
    args = parser.parse_args()
    load_env()
    bridge = WebhookBridge.from_env()
    if not bridge:
        raise RuntimeError("YS_REVIEW_WEBHOOK_URL required")
    db = GrowthDB(db_path())
    db.init()
    telegram = TelegramAPI(env("TG_BOT_TOKEN"), "", env("TG_ADMIN_CHAT_ID"))
    if args.mode == "activate":
        bridge.activate(telegram, db)
    elif args.mode == "probe":
        if telegram.get_chat(telegram.admin_chat_id).get("type") != "private":
            raise RuntimeError("Test destination must be private")
        from channel_poster import ChannelPoster
        import uuid
        poster = ChannelPoster(db, telegram=telegram)
        for label, choice in (("Утвердить", "yes"), ("Отклонить", "no")):
            if db.get_meta(f"webhook_probe:{choice}"):
                continue
            test_id = uuid.uuid4().hex
            db.set_meta(f"review_test:{test_id}", "pending")
            db.set_meta(f"webhook_probe:{choice}", test_id)
            poster._review_buttons(
                f"Проверка кнопок Growth Bot. На этой карточке нажми «{label}».",
                "test", test_id,
            )
        print("WEBHOOK_TEST_MESSAGES_SENT count=2")
    else:
        print("WEBHOOK_SYNC", bridge.sync(db))
        results = [db.get_meta("review_test:" + (db.get_meta(f"webhook_probe:{choice}") or ""))
                   for choice in ("yes", "no")]
        print(f"WEBHOOK_LIVE_TEST approve={results[0]} reject={results[1]}")
        if results != ["yes", "no"]:
            return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
