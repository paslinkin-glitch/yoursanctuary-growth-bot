"""Generate three v171 editorial previews in the cloud and write a report.

Run from the repository root (GitHub Actions supplies the secrets):

    python scripts/v171_cloud_preview.py

The script never publishes to Telegram. It writes ``reports/v171-preview.md``
so the workflow can commit the three texts back to the repository.
"""
from __future__ import annotations

import logging
import sys
import tempfile
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from config import BASE_DIR, env, load_env

load_env()

from ai_client import DeepSeekClient
from db import GrowthDB
from pixabay_editorial import (
    BRAND_NAME,
    CLICHE_PHRASES,
    EDITORIAL_URL,
    MAX_POST_CHARS,
    EditorialWriter,
    PixabayClient,
    PixabayPoster,
    _normalized_text,
    finalize_post,
    tag_supports_text,
)

log = logging.getLogger("v171-preview")
REPORT_PATH = BASE_DIR / "reports" / "v171-preview.md"


def _recent(db: GrowthDB, key: str) -> List[str]:
    raw = db.get_meta(key) or ""
    return [part.strip() for part in raw.split(",") if part.strip()]


def _header() -> List[str]:
    model = (
        f"OpenAI {env('OPENAI_MODEL', 'gpt-4o-mini')}"
        if env("OPENAI_API_KEY")
        else f"DeepSeek {env('DEEPSEEK_MODEL', 'deepseek-chat')}"
    )
    run_id = env("GITHUB_RUN_ID")
    repo = env("GITHUB_REPOSITORY", "paslinkin-glitch/yoursanctuary-growth-bot")
    run_url = f"https://github.com/{repo}/actions/runs/{run_id}" if run_id else "local"
    return [
        "# v171 editorial cloud preview",
        "",
        f"- Generated: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}",
        f"- Model: {model}",
        f"- Pixabay key: {'yes' if env('PIXABAY_API_KEY') else 'no'}",
        f"- Run: {run_url}",
        f"- Commit: {env('GITHUB_SHA', 'local')}",
        "",
    ]


def _body_block(item: Dict[str, Any], number: Any) -> List[str]:
    text = item["text"]
    body = item.get("body") or ""
    tag = item["tag"]
    chars = len(text)
    normalized = _normalized_text(body)
    cliches = [
        phrase
        for phrase in CLICHE_PHRASES
        if _normalized_text(phrase) in normalized
    ]
    first_word = body.split()[0].lower() if body.split() else ""
    lines = [
        f"## {number}. opening={item['opening'] or 'fallback'} · "
        f"tag={tag} · source={item['source']}",
        "",
        f"- Symbols: {chars} / {MAX_POST_CHARS}",
        f"- Brand lines: {text.count(BRAND_NAME)}",
        f"- URL last line: {text.endswith(EDITORIAL_URL)}",
        f"- Body ends with bridge colon: {body.endswith(':')}",
        f"- Tag linked to body: {tag_supports_text(tag, body)}",
        f"- Cliches: {', '.join(cliches) if cliches else 'none'}",
        f"- Image: {item['image']}",
        "",
        "```text",
        text,
        "```",
        "",
        "Checks: "
        f"chars={chars <= MAX_POST_CHARS} · "
        f"brand_once={text.count(BRAND_NAME) == 1} · "
        f"url_last={text.endswith(EDITORIAL_URL)} · "
        f"bridge={body.endswith(':')} · "
        f"tag_linked={tag_supports_text(tag, body)} · "
        f"no_cliche={not cliches} · "
        f"no_phone_start={first_word not in {'телефон', 'экран', 'смартфон'}}",
        "",
    ]
    return lines


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )
    report = _header()
    failures = 0
    with tempfile.TemporaryDirectory(prefix="v171-preview-") as temp:
        db = GrowthDB(Path(temp) / "preview.db")
        db.init()
        writer = EditorialWriter(DeepSeekClient())
        if not env("OPENAI_API_KEY"):
            writer.openai_key = ""
        poster = PixabayPoster(
            db=db,
            writer=writer,
            client=PixabayClient(media_dir=BASE_DIR / "state" / "media"),
            media_dir=BASE_DIR / "state" / "media",
        )
        recent_tags = _recent(db, "pixabay_recent_tags")
        recent_openings = _recent(db, "pixabay_recent_openings")
        for index in range(1, 4):
            try:
                preview = poster.preview()
                image = preview["image"]
                report.extend(
                    _body_block(
                        {
                            "text": preview["text"],
                            "body": preview.get("body", ""),
                            "opening": preview.get("opening", ""),
                            "tag": preview["image_tag"],
                            "source": preview["source"],
                            "image": (
                                f"pixabay {image.image_id} · {image.width}x{image.height} · "
                                f"{image.image_url}"
                            ),
                        },
                        index,
                    )
                )
            except Exception as exc:
                failures += 1
                log.exception("Preview %s failed", index)
                report.extend(
                    [
                        f"## {index}. FAILED",
                        "",
                        f"`{type(exc).__name__}: {exc}`",
                        "",
                        "```text",
                        traceback.format_exc(limit=4).strip(),
                        "```",
                        "",
                    ]
                )
                try:
                    copy = writer.write(
                        avoid_tags=recent_tags,
                        avoid_openings=recent_openings,
                    )
                    text = finalize_post(copy.text)
                    if copy.opening:
                        recent_openings = (
                            [copy.opening]
                            + [key for key in recent_openings if key != copy.opening]
                        )[:3]
                        db.set_meta(
                            "pixabay_recent_openings", ",".join(recent_openings)
                        )
                    recent_tags = (
                        [copy.image_tag]
                        + [tag for tag in recent_tags if tag != copy.image_tag]
                    )[:3]
                    db.set_meta("pixabay_recent_tags", ",".join(recent_tags))
                    report.extend(
                        _body_block(
                            {
                                "text": text,
                                "body": copy.text,
                                "opening": copy.opening,
                                "tag": copy.image_tag,
                                "source": copy.source,
                                "image": f"unavailable ({type(exc).__name__})",
                            },
                            f"{index} (text only)",
                        )
                    )
                except Exception as text_exc:
                    report.extend(
                        [
                            f"Text-only fallback also failed: "
                            f"`{type(text_exc).__name__}: {text_exc}`",
                            "",
                        ]
                    )
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text("\n".join(report).rstrip() + "\n", encoding="utf-8")
    print("\n".join(report))
    return 1 if failures == 3 else 0


if __name__ == "__main__":
    raise SystemExit(main())
