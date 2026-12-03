"""Daily media production: approved brief -> one $0 generation -> cloud finish -> QC -> Telegram.

The language model never receives media. Every operation here is a cloud script
inside GitHub Actions; only numbers, statuses and codes reach the logs.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

from config import env, db_path
from db import GrowthDB
from telegram_client import TelegramAPI
from creative_studio.free_media import approved_today, download
from creative_studio.media_providers import default_chain, photo_chain
from creative_studio.media_router import BUDGET, Router
from creative_studio.prompt_review import date_today
from creative_studio.video_finish import finish, verify_logo
from creative_studio.video_qc import qc

ROOT = Path(__file__).resolve().parent.parent
MEDIA = ROOT / "state" / "media"
REPORTS = ROOT / "reports" / "media"
LOGO = ROOT / "assets" / "brand" / "logo.png"
LOGO_SHA = ROOT / "assets" / "brand" / "logo.sha256"
FONT = ROOT / "assets" / "fonts" / "Manrope-Light.ttf"
POLL_TIMEOUT = 20 * 60
POLL_INTERVAL = 15


def log(*parts) -> None:
    print(" ".join(str(p) for p in parts), flush=True)


def write_report(day: str, stem: str, payload: dict) -> Path:
    folder = REPORTS / day
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / (stem + ".json")
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def preflight() -> int:
    rows = []
    for adapter in default_chain():
        try:
            health = adapter.preflight(date_today())
        except Exception as exc:  # noqa: BLE001
            health = type("H", (), {"ok": False, "code": "PREFLIGHT_" + type(exc).__name__, "quota": None})()
        rows.append(
            {
                "id": adapter.id,
                "cost_tier": adapter.cost_tier,
                "ok": bool(health.ok),
                "code": health.code,
                "quota": health.quota,
            }
        )
        log("PREFLIGHT", adapter.id, adapter.cost_tier, health.code,
            "quota=" + str(health.quota) if health.quota is not None else "")
    write_report(date_today(), "preflight", {"day": date_today(), "providers": rows, "budget": BUDGET})
    return 0 if any(row["ok"] for row in rows if row["cost_tier"] == "free") else 3


def budget_ok() -> tuple[bool, str]:
    if env("MAX_DAILY_VIDEO", "1") != str(BUDGET["MAX_DAILY_VIDEO"]):
        return False, "MAX_DAILY_VIDEO_OVERRIDE"
    if env("MAX_SPEND_USD", "0") not in ("0", "0.0", "0.00"):
        return False, "MAX_SPEND_USD_OVERRIDE"
    if env("ALLOW_PAID_FALLBACK", "false").lower() not in ("false", "0", "no"):
        return False, "PAID_FALLBACK_FORBIDDEN"
    if env("AUTO_PUBLISH", "false").lower() not in ("false", "0", "no"):
        return False, "AUTO_PUBLISH_FORBIDDEN"
    if env("YS_ACTIONS_ZERO_COST") != "true":
        return False, "ACTIONS_COST_NOT_VERIFIED"
    return True, "OK"


def resolve_source(state: dict, workdir: Path) -> Path:
    result = state.get("result")
    if not result:
        raise RuntimeError("NO_RESULT")
    if str(result).startswith("https://"):
        destination = workdir / "source"
        download(str(result), destination)
        return destination
    path = Path(result)
    if not path.is_file():
        if state.get("source_path") and Path(state["source_path"]).is_file():
            return Path(state["source_path"])
        raise RuntimeError("RESULT_FILE_LOST")
    return path


def produce() -> int:
    if env("GITHUB_REF_NAME") != "main":
        log("PRODUCTION_BLOCKED", "NOT_MAIN")
        return 3
    ok, code = budget_ok()
    if not ok:
        log("PRODUCTION_BLOCKED", code)
        return 3

    day = date_today()
    selected = approved_today(day)
    if not selected:
        log("PRODUCTION_WAITING_FOR_APPROVAL", day)
        return 0
    brief, item = selected
    stamp = brief.get("date", day) + "-" + str(brief.get("title", "video"))
    stem = "".join(c if c.isalnum() or c in "-_" else "-" for c in stamp)[:60]
    log("BRIEF", item, brief.get("title", ""))

    db = GrowthDB(db_path())
    db.init()
    if db.get_meta("creative_free_media:" + day + ":video"):
        log("PRODUCTION_BLOCKED", "LEGACY_DAILY_CLAIM_PRESENT")
        return 3

    router = Router(db, default_chain(), max_spend=BUDGET["MAX_SPEND_USD"])
    report = {
        "day": day,
        "item": item,
        "title": brief.get("title", ""),
        "budget": BUDGET,
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "providers": router.diagnostics("video"),
        "max_daily_video": BUDGET["MAX_DAILY_VIDEO"],
    }

    try:
        state = router.start(day, "video", item, brief)
    except LookupError as exc:
        code = str(exc)
        log("PRODUCTION_BLOCKED", code)
        if code == "ALREADY_DELIVERED":
            report.update(status="already_delivered", code=code)
            write_report(day, stem, report)
            return 0
        report.update(status="blocked", code=code)
        write_report(day, stem, report)
        return 3
    except Exception as exc:  # noqa: BLE001 - ambiguous submission is final
        log("PRODUCTION_AMBIGUOUS", type(exc).__name__, getattr(exc, "code", ""))
        report.update(status="ambiguous", code=getattr(exc, "code", type(exc).__name__))
        write_report(day, stem, report)
        return 4

    report["provider"] = state.get("provider")
    report["attempts"] = state.get("attempts", [])

    deadline = time.time() + POLL_TIMEOUT
    while state.get("status") == "submitted" and time.time() < deadline:
        time.sleep(POLL_INTERVAL)
        try:
            state = router.poll(state, brief)
        except Exception as exc:  # noqa: BLE001 - keep the task, report the code
            log("POLL_ERROR", type(exc).__name__, getattr(exc, "code", ""))
            report.update(status="poll_error", code=getattr(exc, "code", type(exc).__name__))
            write_report(day, stem, report)
            return 4
        log("POLL", state.get("status"))

    if state.get("status") == "failed":
        log("PRODUCTION_FAILED", state.get("last_code"))
        report.update(status="failed", code=state.get("last_code"))
        write_report(day, stem, report)
        return 4
    if state.get("status") != "generated":
        log("PRODUCTION_TIMEOUT", state.get("status"))
        report.update(status="timeout", state=state.get("status"))
        write_report(day, stem, report)
        return 4

    workdir = Path(tempfile.mkdtemp(prefix="ys-media-"))
    try:
        logo_hash = verify_logo(LOGO, LOGO_SHA)
        if not FONT.is_file():
            raise RuntimeError("FONT_MISSING")

        source = resolve_source(state, workdir)
        folder = MEDIA / day / stem
        folder.mkdir(parents=True, exist_ok=True)
        source_copy = folder / "source.mp4"
        shutil.copyfile(source, source_copy)
        state["source_path"] = str(source_copy.relative_to(ROOT))
        router.save(day, "video", state)

        output = folder / "YOURSANCTUARY-WING-1080x1920.mp4"
        headline = (brief.get("title") or "КРЫЛО").split("/")[0].strip() or "КРЫЛО"
        finished = finish(
            source_copy,
            output,
            title=headline,
            logo=LOGO,
            font=FONT,
            workdir=workdir,
        )
        report["finish"] = finished
        report["logo_sha256"] = logo_hash

        technical = qc(output)
        report["qc"] = technical
        log("QC", "PASS" if technical["ok"] else "FAIL", ",".join(technical["failures"]))

        tg = TelegramAPI(env("TG_BOT_TOKEN"), "", env("TG_ADMIN_CHAT_ID"))
        admin = tg.admin_chat_id
        if not admin.isdecimal() or tg.get_chat(admin).get("type") != "private":
            raise RuntimeError("PRIVATE_ADMIN_REQUIRED")

        if technical["ok"]:
            caption = (
                brief.get("title", "")
                + "\n1080×1920 · 30 fps · 10 s · H.264/AAC 48 kHz · $0"
                + "\nТехнический контроль пройден. Художественная оценка за вами."
            )
            state = router.mark(state, "delivery_claimed")
            with output.open("rb") as file:
                result = tg.api_call(
                    "sendVideo",
                    {
                        "chat_id": admin,
                        "caption": caption,
                        "supports_streaming": "true",
                        "width": str(technical["metadata"]["width"]),
                        "height": str(technical["metadata"]["height"]),
                        "duration": str(int(round(technical["metadata"]["duration"]))),
                    },
                    files={"video": (output.name, file, "video/mp4")},
                    timeout=180,
                )
            if (
                not result.get("message_id")
                or not result.get("video")
                or str(result.get("chat", {}).get("id")) != admin
            ):
                raise RuntimeError("DELIVERY_UNCONFIRMED")
            state = router.mark(
                state,
                "delivered",
                message_id=result["message_id"],
                sha256=finished["sha256"],
                output_path=str(output.relative_to(ROOT)),
            )
            report.update(status="delivered", telegram_message_id=result["message_id"])
            log("DELIVERED", result["message_id"], finished["sha256"])
        else:
            tg.send_message(
                admin,
                brief.get("title", "")
                + "\nТехнический контроль не пройден: "
                + ", ".join(technical["failures"])
                + "\nФайл сохранён в артефакте запуска.",
            )
            report.update(status="qc_failed", failures=technical["failures"])
            log("QC_FAILED", ",".join(technical["failures"]))
    finally:
        shutil.rmtree(workdir, ignore_errors=True)

    report["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    write_report(day, stem, report)
    return 0 if report.get("status") == "delivered" else 5


def selftest_video() -> int:
    """Cloud-only checks of FFmpeg finishing and QC on a synthetic fixture.

    The fixture is never delivered and never enters the production claim; it only
    proves the post-processing chain before a real generation is spent.
    """
    import subprocess

    folder = MEDIA / "selftest" / date_today()
    folder.mkdir(parents=True, exist_ok=True)
    source = folder / "fixture.mp4"
    output = folder / "SELFTEST-1080x1920.mp4"
    make = subprocess.run(
        [
            "ffmpeg", "-v", "error", "-y",
            "-f", "lavfi", "-i", "testsrc2=size=832x1472:rate=24:duration=10",
            "-f", "lavfi", "-i", "sine=frequency=220:duration=10",
            "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-ar", "48000", "-ac", "2", "-shortest", str(source),
        ],
        capture_output=True, text=True, timeout=300,
    )
    if make.returncode or not source.is_file():
        log("SELFTEST_FAILED", "FIXTURE")
        return 5
    logo_hash = verify_logo(LOGO, LOGO_SHA)
    finished = finish(source, output, title="КРЫЛО", logo=LOGO, font=FONT, workdir=folder)
    technical = qc(output)
    report = {
        "day": date_today(),
        "status": "selftest",
        "logo_sha256": logo_hash,
        "finish": finished,
        "qc": technical,
        "delivery": "none",
        "claim": "none",
    }
    write_report(date_today(), "selftest", report)
    log("SELFTEST_QC", "PASS" if technical["ok"] else "FAIL", ",".join(technical["failures"]))
    return 0 if technical["ok"] else 5


DEFINITE_PREGENERATION_CODES = ("HF_NO_FILE", "HF_EMPTY_RESULT", "HF_RESOLUTION_INVALID")


def recover(reason: str) -> int:
    """Clear one claim that ended in a proven pre-generation provider rejection.

    Only allowed when no task id exists, no media was produced and the day has
    not been recovered before. The archived claim keeps the audit trail.
    """
    if env("GITHUB_REF_NAME") != "main":
        log("RECOVER_BLOCKED", "NOT_MAIN")
        return 3
    day = date_today()
    db = GrowthDB(db_path())
    db.init()
    router = Router(db, default_chain(), max_spend=BUDGET["MAX_SPEND_USD"])
    state = router.load(day, "video")
    if not state:
        log("RECOVER_NOTHING", day)
        return 0
    if state.get("task") or state.get("status") in (
        "submitted",
        "generated",
        "delivery_claimed",
        "delivered",
    ):
        log("RECOVER_REFUSED", "TASK_OR_MEDIA_EXISTS", state.get("status"))
        return 3
    if state.get("last_code") not in DEFINITE_PREGENERATION_CODES:
        log("RECOVER_REFUSED", "NOT_PREGENERATION", state.get("last_code"))
        return 3
    archive_key = f"media_claim_archive:{day}:video"
    if db.get_meta(archive_key):
        log("RECOVER_REFUSED", "ALREADY_RECOVERED_TODAY")
        return 3
    db.set_meta(archive_key, json.dumps(state, ensure_ascii=False, sort_keys=True))
    db.set_meta(router.key(day, "video"), "")
    db.persist_cloud_state("main")
    log("RECOVERED", state.get("last_code"), "reason=" + reason)
    return 0


def finish_photo(source: Path, output: Path) -> dict:
    from PIL import Image, ImageOps

    with Image.open(source) as image:
        image = ImageOps.exif_transpose(image)
        image.load()
        width, height = image.size
        if width < 700 or height < 1200:
            raise RuntimeError("PHOTO_TOO_SMALL")
        if abs(width / height - 9 / 16) > 0.04:
            raise RuntimeError("PHOTO_ASPECT")
        target = 9 / 16
        if width / height > target:
            new_width = int(height * target)
            left = (width - new_width) // 2
            image = image.crop((left, 0, left + new_width, height))
        else:
            new_height = int(width / target)
            top = (height - new_height) // 2
            image = image.crop((0, top, width, top + new_height))
        image = image.convert("RGB").resize((1080, 1920), Image.LANCZOS)
        output.parent.mkdir(parents=True, exist_ok=True)
        image.save(output, "JPEG", quality=92, optimize=True)
    return {
        "source_width": width,
        "source_height": height,
        "width": 1080,
        "height": 1920,
        "bytes": output.stat().st_size,
        "sha256": __import__("hashlib").sha256(output.read_bytes()).hexdigest(),
    }


def produce_photo() -> int:
    if env("GITHUB_REF_NAME") != "main":
        log("PHOTO_BLOCKED", "NOT_MAIN")
        return 3
    ok, code = budget_ok()
    if not ok:
        log("PHOTO_BLOCKED", code)
        return 3

    day = date_today()
    selected = approved_today(day)
    if not selected:
        log("PHOTO_WAITING_FOR_APPROVAL", day)
        return 0
    brief, item = selected
    stem = ("".join(c if c.isalnum() or c in "-_" else "-" for c in brief.get("date", day) + "-photo"))[:60]
    log("PHOTO_BRIEF", item)

    db = GrowthDB(db_path())
    db.init()
    if db.get_meta("creative_free_media:" + day + ":photo"):
        log("PHOTO_BLOCKED", "LEGACY_DAILY_CLAIM_PRESENT")
        return 3

    router = Router(db, photo_chain(), max_spend=BUDGET["MAX_SPEND_USD"])
    report = {
        "day": day,
        "item": item,
        "title": brief.get("title", ""),
        "kind": "photo",
        "budget": BUDGET,
        "providers": router.diagnostics("photo"),
    }
    try:
        state = router.start(day, "photo", item, brief)
    except LookupError as exc:
        code = str(exc)
        log("PHOTO_BLOCKED", code)
        report.update(status="already_delivered" if code == "ALREADY_DELIVERED" else "blocked", code=code)
        write_report(day, stem, report)
        return 0 if code == "ALREADY_DELIVERED" else 3
    except Exception as exc:  # noqa: BLE001
        log("PHOTO_AMBIGUOUS", type(exc).__name__, getattr(exc, "code", ""))
        report.update(status="ambiguous", code=getattr(exc, "code", type(exc).__name__))
        write_report(day, stem, report)
        return 4

    if state.get("status") != "generated":
        report.update(status="failed", code=state.get("last_code"))
        write_report(day, stem, report)
        return 4

    workdir = Path(tempfile.mkdtemp(prefix="ys-photo-"))
    try:
        source = resolve_source(state, workdir)
        folder = MEDIA / day / stem
        folder.mkdir(parents=True, exist_ok=True)
        output = folder / "YOURSANCTUARY-WING-photo-1080x1920.jpg"
        technical = finish_photo(source, output)
        report["photo"] = technical

        tg = TelegramAPI(env("TG_BOT_TOKEN"), "", env("TG_ADMIN_CHAT_ID"))
        admin = tg.admin_chat_id
        if not admin.isdecimal() or tg.get_chat(admin).get("type") != "private":
            raise RuntimeError("PRIVATE_ADMIN_REQUIRED")

        state = router.mark(state, "delivery_claimed")
        with output.open("rb") as file:
            result = tg.api_call(
                "sendPhoto",
                {
                    "chat_id": admin,
                    "caption": brief.get("title", "")
                    + "\n1080×1920 · JPEG · $0\nХудожественная оценка за вами.",
                },
                files={"photo": (output.name, file, "image/jpeg")},
                timeout=120,
            )
        if (
            not result.get("message_id")
            or not result.get("photo")
            or str(result.get("chat", {}).get("id")) != admin
        ):
            raise RuntimeError("PHOTO_DELIVERY_UNCONFIRMED")
        state = router.mark(
            state,
            "delivered",
            message_id=result["message_id"],
            sha256=technical["sha256"],
            output_path=str(output.relative_to(ROOT)),
        )
        report.update(status="delivered", telegram_message_id=result["message_id"])
        log("PHOTO_DELIVERED", result["message_id"], technical["sha256"])
    finally:
        shutil.rmtree(workdir, ignore_errors=True)

    write_report(day, stem, report)
    return 0


def main() -> int:
    mode = sys.argv[1] if len(sys.argv) > 1 else "preflight"
    if mode == "preflight":
        return preflight()
    if mode == "produce":
        return produce()
    if mode == "photo":
        return produce_photo()
    if mode == "selftest":
        return selftest_video()
    if mode == "recover":
        return recover(" ".join(sys.argv[2:]) or "unspecified")
    raise SystemExit("usage: production.py preflight|produce|photo|selftest|recover")


if __name__ == "__main__":
    raise SystemExit(main())
