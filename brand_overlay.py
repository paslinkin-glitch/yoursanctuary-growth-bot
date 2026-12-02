"""Composite only the explicitly approved brand asset; never redraw it."""
from pathlib import Path
import base64
import binascii
import hashlib
import io
import re

from PIL import Image
from config import BASE_DIR, env


def load_approved_logo():
    bundled = BASE_DIR / "assets" / "brand" / "logo.png"
    path = Path(env("YS_BRAND_PNG", str(bundled)))
    if not path.is_absolute():
        path = BASE_DIR / path
    expected = env("YS_BRAND_SHA256").strip().lower()
    encoded = env("YS_BRAND_PNG_B64")
    if not expected and not encoded and path.resolve() == bundled.resolve():
        checksum = bundled.with_suffix(".sha256")
        if checksum.is_file():
            expected = checksum.read_text(encoding="ascii").strip().lower()
    if not re.fullmatch(r"[0-9a-f]{64}", expected):
        raise RuntimeError("YS_BRAND_SHA256: approved original logo hash required")
    if encoded:
        try:
            raw = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError):
            raise RuntimeError("Approved logo PNG encoding is invalid") from None
    elif path.is_file():
        raw = path.read_bytes()
    else:
        raise RuntimeError("Approved original logo PNG missing")
    if hashlib.sha256(raw).hexdigest() != expected:
        raise RuntimeError("Approved logo SHA256 mismatch")
    with Image.open(io.BytesIO(raw)) as source:
        if source.format != "PNG" or ("A" not in source.getbands() and "transparency" not in source.info):
            raise RuntimeError("Approved logo must be a transparent PNG")
        logo = source.convert("RGBA")
    alpha = logo.getchannel("A")
    bounds = alpha.getbbox()
    if bounds is None or alpha.getextrema()[0] == 255:
        raise RuntimeError("Logo transparency missing or empty")
    return logo.crop(bounds), expected


def apply_brand_overlay(image, approved):
    logo, digest = approved
    canvas = image.convert("RGBA")
    width, height = canvas.size
    margin = max(48, round(width * 0.05))
    logo = logo.copy()
    logo.thumbnail((round(width * 0.10), round(height * 0.065)), Image.Resampling.LANCZOS)
    x = width - margin - logo.width
    y = height - margin - logo.height
    if min(x, y) < 40:
        raise RuntimeError("Brand overlay outside safe area")
    canvas.alpha_composite(logo, (x, y))
    return canvas.convert("RGB"), {
        "sha256": digest,
        "box": [x, y, x + logo.width, y + logo.height],
        "source": "approved_png",
    }
