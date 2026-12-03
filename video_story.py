"""Private five-scene editorial montage from the existing YOURSANCTUARY library."""
from __future__ import annotations
import argparse
import json
import subprocess
from pathlib import Path

ROOT = "https://s3.twcstorage.ru/digital-sanctuary/hls/"
SCENES = (
    ("dream-shadow-01", "Misty Mountains in Sao Vicente"),
    ("dream-shadow-03", "Glade in Fanal"),
    ("dream-trickster-04", "Water Splashing Against Rocks"),
    ("dream-trickster-05", "Calm Waves in a Gulf"),
    ("dream-path-01", "The Endless Horizon"),
)
SECONDS = 8
WIDTH, HEIGHT, FPS = 1080, 1920, 30
CAPTION = (
    "Черновик · Визуальная история №01\n\n"
    "За горизонтом\n\n"
    "Сначала всё скрыто туманом. Потом пространство обретает движение. "
    "И наконец остаётся только горизонт.\n\n"
    "YOURSANCTUARY"
)


def run(args, timeout=180):
    result = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    if result.returncode:
        raise RuntimeError(f"{args[0]} failed: {result.stderr[-2500:]}")
    return result


def probe(path):
    return json.loads(run(["ffprobe", "-v", "error", "-show_streams",
                           "-show_format", "-of", "json", str(path)], 90).stdout)


def download_scene(scene, directory):
    """Download a single HLS scene using authenticated, read-only S3 operations."""
    import os
    import boto3
    from botocore.config import Config
    from pathlib import PurePosixPath
    access = os.environ.get("S3_ACCESS_KEY", "").strip()
    secret = os.environ.get("S3_SECRET_KEY", "").strip()
    if not access or not secret:
        raise RuntimeError("S3 credentials missing from GitHub Actions secrets")
    client = boto3.client("s3", endpoint_url="https://s3.twcstorage.ru",
                          region_name="ru-1", aws_access_key_id=access,
                          aws_secret_access_key=secret,
                          config=Config(signature_version="s3v4",
                                        s3={"addressing_style": "path"},
                                        connect_timeout=10, read_timeout=40,
                                        retries={"max_attempts": 2}))
    prefix = "hls/" + scene + "/"
    directory.mkdir(parents=True, exist_ok=True)
    total = 0
    count = 0
    # Only the selected scene prefix, never list or copy the entire bucket.
    for page in client.get_paginator("list_objects_v2").paginate(
            Bucket="digital-sanctuary", Prefix=prefix):
        for item in page.get("Contents", []):
            key = item["Key"]
            if not key.startswith(prefix):
                raise RuntimeError("Unexpected S3 prefix")
            relative = key[len(prefix):]
            if not relative or relative.endswith("/"):
                continue
            rel = PurePosixPath(relative)
            if rel.is_absolute() or ".." in rel.parts:
                raise RuntimeError("Invalid object path")
            total += int(item["Size"])
            count += 1
            if total > 250_000_000 or count > 500:
                raise RuntimeError("Scene download exceeds safety limit")
            dest = directory.joinpath(*rel.parts)
            dest.parent.mkdir(parents=True, exist_ok=True)
            client.download_file("digital-sanctuary", key, str(dest))
    master = directory / "master.m3u8"
    if not master.is_file():
        raise RuntimeError("Master playlist missing: " + scene)
    # Reject external playlist references and encrypted HLS rather than trying
    # to fetch outside the authorized scene directory.
    import re
    for playlist in directory.rglob("*.m3u8"):
        for line in playlist.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if not line:
                continue
            if line.startswith("#EXT-X-KEY") and "METHOD=NONE" not in line:
                raise RuntimeError("Encrypted HLS is not supported")
            refs = re.findall(r'URI="([^"]+)"', line) if line.startswith("#") else [line]
            for ref in refs:
                ref_path = PurePosixPath(ref)
                if "://" in ref or ref.startswith("/") or ".." in ref_path.parts or "?" in ref:
                    raise RuntimeError("External or unsafe HLS reference")
    print("S3_SCENE_READY", scene, count, total, flush=True)
    return master


def build(directory):
    directory.mkdir(parents=True, exist_ok=True)
    parts, report = [], []
    for index, (scene, title) in enumerate(SCENES):
        url = ROOT + scene + "/master.m3u8"
        local_playlist = download_scene(scene, directory / ("hls-" + scene))
        source = directory / f"source-{index:02}.mp4"
        # Only fetch the selected project-owned storage URLs. Preserve source
        # streams before normalization and trim away the opening second.
        run(["ffmpeg", "-hide_banner", "-nostdin", "-y", "-loglevel", "error",
             "-protocol_whitelist", "file", "-i", str(local_playlist), "-t", "11",
             "-map", "0:v:0", "-map", "0:a:0?", "-c", "copy",
             "-movflags", "+faststart", str(source)], 150)
        meta = probe(source)
        streams = meta["streams"]
        audio = any(s["codec_type"] == "audio" for s in streams)
        if float(meta["format"]["duration"]) < SECONDS + 1:
            raise RuntimeError("Source too short: " + scene)
        part = directory / f"part-{index:02}.mp4"
        cmd = ["ffmpeg", "-hide_banner", "-nostdin", "-y", "-loglevel", "error",
               "-ss", "1", "-i", str(source)]
        if not audio:
            cmd += ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
        cmd += ["-map", "0:v:0", "-map", "0:a:0" if audio else "1:a:0",
                "-vf", f"scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=increase,crop={WIDTH}:{HEIGHT},setsar=1,fps={FPS}",
                "-af", ("loudnorm=I=-16:TP=-1.5:LRA=11,aresample=48000,"
                        "afade=t=in:st=0:d=0.25,afade=t=out:st=7.6:d=0.4,apad"
                        if audio else "aresample=48000"),
                "-t", str(SECONDS), "-c:v", "libx264", "-preset", "fast",
                "-crf", "20", "-maxrate", "5M", "-bufsize", "10M",
                "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k",
                "-ar", "48000", "-ac", "2", "-movflags", "+faststart", str(part)]
        run(cmd, 180)
        part_meta = probe(part)
        if abs(float(part_meta["format"]["duration"])-SECONDS) > .2:
            raise RuntimeError("Incomplete scene: " + scene)
        parts.append(part)
        report.append({"id": scene, "title": title, "original_audio": audio,
                       "seconds": SECONDS, "source": url})
        print("SCENE_OK", scene, "original_audio", audio, flush=True)
    playlist = directory / "concat.txt"
    playlist.write_text("".join("file '" + p.name + "'\n" for p in parts), encoding="utf-8")
    output = directory / "YS-visual-story-01.mp4"
    run(["ffmpeg", "-hide_banner", "-nostdin", "-y", "-loglevel", "error",
         "-f", "concat", "-safe", "1", "-i", str(playlist),
         "-c", "copy", "-movflags", "+faststart", str(output)])
    meta = probe(output)
    video = next(s for s in meta["streams"] if s["codec_type"] == "video")
    duration = float(meta["format"]["duration"])
    if (video["width"], video["height"], video["codec_name"]) != (WIDTH, HEIGHT, "h264"):
        raise RuntimeError("Unexpected output video format")
    if abs(duration - len(SCENES)*SECONDS) > .5 or output.stat().st_size > 45_000_000:
        raise RuntimeError("Output duration or upload size invalid")
    # Decode the whole output; flag extended black or frozen intervals.
    check = run(["ffmpeg", "-hide_banner", "-nostdin", "-v", "info", "-xerror",
                 "-i", str(output), "-an",
                 "-vf", "blackdetect=d=0.7:pix_th=0.10:pic_th=0.98,freezedetect=n=-60dB:d=1.5",
                 "-f", "null", "-"], 180)
    warnings = [line.strip() for line in check.stderr.splitlines()
                if "black_start:" in line or "freeze_start:" in line]
    (directory / "report.json").write_text(json.dumps(
        {"duration": duration, "bytes": output.stat().st_size, "scenes": report,
         "warnings": warnings, "publication_rights": "not verified; private review only",
         "audio_policy": "source audio where present, silence otherwise; no external music"},
        ensure_ascii=False, indent=2), encoding="utf-8")
    if warnings:
        raise RuntimeError("Quality gate flagged possible black/frozen video: " + "; ".join(warnings))
    return output, report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--admin-preview", action="store_true", required=True)
    args = parser.parse_args()
    from config import env
    from telegram_client import TelegramAPI
    admin = env("TG_ADMIN_CHAT_ID")
    if not admin:
        raise RuntimeError("Missing administrator chat")
    telegram = TelegramAPI(env("TG_BOT_TOKEN"), "", admin)
    if telegram.get_chat(admin).get("type") != "private":
        raise RuntimeError("Private administrator chat required")
    output, scenes = build(Path("state/video-pilot"))
    caption = CAPTION
    if not all(s["original_audio"] for s in scenes):
        caption += "\n\nТест: в части исходников нет звука. Музыка не добавлена."
    with output.open("rb") as video:
        message = telegram.api_call("sendVideo", {
            "chat_id": admin, "caption": caption, "supports_streaming": "true",
            "duration": len(SCENES)*SECONDS, "width": WIDTH, "height": HEIGHT
        }, files={"video": (output.name, video, "video/mp4")}, timeout=150)
    if not message or not message.get("message_id"):
        raise RuntimeError("Missing Telegram message ID")
    print("VIDEO_PREVIEW_SENT", message["message_id"], flush=True)


if __name__ == "__main__":
    main()
