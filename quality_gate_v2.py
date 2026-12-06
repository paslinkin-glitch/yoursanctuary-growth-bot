"""Quality checks do not generate or publish content."""
import hashlib
import json
import math
import subprocess
from pathlib import Path

CRITERIA = ("jung", "dante", "reels", "mass_market", "composition", "motion", "sound", "copy")

def digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()

def technical_check(photo, video, copy):
    from PIL import Image
    errors = []
    if not photo and not video:
        errors.append("media_missing")
    if photo:
        with Image.open(photo) as im:
            if im.size != (1080, 1350):
                errors.append("photo_dimensions")
            im.verify()
    if video:
        probe = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(video)], capture_output=True, text=True, check=True, timeout=30)
        data = json.loads(probe.stdout)
        v = next((s for s in data["streams"] if s["codec_type"] == "video"), {})
        if (v.get("width"), v.get("height")) != (1080, 1920):
            errors.append("video_dimensions")
        from fractions import Fraction
        if Fraction(v.get("avg_frame_rate", "0/1")) != 30:
            errors.append("video_fps")
        if abs(float(data["format"]["duration"]) - 13) > 0.25:
            errors.append("video_duration")
        if not any(s["codec_type"] == "audio" for s in data["streams"]):
            errors.append("audio_missing")
    if not copy.strip():
        errors.append("copy_missing")
    return {"ok": not errors, "errors": errors, "hashes": {**{k: digest(v) for k,v in (("photo",photo),("video",video)) if v}, "copy": hashlib.sha256(copy.encode()).hexdigest()}}

def review_gate(technical, review):
    if technical.get("ok") is not True or not review.get("reviewer") or review.get("hashes") != technical.get("hashes"):
        return False
    if review.get("inspected_actual_media") is not True or review.get("rights_verified") is not True:
        return False
    scores = review.get("scores", {})
    notes = review.get("notes", {})
    criteria = CRITERIA if "video" in technical.get("hashes", {}) else tuple(k for k in CRITERIA if k not in ("motion", "sound"))
    return all(type(scores.get(k)) in (int,float) and math.isfinite(scores[k]) and 8 <= scores[k] <= 10 and isinstance(notes.get(k),str) and notes[k].strip() for k in criteria)
