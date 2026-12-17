"""Technical QC for the finished Reel. Numbers, statuses and codes only."""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

MAX_BYTES = 50_000_000
DURATION_RANGE = (9.75, 10.25)
FPS_RANGE = (29.9, 30.1)


def _run(args: list[str], timeout: int = 180) -> subprocess.CompletedProcess:
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout)


def probe(path: Path) -> dict:
    result = _run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_streams",
            "-show_format",
            "-of",
            "json",
            str(path),
        ],
        timeout=60,
    )
    if result.returncode:
        raise RuntimeError("FFPROBE_FAILED")
    return json.loads(result.stdout)


def _fraction(value: str | None) -> float:
    if not value:
        return 0.0
    if "/" in value:
        num, den = value.split("/", 1)
        try:
            return float(num) / float(den) if float(den) else 0.0
        except ValueError:
            return 0.0
    try:
        return float(value)
    except ValueError:
        return 0.0


def is_faststart(path: Path) -> bool:
    with path.open("rb") as file:
        head = file.read(65536)
    moov = head.find(b"moov")
    mdat = head.find(b"mdat")
    return moov != -1 and (mdat == -1 or moov < mdat)


def _detect(path: Path, filter_expr: str) -> str:
    result = _run(
        [
            "ffmpeg",
            "-hide_banner",
            "-nostats",
            "-i",
            str(path),
            "-an",
            "-vf",
            filter_expr,
            "-f",
            "null",
            "-",
        ],
        timeout=240,
    )
    return result.stderr


def qc(
    path: Path,
    *,
    allow_silent: bool = False,
    min_duration: float = DURATION_RANGE[0],
    max_duration: float = DURATION_RANGE[1],
) -> dict:
    path = Path(path)
    checks: list[dict] = []
    failures: list[str] = []

    def check(code: str, ok: bool, value=None) -> None:
        checks.append({"code": code, "ok": bool(ok), "value": value})
        if not ok:
            failures.append(code)

    size = path.stat().st_size if path.is_file() else 0
    check("FILE_PRESENT", path.is_file())
    check("SIZE_UNDER_50MB", 0 < size <= MAX_BYTES, size)

    try:
        info = probe(path)
    except RuntimeError:
        check("PROBE_OK", False)
        return {"ok": False, "failures": failures + ["PROBE_FAILED"], "checks": checks, "metadata": {}}

    streams = info.get("streams") or []
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if video is None:
        check("VIDEO_STREAM", False)
        return {"ok": False, "failures": failures + ["VIDEO_STREAM_MISSING"], "checks": checks, "metadata": {}}

    duration = float((info.get("format") or {}).get("duration") or 0)
    fps = _fraction(video.get("avg_frame_rate")) or _fraction(video.get("r_frame_rate"))
    metadata = {
        "duration": round(duration, 3),
        "width": int(video.get("width") or 0),
        "height": int(video.get("height") or 0),
        "fps": round(fps, 3),
        "video_codec": video.get("codec_name"),
        "pix_fmt": video.get("pix_fmt"),
        "profile": video.get("profile"),
        "audio_codec": audio.get("codec_name") if audio else None,
        "audio_sample_rate": int(audio.get("sample_rate") or 0) if audio else 0,
        "audio_channels": int(audio.get("channels") or 0) if audio else 0,
        "bytes": size,
        "faststart": is_faststart(path),
        "nb_frames": int(video.get("nb_frames") or 0) if str(video.get("nb_frames") or "").isdigit() else None,
    }

    check("DURATION_IN_RANGE", min_duration <= duration <= max_duration, metadata["duration"])
    check("WIDTH_1080", metadata["width"] == 1080, metadata["width"])
    check("HEIGHT_1920", metadata["height"] == 1920, metadata["height"])
    check("FPS_30", FPS_RANGE[0] <= fps <= FPS_RANGE[1], metadata["fps"])
    check("CODEC_H264", video.get("codec_name") == "h264", metadata["video_codec"])
    check("PIX_FMT_YUV420P", video.get("pix_fmt") == "yuv420p", metadata["pix_fmt"])
    if allow_silent and audio is None:
        check("AUDIO_MODE_SILENT", True, "silent")
    else:
        check("AUDIO_AAC_48K", bool(audio)
              and audio.get("codec_name") == "aac"
              and int(audio.get("sample_rate") or 0) == 48000,
              f"{metadata['audio_codec']}/{metadata['audio_sample_rate']}")
        check("AUDIO_STEREO", metadata["audio_channels"] == 2, metadata["audio_channels"])
    check("FASTSTART", metadata["faststart"], metadata["faststart"])

    decode = _run(
        ["ffmpeg", "-v", "error", "-xerror", "-i", str(path), "-f", "null", "-"],
        timeout=240,
    )
    check("DECODE_CLEAN", decode.returncode == 0 and not decode.stderr.strip(), decode.returncode)

    black = _detect(path, "blackdetect=d=0.6:pix_th=0.10:pic_th=0.98")
    black_spans = re.findall(r"black_duration:([0-9.]+)", black)
    check("NO_BLACK_FRAMES", not black_spans, [round(float(x), 2) for x in black_spans])

    freeze = _detect(path, "freezedetect=n=-60dB:d=2.5")
    freeze_spans = re.findall(r"freeze_duration:([0-9.]+)", freeze)
    check("NO_FROZEN_FRAMES", not freeze_spans, [round(float(x), 2) for x in freeze_spans])

    return {
        "ok": not failures,
        "failures": failures,
        "checks": checks,
        "metadata": metadata,
    }


def self_test() -> None:
    import tempfile
    from pathlib import Path as P

    with tempfile.TemporaryDirectory() as folder:
        a = P(folder) / "a.bin"
        a.write_bytes(b"\x00\x00\x00\x18ftypisom" + b"mdat" + b"moov")
        b = P(folder) / "b.bin"
        b.write_bytes(b"\x00\x00\x00\x18ftypisom" + b"moov" + b"mdat")
        assert is_faststart(a) is False
        assert is_faststart(b) is True
    assert _fraction("30/1") == 30.0
    assert _fraction("24/1") == 24.0
    assert _fraction(None) == 0.0
    print("VIDEO_QC_SELF_TEST_OK")


if __name__ == "__main__":
    self_test()
