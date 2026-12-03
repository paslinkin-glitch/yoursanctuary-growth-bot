"""Zero-spend candidate integration. Fail closed; no paid fallback or retry POST."""
from __future__ import annotations
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import urlsplit
import requests
from config import env, db_path
from db import GrowthDB
from telegram_client import TelegramAPI
from creative_studio.prompt_review import INBOX, DECISIONS, date_today, load_brief, approved

BASE = "https://apihub.agnes-ai.com"
PRICING = "https://wiki.agnes-ai.com/en/docs/pricing.md"
PHOTO = "agnes-image-2.5-flash"
VIDEO = "agnes-video-2.5-flash"

def price_rows(document):
    rows = []
    for tr in re.findall(r"<tr\b[^>]*>(.*?)</tr>", document, re.I | re.S):
        cells = re.findall(r"<td\b[^>]*>(.*?)</td>", tr, re.I | re.S)
        if cells:
            rows.append([re.sub(r"\s+", " ", re.sub(r"<[^>]+>|[\x60*]", "", c)).strip() for c in cells])
    return rows

def zero_prices(document):
    """Exact model and output tier; do not accept a generic claim of free access."""
    rows = price_rows(document)
    image_ok = video_ok = False
    for i, row in enumerate(rows):
        if row and row[0] == PHOTO and i + 1 < len(rows):
            next_row = rows[i+1]
            image_ok = len(next_row) == 3 and next_row[0] == "2K output image" and next_row[-1] == "$0"
        if len(row) == 4 and row[0] == VIDEO:
            video_ok = row[1] == "720P video duration" and row[-1] == "$0 / second"
    return image_ok and video_ok

def gate(day):
    return (bool(env("AGNES_FREE_API_KEY"))
            and env("YS_AGNES_ZERO_SPEND_VERIFIED_DATE") == day
            and env("YS_ACTIONS_ZERO_COST") == "true")

def payload(brief, kind):
    if kind == "photo":
        return {"model": PHOTO, "prompt": brief["photo_prompt_en"], "size": "2K",
                "ratio": "9:16", "extra_body": {"response_format": "url"}}
    if kind == "video":
        return {"model": VIDEO, "prompt": brief["video_prompt_en"] + "\nAvoid: " + brief["negative_prompt_en"],
                "seconds": "10", "mode": "text", "size": "720P", "aspect_ratio": "9:16", "n": 1}
    raise ValueError("Unknown media type")

def save(db, key, state):
    db.set_meta(key, json.dumps(state, ensure_ascii=False, sort_keys=True))
    db.persist_cloud_state("main")

def claim(db, day, kind, item):
    key = "creative_free_media:" + day + ":" + kind
    raw = db.get_meta(key)
    if raw:
        return key, json.loads(raw), False
    state = {"item": item, "status": "claimed", "model": PHOTO if kind == "photo" else VIDEO}
    save(db, key, state)
    return key, state, True

def approved_today(day):
    paths = sorted(INBOX.glob(day + "-r*.json"))
    if not paths:
        return None
    path = paths[-1]
    brief, item = load_brief(path)
    receipt = DECISIONS / (path.stem + ".json")
    if not receipt.exists():
        return None
    record = json.loads(receipt.read_text(encoding="utf-8"))
    if record.get("decision") != "yes" or record.get("item") != item:
        return None
    return approved(path), item

def call(method, endpoint, *, body=None, params=None, timeout=35):
    # No retries for POST, no redirects or alternate providers. Do not log keys or response URLs.
    response = requests.request(method, BASE + endpoint, json=body, params=params,
        headers={"Authorization": "Bearer " + env("AGNES_FREE_API_KEY"),
                 "Content-Type": "application/json"},
        timeout=(10, timeout), allow_redirects=False)
    if response.status_code not in (200, 201, 202):
        raise RuntimeError("Provider HTTP " + str(response.status_code))
    return response.json()

def download(url, destination):
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise RuntimeError("Invalid media URL")
    with requests.get(url, stream=True, timeout=(10, 40), allow_redirects=False) as response:
        if response.status_code != 200:
            raise RuntimeError("Media download failed")
        size = 0
        with destination.open("wb") as file:
            for chunk in response.iter_content(65536):
                size += len(chunk)
                if size > 40_000_000:
                    raise RuntimeError("Media too large")
                file.write(chunk)
        if not size:
            raise RuntimeError("Empty media")

def run_cmd(args, timeout=75):
    result = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    if result.returncode:
        raise RuntimeError(args[0] + " failed")
    return result.stdout, result.stderr

def check_photo(source, output):
    from PIL import Image, ImageOps
    with Image.open(source) as im:
        im.load()
        im = ImageOps.exif_transpose(im)
        w, h = im.size
        if w < 700 or h < 1200 or abs(w/h - 9/16) > .035:
            raise RuntimeError("Photo is not a suitable vertical original")
        im.convert("RGB").save(output, "JPEG", quality=95, optimize=True)
    return "Оригинальное фото, техническая проверка пройдена; художественный отбор отдельно."

def check_video(source, output):
    raw, _ = run_cmd(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(source)])
    info = json.loads(raw)
    stream = next(s for s in info["streams"] if s["codec_type"] == "video")
    w, h = stream["width"], stream["height"]
    duration = float(info["format"]["duration"])
    if w < 650 or h < 1100 or abs(w/h - 9/16) > .035 or not 9.5 <= duration <= 10.5:
        raise RuntimeError("Generated video has invalid vertical format or duration")
    if any(abs(int(s.get("rotation", 0))) % 360 == 90 or abs(int(s.get("rotation", 0))) % 360 == 270
           for s in stream.get("side_data_list", [])):
        raise RuntimeError("Unexpected video rotation")
    audio = any(s["codec_type"] == "audio" for s in info["streams"])
    run_cmd(["ffmpeg", "-v", "error", "-xerror", "-y", "-i", str(source), "-map", "0:v:0",
             "-map", "0:a:0?", "-vf", "scale=720:1280:force_original_aspect_ratio=increase,crop=720:1280,setsar=1,format=yuv420p",
             "-c:v", "libx264", "-preset", "fast", "-crf", "19", "-c:a", "aac", "-b:a", "160k",
             "-movflags", "+faststart", str(output)], timeout=90)
    _, log = run_cmd(["ffmpeg", "-hide_banner", "-nostats", "-i", str(output), "-an",
        "-vf", "scale=270:480,blackdetect=d=1:pix_th=0.1:pic_th=0.98,freezedetect=n=-60dB:d=1.5",
        "-f", "null", "-"])
    if "black_start:" in log or "freeze_start:" in log:
        raise RuntimeError("Black or frozen scene detected")
    if output.stat().st_size >= 40_000_000:
        raise RuntimeError("Video too large")
    return ("Видеоматериал с настоящим движением; 720p, техническая проверка пройдена. "
            "Не финальный монтаж: требуется художественная проверка сюжета и склеек. "
            + ("Исходная звуковая дорожка сохранена." if audio else "Исходник без звука; музыку не подменяем синтезом."))

def deliver(db, key, state, brief, kind, url, tg):
    admin = tg.admin_chat_id
    with tempfile.TemporaryDirectory(prefix="ys-free-media-") as folder:
        source = Path(folder) / "source"
        output = Path(folder) / ("preview.jpg" if kind == "photo" else "preview.mp4")
        download(url, source)
        note = check_photo(source, output) if kind == "photo" else check_video(source, output)
        state["status"] = "delivery_claimed"
        save(db, key, state)
        with output.open("rb") as file:
            field = "photo" if kind == "photo" else "video"
            result = tg.api_call("sendPhoto" if kind == "photo" else "sendVideo",
                {"chat_id": admin, "caption": brief["title"] + "\n" + note,
                 **({"supports_streaming": "true"} if kind == "video" else {})},
                files={field: (output.name, file, "image/jpeg" if kind == "photo" else "video/mp4")},
                timeout=90)
        if (not result.get("message_id") or result.get("chat", {}).get("type") != "private"
                or str(result["chat"].get("id")) != admin or not result.get(field)):
            raise RuntimeError("Delivery not confirmed")
        state.update(status="delivered", message_id=result["message_id"])
        save(db, key, state)
        print("FREE_MEDIA_DELIVERED", kind, result["message_id"], flush=True)

def production():
    if env("GITHUB_REF_NAME") != "main":
        raise RuntimeError("Main branch only")
    day = date_today()
    selected = approved_today(day)
    if not selected:
        print("FREE_MEDIA_WAITING_FOR_APPROVAL", day)
        return
    brief, item = selected
    if not gate(day):
        print("FREE_MEDIA_BLOCKED: own free key and current zero-spend verification required")
        return
    pricing = requests.get(PRICING, timeout=(10, 20), allow_redirects=False)
    if pricing.status_code != 200 or not zero_prices(pricing.text):
        print("FREE_MEDIA_BLOCKED: zero prices could not be verified")
        return
    tg = TelegramAPI(env("TG_BOT_TOKEN"), "", env("TG_ADMIN_CHAT_ID"))
    if not tg.admin_chat_id.isdecimal() or tg.get_chat(tg.admin_chat_id).get("type") != "private":
        raise RuntimeError("Private administrator required")
    db = GrowthDB(db_path())
    db.init()
    for kind in ("photo", "video"):
        if date_today() != day or not gate(day):
            break
        key, state, fresh = claim(db, day, kind, item)
        if state.get("item") != item:
            print("FREE_MEDIA_DAILY_LIMIT", kind)
            continue
        try:
            if fresh:
                # Claim is already pushed to main; a network failure cannot cause another POST.
                if date_today() != day:
                    raise RuntimeError("Day changed")
                result = call("POST", "/v1/images/generations" if kind == "photo" else "/v1/videos",
                              body=payload(brief, kind), timeout=60)
                if kind == "photo":
                    images = result.get("data") or []
                    if len(images) != 1 or not images[0].get("url"):
                        raise RuntimeError("Unexpected photo result")
                    deliver(db, key, state, brief, kind, images[0]["url"], tg)
                    continue
                video_id = result.get("video_id")
                if not isinstance(video_id, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,160}", video_id):
                    raise RuntimeError("Video task ID missing or invalid")
                state.update(status="submitted", video_id=video_id)
                save(db, key, state)
                print("FREE_MEDIA_VIDEO_SUBMITTED", flush=True)
            if kind == "video" and state.get("status") == "submitted":
                # Existing task may be checked on later hourly runs; never resubmit it.
                result = call("GET", "/agnesapi", params={"video_id": state["video_id"], "model_name": VIDEO})
                if result.get("status") == "completed":
                    deliver(db, key, state, brief, kind, result["url"], tg)
                elif result.get("status") == "failed":
                    state["status"] = "failed"
                    save(db, key, state)
                    print("FREE_MEDIA_VIDEO_FAILED")
                else:
                    print("FREE_MEDIA_VIDEO_PENDING")
        except Exception as exc:
            # No secret URLs, API keys or raw error response in logs.
            print("FREE_MEDIA_ERROR", kind, type(exc).__name__, flush=True)
            # If submitted, keep polling only the same task. All other ambiguous
            # generation/delivery attempts stay claimed and are never retried.
            if state["status"] == "claimed":
                state["status"] = "failed_or_unknown"
                save(db, key, state)
    print("FREE_MEDIA_PASS_COMPLETE")

def self_test():
    from unittest.mock import patch
    fixture = """<tr><td rowspan="5">agnes-image-2.5-flash</td><td>1K output image</td><td>$10</td><td><b>$0</b></td></tr>
<tr><td>2K output image</td><td>$18 / 1,000 images</td><td><b>$0</b></td></tr>
<tr><td>agnes-video-2.5-flash</td><td>720P video duration</td><td>$0.025 / second</td><td><b>$0 / second</b></td></tr>"""
    assert zero_prices(fixture)
    assert not zero_prices(fixture.replace("<b>$0 / second</b>", "$0.025 / second"))
    assert not zero_prices(fixture.replace("agnes-image-2.5-flash", "paid-model"))
    assert not zero_prices(fixture.replace("<b>$0</b></td></tr>\n<tr><td>agnes-video", "$0.018</td></tr>\n<tr><td>agnes-video"))
    with patch.dict(os.environ, {"AGNES_FREE_API_KEY": "", "YS_AGNES_ZERO_SPEND_VERIFIED_DATE": "2026-12-03", "YS_ACTIONS_ZERO_COST": "true"}, clear=False):
        assert not gate("2026-12-03")
    brief = {"photo_prompt_en": "photo", "video_prompt_en": "video", "negative_prompt_en": "avoid"}
    assert payload(brief, "photo")["model"] == PHOTO
    assert payload(brief, "video")["model"] == VIDEO
    class FakeDB:
        def __init__(self):
            self.data = {}
            self.pushes = 0
        def get_meta(self, key):
            return self.data.get(key)
        def set_meta(self, key, value):
            self.data[key] = value
        def persist_cloud_state(self, ref):
            assert ref == "main"
            self.pushes += 1
    db = FakeDB()
    assert claim(db, "2026-12-03", "video", "first")[2]
    assert not claim(db, "2026-12-03", "video", "second")[2]
    assert claim(db, "2026-12-03", "photo", "first")[2]
    assert not claim(db, "2026-12-03", "photo", "second")[2]
    assert db.pushes == 2
    print("FREE_MEDIA_SELF_TEST_OK: price lock, missing-key block, exact models, daily claims")
if __name__ == "__main__":
    import sys
    if sys.argv[-1] == "self-test":
        self_test()
    elif sys.argv[-1] == "run":
        production()
    else:
        raise SystemExit("self-test/run")
