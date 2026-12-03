"""Private five-scene editorial montage from the existing YOURSANCTUARY library."""
from __future__ import annotations
import argparse
import json
import subprocess
from pathlib import Path

# Exact source IDs and URLs verified in current PWA registries (YS-002).
SCENES = (
    ("sc-05", "Dusk Between the Tall Pines", "https://s3.twcstorage.ru/digital-sanctuary/mp4-1080-new/sc-05.mp4", 1),
    ("sc-10", "Dark Trunks in the Silent Forest", "https://s3.twcstorage.ru/digital-sanctuary/mp4-1080-new/sc-10.mp4", 3),
    ("sc-09", "Moss Keeps the Dark Forest Quiet", "https://s3.twcstorage.ru/digital-sanctuary/mp4-1080-new/sc-09.mp4", 5),
    ("sc-02", "Low Fog Under Dark Pines", "https://s3.twcstorage.ru/digital-sanctuary/mp4-1080-new/sc-02.mp4", 8),
    ("sc-16", "Light Cuts Through the Dark Canopy", "https://s3.twcstorage.ru/digital-sanctuary/mp4-1080-new/sc-16.mp4", 12),
)
SECONDS = 7
WIDTH, HEIGHT, FPS = 1080, 1920, 30
FADE = 0.6
DURATION = len(SCENES)*SECONDS - (len(SCENES)-1)*FADE
SCORE = "https://s3.twcstorage.ru/digital-sanctuary/audio-score-v1/part1-entry.m4a"
CAPTION = (
    "Сумерки между деревьями\n\n"
    "Туман движется между стволами. Свет на мгновение проступает сквозь ветви. "
    "Лес остаётся лесом.\n\n"
    "YOURSANCTUARY · визуальная история 01"
)


def run(args, timeout=180):
    result = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    if result.returncode:
        raise RuntimeError(f"{args[0]} failed: {result.stderr[-2500:]}")
    return result


def probe(path):
    return json.loads(run(["ffprobe", "-v", "error", "-show_streams",
                           "-show_format", "-of", "json", str(path)], 90).stdout)


def download_scene(url, destination):
    """Read the exact production MP4; use authorized S3 credentials if required."""
    import os
    import requests
    from urllib.parse import urlparse, unquote
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.hostname != "s3.twcstorage.ru" or not parsed.path.startswith(("/digital-sanctuary/mp4-1080-", "/digital-sanctuary/audio-score-v1/")):
        raise RuntimeError("Unexpected source URL")
    key = unquote(parsed.path[len("/digital-sanctuary/"):])
    if ".." in key.split("/") or not key.endswith((".mp4", ".m4a")):
        raise RuntimeError("Invalid source key")
    with requests.get(url, stream=True, timeout=(10,40), allow_redirects=False) as response:
        if response.status_code == 200:
            size = 0
            with destination.open("wb") as out:
                for chunk in response.iter_content(262144):
                    size += len(chunk)
                    if size > 40_000_000:
                        raise RuntimeError("Source size limit exceeded")
                    out.write(chunk)
            return
        if response.status_code not in (401,403):
            raise RuntimeError("Production MP4 HTTP " + str(response.status_code))
    access = os.environ.get("S3_ACCESS_KEY", "").strip()
    secret = os.environ.get("S3_SECRET_KEY", "").strip()
    if not access or not secret:
        raise RuntimeError("MP4 requires authorized S3 credentials; GitHub Secrets missing")
    import boto3
    from botocore.config import Config
    client = boto3.client("s3", endpoint_url="https://s3.twcstorage.ru",
                          region_name="ru-1", aws_access_key_id=access,
                          aws_secret_access_key=secret,
                          config=Config(signature_version="s3v4",
                                        s3={"addressing_style":"path"},
                                        connect_timeout=10, read_timeout=40,
                                        retries={"max_attempts":2}))
    response = client.get_object(Bucket="digital-sanctuary", Key=key)
    with response["Body"] as body, destination.open("wb") as out:
        total = 0
        for chunk in body.iter_chunks(chunk_size=262144):
            total += len(chunk)
            if total > 40_000_000:
                raise RuntimeError("Source size limit exceeded")
            out.write(chunk)


def build(directory):
    directory.mkdir(parents=True, exist_ok=True)
    parts, report = [], []
    for index, (scene, title, url, order) in enumerate(SCENES):
        source = directory / f"source-{index:02}.mp4"
        download_scene(url, source)
        meta = probe(source)
        if float(meta["format"]["duration"]) < SECONDS - 0.15:
            raise RuntimeError("Source too short: " + scene)
        parts.append(source)
        report.append({"id":scene,"title":title,"session_order":order,"source":url})
    score = directory / "score.m4a"
    download_scene(SCORE, score)
    if not any(s["codec_type"] == "audio" for s in probe(score)["streams"]):
        raise RuntimeError("Original project score contains no audio")
    output = directory / "YS-visual-story-01.mp4"
    cmd = ["ffmpeg","-hide_banner","-nostdin","-y","-loglevel","error",
           "-filter_complex_threads","2"]
    for part in parts:
        cmd += ["-threads","2","-i",str(part)]
    cmd += ["-stream_loop","-1","-i",str(score)]
    filters = []
    for i in range(len(parts)):
        filters.append(f"[{i}:v]scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=increase,crop={WIDTH}:{HEIGHT},setsar=1,fps={FPS},format=yuv420p,settb=1/30,setpts=PTS-STARTPTS,tpad=stop_mode=clone:stop_duration=0.15,trim=duration={SECONDS}[v{i}]")
    last = "v0"
    for i in range(1,len(parts)):
        label = f"x{i}"
        filters.append(f"[{last}][v{i}]xfade=transition=fade:duration={FADE}:offset={i*(SECONDS-FADE):.3f}[{label}]")
        last = label
    filters.append(f"[{last}]fade=t=out:st={DURATION-.5:.3f}:d=0.5[vout]")
    filters.append(f"[{len(parts)}:a]atrim=duration={DURATION:.3f},asetpts=PTS-STARTPTS,highpass=f=32,lowpass=f=9000,loudnorm=I=-18:TP=-1.5:LRA=11,aresample=48000,afade=t=in:st=0:d=1.25,afade=t=out:st={DURATION-2:.3f}:d=2[aout]")
    cmd += ["-filter_complex",";".join(filters),"-map","[vout]","-map","[aout]",
            "-t",str(DURATION),"-c:v","libx264","-threads","2","-preset","fast","-crf","20",
            "-maxrate","5M","-bufsize","10M","-pix_fmt","yuv420p",
            "-c:a","aac","-b:a","192k","-ar","48000","-ac","2",
            "-movflags","+faststart",str(output)]
    run(cmd,480)
    audio_check = run(["ffmpeg","-hide_banner","-nostdin","-v","info","-i",str(output),
                       "-vn","-af","volumedetect,silencedetect=noise=-50dB:d=3","-f","null","-"],90)
    import re
    peak = re.search(r"max_volume:\s*(-?[\d.]+) dB",audio_check.stderr)
    if not peak or float(peak.group(1)) < -35 or "silence_start:" in audio_check.stderr:
        raise RuntimeError("Audio gate: missing or extended silent score")
    meta = probe(output)
    video = next(s for s in meta["streams"] if s["codec_type"] == "video")
    duration = float(meta["format"]["duration"])
    if (video["width"], video["height"], video["codec_name"]) != (WIDTH, HEIGHT, "h264"):
        raise RuntimeError("Unexpected output video format")
    if abs(duration - DURATION) > .5 or output.stat().st_size > 45_000_000:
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
         "audio_policy": "continuous original project score part1-entry, private review only", "score": SCORE, "crossfade_seconds": FADE},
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

    with output.open("rb") as video:
        message = telegram.api_call("sendVideo", {
            "chat_id": admin, "caption": caption, "supports_streaming": "true",
            "duration": round(DURATION), "width": WIDTH, "height": HEIGHT
        }, files={"video": (output.name, video, "video/mp4")}, timeout=150)
    if not message or not message.get("message_id"):
        raise RuntimeError("Missing Telegram message ID")
    print("VIDEO_PREVIEW_SENT", message["message_id"], flush=True)


if __name__ == "__main__":
    main()
