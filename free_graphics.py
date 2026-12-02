"""Cloudflare Workers AI backgrounds, restricted to the Workers Free plan."""
from __future__ import annotations

import argparse
import base64
import binascii
import io
import logging
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile

import requests
from PIL import Image

from config import cloudflare_credentials, db_path, load_env
from db import GrowthDB

MODEL = "@cf/black-forest-labs/flux-1-schnell"
API = "https://api.cloudflare.com/client/v4/accounts"
FREE_NEURONS_PER_DAY = 10_000
BOT_ATTEMPTS_PER_DAY = 20
MAX_IMAGE_BYTES = 8 * 1024 * 1024
log = logging.getLogger(__name__)


def _request(method: str, credentials: tuple[str, str], path: str, **kwargs):
    account, token = credentials
    return requests.request(
        method, f"{API}/{account}/{path}",
        headers={"Authorization": f"Bearer {token}"},
        allow_redirects=False, timeout=(5, 45), **kwargs,
    )


def _workers_free(credentials: tuple[str, str]) -> bool:
    """Workers Free is the default when there is no Workers subscription."""
    response = _request("GET", credentials, "subscriptions")
    if response.status_code != 200:
        return False
    data = response.json()
    if not isinstance(data, dict) or data.get("success") is not True:
        return False
    subscriptions = data.get("result")
    if not isinstance(subscriptions, list):
        return False
    pagination = data.get("result_info") or {}
    if pagination.get("page", 1) != 1 or pagination.get("total_count", len(subscriptions)) != len(subscriptions):
        return False
    for subscription in subscriptions:
        plan = subscription.get("rate_plan") or {}
        plan_id = str(plan.get("id") or "").lower()
        plan_name = str(plan.get("public_name") or "").lower()
        if not plan_id:
            return False
        if "worker" in plan_id or "worker" in plan_name:
            if plan_id != "workers_free" or subscription.get("price", 0) != 0 or plan.get("is_contract"):
                return False
    return True


def _utc_day() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def _quota_key(day: str) -> str:
    return f"workers_ai_attempts:{day}"


def _quota_db() -> GrowthDB:
    db = GrowthDB(db_path())
    db.init()
    return db


def check_quota() -> dict:
    """Check the plan and bot's daily budget without sending an inference."""
    quota = {
        "allowed": False,
        "reason": "credentials_missing",
        "free_neurons_per_day": FREE_NEURONS_PER_DAY,
        "account_neurons_remaining": None,
        "bot_attempts_remaining": 0,
    }
    credentials = cloudflare_credentials()
    if not credentials:
        return quota
    try:
        if not _workers_free(credentials):
            return {**quota, "reason": "workers_free_unconfirmed"}
        date = _utc_day()
        db = _quota_db()
        if db.get_meta(f"workers_ai_exhausted:{date}"):
            return {**quota, "reason": "account_quota_exhausted", "account_neurons_remaining": 0}
        remaining = BOT_ATTEMPTS_PER_DAY - int(db.get_meta(_quota_key(date)) or 0)
    except (requests.RequestException, ValueError, AttributeError, TypeError, OSError, sqlite3.Error):
        return {**quota, "reason": "quota_check_failed"}
    if remaining <= 0:
        return {**quota, "reason": "bot_quota_exhausted"}
    return {**quota, "allowed": True, "reason": "workers_free", "bot_attempts_remaining": remaining}


def available() -> bool:
    return check_quota()["allowed"]


def _reserve_attempt(db: GrowthDB, date: str) -> bool:
    with db.connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if conn.execute("SELECT 1 FROM meta WHERE key = ?", (f"workers_ai_exhausted:{date}",)).fetchone():
            return False
        key = _quota_key(date)
        row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        attempts = int(row["value"]) if row else 0
        if attempts >= BOT_ATTEMPTS_PER_DAY:
            return False
        conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)", (key, str(attempts + 1)))
        return True


def _load_image(source) -> Image.Image:
    with Image.open(source, formats=["JPEG", "PNG", "WEBP"]) as image:
        if min(image.size) < 256 or max(image.size) > 4096 or getattr(image, "is_animated", False):
            raise ValueError("Unexpected Workers AI image dimensions")
        image.verify()
    if hasattr(source, "seek"):
        source.seek(0)
    with Image.open(source, formats=["JPEG", "PNG", "WEBP"]) as image:
        return image.convert("RGB")


def validate_image(path: str | Path) -> bool:
    try:
        path = Path(path)
        if path.stat().st_size > MAX_IMAGE_BYTES:
            return False
        _load_image(path)
        return True
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        return False


def generate_image(prompt: str, output_path: str | Path) -> Path | None:
    """Generate one background. Return None when the local fallback is needed."""
    prompt = prompt.strip()
    if not prompt or len(prompt) > 2048:
        raise ValueError("Workers AI image prompt must contain 1–2048 characters")
    quota = check_quota()
    if not quota["allowed"]:
        log.info("Workers AI skipped: %s", quota["reason"])
        return None
    credentials = cloudflare_credentials()
    if credentials is None:
        return None
    output_path = Path(output_path)
    temp_path = None
    try:
        db, date = _quota_db(), _utc_day()
        if not _reserve_attempt(db, date):
            return None
        response = _request("POST", credentials, f"ai/run/{MODEL}", json={"prompt": prompt, "steps": 4})
        if len(response.content) > MAX_IMAGE_BYTES * 2:
            raise ValueError("Workers AI response exceeds the limit")
        data = response.json()
        if response.status_code != 200 or data.get("success") is not True:
            if any(error.get("code") == 3036 for error in data.get("errors", [])):
                db.set_meta(f"workers_ai_exhausted:{date}", "1")
            log.warning("Workers AI inference unavailable (HTTP %s)", response.status_code)
            return None
        encoded = data["result"]["image"]
        raw = base64.b64decode(encoded, validate=True)
        if len(raw) > MAX_IMAGE_BYTES:
            raise ValueError("Workers AI image exceeds the limit")
        image = _load_image(io.BytesIO(raw))
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=output_path.parent, delete=False) as temporary:
            temp_path = Path(temporary.name)
            image.save(temporary, "PNG")
        if not validate_image(temp_path):
            return None
        temp_path.replace(output_path)
        return output_path
    except (requests.RequestException, KeyError, AttributeError, TypeError, ValueError,
            binascii.Error, OSError, SyntaxError, Image.DecompressionBombError, sqlite3.Error):
        log.warning("Workers AI inference or image validation failed")
        return None
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify Workers Free and optionally generate a test texture.")
    parser.add_argument("--smoke", type=Path, metavar="PNG")
    args = parser.parse_args()
    load_env()
    quota = check_quota()
    print(f"WORKERS_AI_QUOTA {quota}")
    if not quota["allowed"]:
        return 1
    if args.smoke:
        output = generate_image(
            "A close-up of an empty matte charcoal wall in dim soft light. Texture only. "
            "No words, symbols, lettering, logos or objects.",
            args.smoke,
        )
        if output is None or not validate_image(output):
            print(f"WORKERS_AI_SMOKE_FAILED {check_quota()}")
            return 1
        print(f"WORKERS_AI_SMOKE_OK {check_quota()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
