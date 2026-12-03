"""Generate, render, check and privately deliver the LIGHT pilot."""
from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import requests
from PIL import Image, ImageDraw, ImageOps, ImageStat

from brand_overlay import load_approved_logo
from config import cloudflare_credentials, env
from telegram_client import TelegramAPI

FLUX = "@cf/black-forest-labs/flux-2-klein-4b"
GEMMA = "@cf/google/gemma-4-26b-a4b-it"
OUT = Path("state/creative-studio/light")
STUDIO = Path(__file__).resolve().parent
BEATS = (0.45, 2.9, 5.2, 6.2, 8.65, 9.75)
COMMON = (
    " A single photographed location, physically plausible optics, natural shadow detail, muted cold green "
    "and amber, patient atmospheric cinematography, authentic surfaces, gently textured 35mm film. "
    "Frame for a vertical 9:16 film. Brightest opening in the upper third, a dark calm region across the "
    "lower middle reserved for later design. No letters, borders, watermarks, signs, people or logos."
)
CONCEPTS = {
    "woodland": (
        4513, "Point of view in a quiet ravine before sunrise. Close crooked alder trunks and fern shadows frame "
        "an open path. A restrained blade of warm sunrise touches suspended mist beyond the path. A distant "
        "trunk catches the light and leads the eye toward the opening."
    ),
    "waterline": (
        5812, "Low view at the quiet edge of a dark glacial lake, standing among wet reeds. "
        "A narrow gap in the trees lets dawn spill across the water in a diagonal copper reflection. "
        "The near reeds and reflected treeline create foreground, middle distance and far shore."
    ),
    "threshold": (
        6904, "From a shaded slate overhang, look across a narrow mossy ravine toward the first light on "
        "a meadow ridge. Cool wet stone in the foreground, distant drifting haze, one warm sunlit seam "
        "between two planes of rock, and restrained highlights."
    ),
}


def write_json(path: Path, value) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


class WorkersAI:
    def __init__(self):
        credentials = cloudflare_credentials()
        if not credentials:
            raise RuntimeError("Cloudflare credentials unavailable")
        account, token = credentials
        self.base = f"https://api.cloudflare.com/client/v4/accounts/{account}"
        self.session = requests.Session()
        self.session.headers.update({"Authorization": "Bearer " + token})
        # Cloudflare stops inference at its daily quota on the Workers Free plan.
        # This date is set only following a current account-specific billing check.
        today = datetime.now(timezone.utc).date().isoformat()
        if env("YS_LIGHT_PILOT_BUDGET_USD") != "1" and env("YS_VERIFIED_WORKERS_FREE_DATE") != today:
            raise RuntimeError("Workers Free account verification for the current UTC date is required")

    def post(self, path, **kwargs):
        try:
            response = self.session.post(self.base + path, timeout=(10, 100), allow_redirects=False, **kwargs)
        except requests.RequestException:
            raise RuntimeError("Workers AI request failed") from None
        if response.status_code != 200:
            codes = []
            try:
                errors = response.json().get("errors") or []
                codes = [item["code"] for item in errors if type(item.get("code")) is int]
            except (ValueError, AttributeError):
                pass
            raise RuntimeError(f"Workers AI returned HTTP {response.status_code}, codes {codes}")
        return response

    def generate(self, prompt, seed, target):
        fields = {"prompt": prompt, "seed": str(seed), "width": "1088", "height": "1920"}
        response = self.post("/ai/run/" + FLUX, files={name: (None, value) for name, value in fields.items()})
        raw = response.content
        if "json" in response.headers.get("Content-Type", ""):
            raw = base64.b64decode(response.json()["result"]["image"], validate=True)
        with Image.open(io.BytesIO(raw)) as image:
            if image.size != (1088, 1920):
                raise RuntimeError(f"Unexpected FLUX dimensions: {image.size}")
            plate = ImageOps.fit(image.convert("RGB"), (1080, 1920), Image.Resampling.LANCZOS)
            plate.save(target, quality=95, subsampling=0)

    def review(self, sheet: Path, instruction: str) -> dict:
        image = "data:image/jpeg;base64," + base64.b64encode(sheet.read_bytes()).decode("ascii")
        result = self.post("/ai/v1/chat/completions", json={
            "model": GEMMA,
            "max_completion_tokens": 1000,
            "temperature": 0.2,
            "chat_template_kwargs": {"enable_thinking": False},
            "messages": [{"role": "user", "content": [
                {"type": "text", "text": instruction + "\nReturn one JSON object only."},
                {"type": "image_url", "image_url": {"url": image}},
            ]}],
        }).json()["choices"][0]
        content = result["message"].get("content") or ""
        match = re.search(r"\{.*\}", content, re.DOTALL)
        if result.get("finish_reason") != "stop" or not match:
            raise RuntimeError("Gemma did not return a complete visual review")
        review = json.loads(match.group())
        if not isinstance(review, dict):
            raise RuntimeError("Gemma review must be a JSON object")
        return review


def contact_sheet(items, target: Path) -> None:
    tiles = list(items)
    rows = (len(tiles) + 2) // 3
    sheet = Image.new("RGB", (756, rows * 408), "#171c19")
    for index, (label, path) in enumerate(tiles):
        with Image.open(path) as image:
            image.thumbnail((216, 384), Image.Resampling.LANCZOS)
            x = 18 + index % 3 * 252
            y = 8 + index // 3 * 408
            sheet.paste(image, (x, y))
            ImageDraw.Draw(sheet).text((x, y + 385), label, fill="#f6e8ce")
    sheet.save(target, quality=90)


def run(*args: str) -> subprocess.CompletedProcess:
    result = subprocess.run(args, capture_output=True, text=True, timeout=120)
    if result.returncode:
        raise RuntimeError(f"{args[0]} failed: {result.stderr[-1500:]}")
    return result


def verify_video(video: Path) -> dict:
    probe = json.loads(run(
        "ffprobe", "-v", "error", "-show_streams", "-show_format", "-count_frames", "-of", "json", str(video)
    ).stdout)
    streams = probe["streams"]
    if len(streams) != 2 or video.stat().st_size >= 50_000_000:
        raise RuntimeError("Expected one video and one audio stream, under 50 MB")
    picture = next(stream for stream in streams if stream["codec_type"] == "video")
    sound = next(stream for stream in streams if stream["codec_type"] == "audio")
    if (picture["codec_name"], picture["width"], picture["height"], picture["avg_frame_rate"],
        picture["nb_read_frames"], picture["pix_fmt"]) != ("h264", 1080, 1920, "30/1", "300", "yuv420p"):
        raise RuntimeError("Unexpected encoded video stream")
    if (sound["codec_name"], sound["channels"], sound["sample_rate"]) != ("aac", 2, "48000"):
        raise RuntimeError("Expected AAC stereo at 48 kHz")
    if abs(float(probe["format"]["duration"]) - 10) > .04:
        raise RuntimeError("Expected 10-second duration")
    run("ffmpeg", "-v", "error", "-xerror", "-i", str(video), "-map", "0:v", "-map", "0:a", "-f", "null", "-")
    frozen = run("ffmpeg", "-hide_banner", "-nostats", "-i", str(video),
                 "-vf", "scale=270:480,freezedetect=n=-60dB:d=1", "-an", "-f", "null", "-").stderr
    if "freeze_start:" in frozen:
        raise RuntimeError("A video freeze exceeded one second")
    levels = run("ffmpeg", "-hide_banner", "-nostats", "-i", str(video),
                 "-af", "ebur128=peak=true", "-vn", "-f", "null", "-").stderr
    loudness = float(re.findall(r"I:\s+(-?[\d.]+) LUFS", levels)[-1])
    peak = float(re.findall(r"Peak:\s+(-?[\d.]+) dBFS", levels)[-1])
    if not -21 <= loudness <= -14 or peak > -1:
        raise RuntimeError(f"Sound out of limits: {loudness} LUFS, {peak} dBTP")
    items = []
    for index, seconds in enumerate(BEATS):
        frame = video.parent / f"qa-{index}.jpg"
        run("ffmpeg", "-v", "error", "-y", "-ss", str(seconds), "-i", str(video),
            "-vf", "scale=432:768", "-threads", "1", "-frames:v", "1", str(frame))
        with Image.open(frame) as image:
            if ImageStat.Stat(image.convert("L")).stddev[0] < 9:
                raise RuntimeError(f"Insufficient contrast in frame at {seconds}s")
        items.append((f"{seconds:.2f} s", frame))
    contact_sheet(items, video.parent / "frames.jpg")
    with video.open("rb") as media:
        digest = hashlib.file_digest(media, "sha256").hexdigest()
    return {"duration": 10, "frames": 300, "size": [1080, 1920], "fps": 30, "codecs": ["h264", "aac"],
            "integrated_lufs": loudness, "true_peak_dbtp": peak, "sha256": digest}


def deliver(video: Path, telegram: TelegramAPI) -> int:
    admin = telegram.admin_chat_id
    if not admin.isdecimal() or not telegram.token:
        raise RuntimeError("Configured Telegram private administrator required")
    chat = telegram.get_chat(admin)
    if chat.get("type") != "private" or str(chat.get("id")) != admin:
        raise RuntimeError("Telegram destination is not the configured private administrator")
    with video.open("rb") as source:
        result = telegram.api_call("sendVideo", {
            "chat_id": admin, "caption": "LIGHT · YOURSANCTUARY\n10 секунд",
            "supports_streaming": "true", "width": 1080, "height": 1920, "duration": 10,
        }, files={"video": ("LIGHT.mp4", source, "video/mp4")}, timeout=100)
    message = result.get("message_id")
    if (not isinstance(message, int) or message <= 0 or result.get("chat", {}).get("type") != "private"
            or str(result["chat"].get("id")) != admin or not result.get("video", {}).get("file_id")):
        raise RuntimeError("Telegram did not confirm private video delivery")
    return message


def render_light(directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    ai = WorkersAI()
    logo, brand_hash = load_approved_logo()
    for name, (seed, concept) in CONCEPTS.items():
        ai.generate(concept + COMMON, seed, directory / f"{name}.jpg")
        print("FLUX candidate:", name, flush=True)
    casting = directory / "candidates.jpg"
    contact_sheet([(name, directory / f"{name}.jpg") for name in CONCEPTS], casting)
    direction = ai.review(casting,
        "You are art director for LIGHT, a 10-second single-location film from shade to warm air. "
        "Compare all three photographed scenes for depth, coherent directional light, a distinct focal point, "
        "dark open space for titles in the lower middle, and absence of generated lettering or obvious artifacts. "
        "Rank all three using exactly their labels, strongest first. For each, give light_x and light_y, "
        "the normalized location (0 to 1, origin top left) of the brightest meaningful opening within its photo, "
        "and a brief reason grounded in visible details. Respond as "
        '{"ranked":[{"id":"label","light_x":0.5,"light_y":0.3,"reason":"..."}]}.')
    ranked = direction.get("ranked")
    if (not isinstance(ranked, list) or len(ranked) != 3
            or any(not isinstance(item, dict) or not isinstance(item.get("id"), str) for item in ranked)
            or {item["id"] for item in ranked} != set(CONCEPTS)):
        raise RuntimeError("Gemma did not rank the three candidates")
    write_json(directory / "selection.json", direction)
    for candidate in ranked[:2]:
        if any(type(candidate.get(key)) not in (int, float) or not 0 <= candidate[key] <= 1
               for key in ("light_x", "light_y")):
            raise RuntimeError("Invalid light position from Gemma")
        name = candidate["id"]
        attempt = directory / name
        attempt.mkdir()
        shutil.copyfile(directory / f"{name}.jpg", attempt / "plate.jpg")
        logo.save(attempt / "logo.png")
        write_json(attempt / "direction.json", candidate)
        subprocess.run(["node", str(STUDIO / "render.mjs"), str(attempt)], check=True)
        metrics = verify_video(attempt / "LIGHT.mp4")
        review = ai.review(attempt / "frames.jpg",
            "Review these six extracted frames in reading order, from one Russian Reels video. Pay attention "
            "to the actual visible frames. At 5.2s and 6.2s, the large word СВЕТ and smaller ВОЗДУХ СТАЛ ТЕПЛЕЕ "
            "must be legible and separated from the image. At 9.75s the logo and YOURSANCTUARY must be distinct. "
            "Check the visual continuity, unclipped typography, motivated light and absence of render artifacts. "
            'Return {"pass":true/false,"notes":"short observable reasons"}. Judge only stills, not audio or playback.')
        write_json(attempt / "review.json", review)
        if review.get("pass") is True and isinstance(review.get("notes"), str) and review["notes"].strip():
            shutil.copyfile(attempt / "LIGHT.mp4", directory / "LIGHT.mp4")
            shutil.copyfile(attempt / "frames.jpg", directory / "frames.jpg")
            write_json(directory / "report.json", {
                "flux": FLUX, "gemma": GEMMA, "selection": candidate, "visual_review": review,
                "brand_sha256": brand_hash, "video": metrics,
            })
            return
        print("Visual QA rejected:", name, flush=True)
    raise RuntimeError("Rendered frames did not pass visual review")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("render", "deliver", "verify"))
    parser.add_argument("path", nargs="?", type=Path)
    args = parser.parse_args()
    if args.action == "verify":
        print(json.dumps(verify_video(args.path or OUT / "LIGHT.mp4")))
        return
    if args.action == "render":
        render_light(OUT)
        return
    report = json.loads((OUT / "report.json").read_text(encoding="utf-8"))
    video = OUT / "LIGHT.mp4"
    if report["visual_review"]["pass"] is not True or verify_video(video) != report["video"]:
        raise RuntimeError("LIGHT differs from the reviewed render")
    if report.get("telegram_message_id"):
        raise RuntimeError("This render already has a Telegram delivery receipt")
    message = deliver(video, TelegramAPI(env("TG_BOT_TOKEN"), "", env("TG_ADMIN_CHAT_ID")))
    report["telegram_message_id"] = message
    write_json(OUT / "report.json", report)
    print("LIGHT_TELEGRAM_MESSAGE_ID", message, flush=True)


if __name__ == "__main__":
    main()
