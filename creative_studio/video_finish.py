"""Cloud FFmpeg finishing: 9:16 1080x1920, 30 fps, H.264, AAC 48 kHz, faststart.

This step only post-processes a real generated clip. It never animates a still
photograph, never loops a short clip and never invents motion.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path

MAX_BYTES = 50_000_000
TITLE_START = 7.2
TITLE_FADE = 0.4


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_logo(logo: Path, checksum_file: Path) -> str:
    if not logo.is_file():
        raise RuntimeError("LOGO_MISSING")
    expected = checksum_file.read_text(encoding="utf-8").split()[0].strip().lower()
    actual = sha256(logo)
    if actual != expected:
        raise RuntimeError("LOGO_HASH_MISMATCH")
    return actual


def source_has_audio(path: Path) -> bool:
    result = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "a",
            "-show_entries",
            "stream=codec_type",
            "-of",
            "json",
            str(path),
        ],
        capture_output=True,
        text=True,
        timeout=60,
    )
    if result.returncode:
        raise RuntimeError("SOURCE_PROBE_FAILED")
    return bool(json.loads(result.stdout).get("streams"))


def source_duration(path: Path) -> float:
    result = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "json",
            str(path),
        ],
        capture_output=True,
        text=True,
        timeout=60,
    )
    if result.returncode:
        raise RuntimeError("SOURCE_PROBE_FAILED")
    return float(json.loads(result.stdout)["format"]["duration"])


def build_filter(title_file: Path, font: Path) -> str:
    title = (
        "drawtext="
        f"fontfile={font.as_posix()}:"
        f"textfile={title_file.as_posix()}:"
        "fontcolor=0xF1EDE3:fontsize=96:"
        "x=(w-text_w)/2:y=1210:"
        f"alpha='if(lt(t,{TITLE_START}),0,min(1,(t-{TITLE_START})/{TITLE_FADE}))'"
    )
    return (
        f"[1:v]scale=-1:150,format=rgba,fade=t=in:st={TITLE_START}:d={TITLE_FADE}:alpha=1[logo];"
        "[0:v]scale=1080:1920:force_original_aspect_ratio=increase,"
        "crop=1080:1920,setsar=1,fps=30,format=yuv420p[base];"
        "[base][logo]overlay=x=(W-w)/2:y=H-h-280:format=auto[branded];"
        f"[branded]{title}[v]"
    )


def finish(
    source: Path,
    output: Path,
    *,
    title: str,
    logo: Path,
    font: Path,
    workdir: Path | None = None,
) -> dict:
    source, output = Path(source), Path(output)
    workdir = Path(workdir or output.parent)
    workdir.mkdir(parents=True, exist_ok=True)
    output.parent.mkdir(parents=True, exist_ok=True)

    duration = source_duration(source)
    if duration < 9.5:
        raise RuntimeError(f"SOURCE_TOO_SHORT:{duration:.2f}")

    title_file = workdir / "title.txt"
    title_file.write_text(title, encoding="utf-8")
    has_audio = source_has_audio(source)

    args = ["ffmpeg", "-v", "error", "-xerror", "-y", "-i", str(source)]
    args += ["-loop", "1", "-i", str(logo)]
    if not has_audio:
        args += ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
    args += ["-filter_complex", build_filter(title_file, font)]
    args += ["-map", "[v]"]
    if has_audio:
        args += ["-map", "0:a:0", "-af", "loudnorm=I=-18:TP=-1.5:LRA=9"]
    else:
        args += ["-map", "2:a:0"]
    args += [
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "18",
        "-profile:v",
        "high",
        "-level",
        "4.1",
        "-pix_fmt",
        "yuv420p",
        "-r",
        "30",
        "-g",
        "60",
        "-keyint_min",
        "30",
        "-sc_threshold",
        "0",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-ar",
        "48000",
        "-ac",
        "2",
        "-movflags",
        "+faststart",
        "-map_metadata",
        "-1",
        "-t",
        "10",
        str(output),
    ]
    result = subprocess.run(args, capture_output=True, text=True, timeout=900)
    if result.returncode or not output.is_file():
        raise RuntimeError("FFMPEG_FINISH_FAILED")

    size = output.stat().st_size
    attempts = 1
    if size > MAX_BYTES:
        args[args.index("18")] = "24"
        result = subprocess.run(args, capture_output=True, text=True, timeout=900)
        if result.returncode or not output.is_file():
            raise RuntimeError("FFMPEG_FINISH_FAILED")
        size = output.stat().st_size
        attempts = 2

    return {
        "source_duration": round(duration, 3),
        "source_audio": has_audio,
        "output_bytes": size,
        "encode_attempts": attempts,
        "title": title,
        "title_start": TITLE_START,
        "sha256": sha256(output),
    }
