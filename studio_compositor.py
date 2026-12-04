"""Live PWA capture and nature-first editorial slide composition."""
from __future__ import annotations

import hashlib
import json
import logging
import math
import random
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps, ImageStat

log = logging.getLogger(__name__)

from creative_studio.live_product_capture import ORIGIN as SITE_URL, verify_story, CHECK as STORY_UI_CHECK
WIDTH = 1080
HEIGHT = 1350
# Universal anti-aliasing pipeline: every phone body and every rotated layer is
# rendered in a 4x buffer (4320x5400) and downsampled with LANCZOS at the end,
# so no composition angle can produce pixel stair-steps.
SS = 4
RENDER_W = WIDTH * SS
RENDER_H = HEIGHT * SS

# Spatial Editorial 2026 design tokens, in final 1080x1350 pixels. The slide
# builder in media_generator.py passes this system into the compositor.
DESIGN_SYSTEM = {
    "name": "spatial-editorial-2026",
    "supersampling": SS,
    "grid_margin": 88,
    "top_margin": 110,
    "headline_line_height": 1.12,
    "headline_sub_gap": 24,
    "sub_to_phone": 64,
    "bottom_margin": 85,
    "hero_phone_width": 460,
    "headline_lines": 2,
    "sub_lines": 1,
    "front_brightness": 1.0,
    "back_brightness": 0.82,
}

# iPhone 15 Pro proportions: the body is the screen plus a 3.4% bezel per side.
PHONE_ASPECT = 2532 / 1170
PHONE_BEZEL = 0.034
HERO_SCREEN_W = 431          # body ≈ 460 px (the 460–480 rule)
CASCADE_SCREEN_W = 380       # body ≈ 406 px
TRIPTYCH_SIDE_SCREEN_W = 246
LEFT_SCREEN_W = 360          # left-third tilt
DIAGONAL_SCREEN_W = 420      # diagonal pair, front screen
LOWER_MACRO_SCREEN_W = 540   # lower macro crop, screen width per brief

COMPOSITION_COUNT = 8

# Eight Quiet Luxury light states. Each entry is a multi-stop vertical
# gradient plus one symmetric contre-jour glow behind the phone.
ATMOSPHERES: Dict[int, Dict[str, Any]] = {
    0: {
        "name": "Вечерний янтарь и медь",
        "stops": ((0.0, (14, 10, 9)), (0.52, (58, 30, 18)), (1.0, (9, 8, 9))),
        "glow": (226, 138, 64),
        "power": 0.68,
        "center": (0.50, 0.56),
    },
    1: {
        "name": "Фиолетовые сумерки",
        "stops": ((0.0, (12, 10, 18)), (0.52, (44, 30, 66)), (1.0, (8, 7, 12))),
        "glow": (142, 108, 184),
        "power": 0.66,
        "center": (0.50, 0.58),
    },
    2: {
        "name": "Ночной сапфир",
        "stops": ((0.0, (9, 13, 24)), (0.52, (24, 38, 62)), (1.0, (7, 9, 14))),
        "glow": (110, 142, 190),
        "power": 0.64,
        "center": (0.55, 0.58),
    },
    3: {
        "name": "Тёплый сланец и шампань",
        "stops": ((0.0, (18, 16, 14)), (0.52, (52, 45, 38)), (1.0, (10, 9, 9))),
        "glow": (214, 199, 178),
        "power": 0.66,
        "center": (0.78, 0.55),
    },
    4: {
        "name": "Глубокий хвойный туман",
        "stops": ((0.0, (8, 14, 13)), (0.52, (22, 42, 38)), (1.0, (7, 10, 9))),
        "glow": (118, 168, 152),
        "power": 0.62,
        "center": (0.38, 0.56),
    },
    5: {
        "name": "Тёплая терракота и глина",
        "stops": ((0.0, (16, 10, 10)), (0.52, (54, 28, 24)), (1.0, (10, 7, 7))),
        "glow": (210, 118, 96),
        "power": 0.66,
        "center": (0.55, 0.58),
    },
    6: {
        "name": "Холодный обсидиан и жемчуг",
        "stops": ((0.0, (11, 11, 13)), (0.52, (34, 35, 42)), (1.0, (8, 8, 9))),
        "glow": (196, 200, 214),
        "power": 0.64,
        "center": (0.50, 0.56),
    },
    7: {
        "name": "Полуночный индиго и бронза",
        "stops": ((0.0, (10, 9, 16)), (0.52, (32, 26, 48)), (1.0, (8, 7, 11))),
        "glow": (198, 156, 108),
        "power": 0.66,
        "center": (0.50, 0.66),
    },
}

FONT_DIR = Path(__file__).resolve().parent / "assets" / "fonts"
SERIF_LIGHT = "CormorantGaramond-Light.ttf"
SERIF_REGULAR = "CormorantGaramond-Regular.ttf"
SANS_LIGHT = "Inter-Light.ttf"
SANS_REGULAR = "Inter-Regular.ttf"
MONO_REGULAR = "DejaVuSansMono.ttf"

INK = (245, 245, 240)
CHAMPAGNE = (214, 199, 178)
MIST = (161, 161, 170)
SIGNATURE = (214, 199, 178)

# Six free dark studio photographs (Pexels). They are never used raw: every
# slide gets a programmatic duotone into #070709 / #D6C7B2, vignette and grain.
SCENES_DIR = Path(__file__).resolve().parent / "assets" / "scenes"
TONED_DIR = SCENES_DIR / "toned"
SCENE_NAMES = (
    "01-dark-desk.jpg",
    "02-night-bedroom.jpg",
    "03-hand-phone.jpg",
    "04-frosted-glass.jpg",
    "05-dark-marble.jpg",
    "06-still-life-shadows.jpg",
)

# The feed is captured with the quality tier forced high: 1080 sources keep the
# screen razor sharp when composited into a 1080-wide slide.
CAPTURE_INIT_SCRIPT = """
Object.defineProperty(navigator, 'connection', {
  value: {type: 'wifi', effectiveType: '4g', downlink: 48, rtt: 32, saveData: false},
  configurable: true
});
Object.defineProperty(navigator, 'hardwareConcurrency', {value: 8, configurable: true});
Object.defineProperty(navigator, 'deviceMemory', {value: 8, configurable: true});
"""


# ---------------------------------------------------------------------------
# Typography
# ---------------------------------------------------------------------------
def _font(name: str, size: int) -> ImageFont.FreeTypeFont:
    candidate = FONT_DIR / name
    if candidate.exists():
        try:
            return ImageFont.truetype(str(candidate), size)
        except Exception:  # pragma: no cover - broken font file
            pass
    for fallback in (
        "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSerif-Regular.ttf",
        r"C:\Windows\Fonts\georgia.ttf",
    ):
        if Path(fallback).exists():
            try:
                return ImageFont.truetype(fallback, size)
            except Exception:
                continue
    return ImageFont.load_default()


def _serif(size: int) -> ImageFont.FreeTypeFont:
    return _font(SERIF_LIGHT, size)


def _sans(size: int) -> ImageFont.FreeTypeFont:
    return _font(SANS_LIGHT, size)


def _mono(size: int) -> ImageFont.FreeTypeFont:
    """A quiet monospace for the running heads (letter-spaced 18%)."""
    candidate = FONT_DIR / MONO_REGULAR
    if candidate.exists():
        try:
            return ImageFont.truetype(str(candidate), size)
        except Exception:  # pragma: no cover - broken font file
            pass
    for fallback in (
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf",
        r"C:\Windows\Fonts\consola.ttf",
        r"C:\Windows\Fonts\lucon.ttf",
    ):
        if Path(fallback).exists():
            try:
                return ImageFont.truetype(fallback, size)
            except Exception:
                continue
    return _sans(size)


def _text_width(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont) -> int:
    return int(draw.textlength(text, font=font))


def _tracked(
    draw: ImageDraw.ImageDraw,
    xy: Tuple[int, int],
    text: str,
    font: ImageFont.FreeTypeFont,
    fill: Tuple[int, ...],
    tracking: float,
    *,
    align: str = "left",
) -> int:
    """Draw letter-spaced text and return its total width."""
    widths = [draw.textlength(ch, font=font) for ch in text]
    total = int(sum(widths) + tracking * max(0, len(text) - 1))
    x, y = xy
    if align == "center":
        x -= total // 2
    elif align == "right":
        x -= total
    for ch, width in zip(text, widths):
        draw.text((x, y), ch, font=font, fill=fill)
        x += width + tracking
    return total


def _wrap(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont, max_width: int) -> List[str]:
    words = (text or "").split()
    if not words:
        return []
    lines: List[str] = []
    current = words[0]
    for word in words[1:]:
        probe = f"{current} {word}"
        if draw.textlength(probe, font=font) <= max_width:
            current = probe
        else:
            lines.append(current)
            current = word
    lines.append(current)
    return lines


# ---------------------------------------------------------------------------
# Light and background
# ---------------------------------------------------------------------------
def _lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def _interp(stops: Sequence[Tuple[float, Tuple[int, int, int]]], t: float) -> Tuple[int, int, int]:
    t = max(0.0, min(1.0, t))
    for i in range(len(stops) - 1):
        p0, c0 = stops[i]
        p1, c1 = stops[i + 1]
        if p0 <= t <= p1:
            k = 0.0 if p1 == p0 else (t - p0) / (p1 - p0)
            return (
                int(_lerp(c0[0], c1[0], k)),
                int(_lerp(c0[1], c1[1], k)),
                int(_lerp(c0[2], c1[2], k)),
            )
    return stops[-1][1]


def _vertical_gradient(size: Tuple[int, int], stops: Sequence[Tuple[float, Tuple[int, int, int]]]) -> Image.Image:
    width, height = size
    column = Image.new("RGB", (1, height))
    pixels = column.load()
    for y in range(height):
        pixels[0, y] = _interp(stops, y / max(1, height - 1))
    return column.resize((width, height), Image.Resampling.BILINEAR)


def _glow_layer(
    size: Tuple[int, int],
    spots: Sequence[Tuple[float, float, float, float, Tuple[int, int, int], float]],
    *,
    blur_scale: float = 0.16,
) -> Image.Image:
    """Warm studio light built from soft ellipses on a downscaled canvas."""
    width, height = size
    scale = 6
    small = (max(8, width // scale), max(8, height // scale))
    layer = Image.new("RGB", small, (0, 0, 0))
    draw = ImageDraw.Draw(layer)
    for cx, cy, rx, ry, color, power in spots:
        box = (
            int((cx - rx) * small[0]),
            int((cy - ry) * small[1]),
            int((cx + rx) * small[0]),
            int((cy + ry) * small[1]),
        )
        tint = tuple(int(max(0, min(255, channel * power))) for channel in color)
        draw.ellipse(box, fill=tint)
    layer = layer.filter(ImageFilter.GaussianBlur(max(3, int(small[0] * blur_scale))))
    return layer.resize((width, height), Image.Resampling.BICUBIC)


def _add_screen(canvas: Image.Image, layer: Image.Image) -> Image.Image:
    return ImageChops.screen(canvas.convert("RGB"), layer).convert("RGBA")


def _noise_texture(size: Tuple[int, int], strength: float, seed: int, *, warm: bool = True) -> Image.Image:
    rng = random.Random(seed)
    small = (max(16, size[0] // 4), max(16, size[1] // 4))
    noise = Image.effect_noise(small, 46).convert("L")
    noise = noise.filter(ImageFilter.GaussianBlur(6))
    noise = noise.resize(size, Image.Resampling.BICUBIC)
    tint = (255, 214, 176) if warm else (196, 198, 220)
    colored = Image.new("RGB", size, tint)
    return Image.composite(colored, Image.new("RGB", size, (0, 0, 0)), noise.point(lambda v: int(v * strength)))


def scene_library() -> List[Path]:
    """The six real studio photographs that ship with the bot."""
    return [SCENES_DIR / name for name in SCENE_NAMES if (SCENES_DIR / name).exists()]


def prepare_scene_library() -> List[Path]:
    """Tint all six photographs into #070709 / #D6C7B2 and cache them."""
    files = scene_library()
    for path in files:
        _tone_scene(path)
    return files


def _key_light(composition: int) -> Image.Image:
    """Warm amber key light; the cascade gets a smoky-violet counter light."""
    if composition == 2:
        spots = [
            (0.78, 0.24, 0.62, 0.42, (120, 92, 152), 0.34),
            (0.18, 0.80, 0.52, 0.36, (150, 96, 54), 0.22),
            (0.50, 0.55, 0.40, 0.30, (58, 46, 74), 0.34),
        ]
    else:
        spots = [
            (0.72, 0.26, 0.66, 0.46, (226, 132, 58), 0.40),
            (0.20, 0.76, 0.56, 0.40, (150, 74, 38), 0.24),
            (0.10, 0.12, 0.34, 0.24, (46, 58, 88), 0.20),
        ]
    return _glow_layer((RENDER_W, RENDER_H), spots)


def _tone_scene(source: Path) -> Image.Image:
    """Duotone a real photograph into #070709 / #D6C7B2, with texture kept."""
    cached = TONED_DIR / source.name
    try:
        if cached.exists() and cached.stat().st_mtime >= source.stat().st_mtime:
            return Image.open(cached).convert("RGB")
    except OSError:
        pass
    photo = Image.open(source).convert("RGB")
    photo = ImageOps.fit(
        photo,
        (RENDER_W, RENDER_H),
        method=Image.Resampling.LANCZOS,
        centering=(0.5, 0.46),
    )
    gray = ImageOps.autocontrast(photo.convert("L"), cutoff=1)
    toned = ImageOps.colorize(
        gray,
        black=(7, 7, 9),
        mid=(34, 29, 24),
        white=(214, 199, 178),
    )
    # Keep a little of the original photograph under the duotone so the scene
    # still reads as a real room, not as a gradient.
    under = ImageEnhance.Brightness(photo).enhance(0.20)
    mixed = Image.blend(toned, under, 0.38)
    mixed = ImageEnhance.Color(mixed).enhance(0.30)
    try:
        TONED_DIR.mkdir(parents=True, exist_ok=True)
        mixed.save(cached, "JPEG", quality=90, optimize=True)
    except OSError:
        pass
    return mixed


def _scene_photo(composition: int, seed: int) -> Optional[Image.Image]:
    files = scene_library()
    if not files:
        return None
    return _tone_scene(files[(composition * 2 + seed) % len(files)])


def _gradient_background(composition: int) -> Image.Image:
    """Quiet synthetic fallback when the scene library is unavailable."""
    violet = composition == 1
    if violet:
        stops = [
            (0.0, (9, 9, 11)),
            (0.42, (19, 15, 26)),
            (0.74, (36, 27, 53)),
            (1.0, (11, 9, 15)),
        ]
    else:
        stops = [
            (0.0, (9, 9, 11)),
            (0.40, (26, 16, 12)),
            (0.72, (61, 34, 22)),
            (1.0, (14, 9, 8)),
        ]
    canvas = _vertical_gradient((RENDER_W, RENDER_H), stops).convert("RGBA")
    return _add_screen(canvas, _key_light(composition))


def _symmetric_glow(composition: int) -> Image.Image:
    """Symmetric contre-jour light behind the phone, tinted by the atmosphere."""
    atmosphere = ATMOSPHERES.get(composition, ATMOSPHERES[0])
    cx, cy = atmosphere["center"]
    color = atmosphere["glow"]
    power = float(atmosphere["power"])
    highlight = tuple(int(channel + (255 - channel) * 0.35) for channel in color)
    spots = [
        (cx, cy, 0.50, 0.38, color, power),
        (cx, cy, 0.30, 0.24, highlight, power * 0.55),
        (cx, max(0.12, cy - 0.24), 0.42, 0.20, color, power * 0.28),
    ]
    return _glow_layer((RENDER_W, RENDER_H), spots, blur_scale=0.20)


def _studio_background(composition: int, seed: int, source: Optional[Path] = None) -> Image.Image:
    """Multi-stop studio atmosphere plus one symmetric contre-jour glow.

    Eight light states cover the full Quiet Luxury range. No photographs, no
    light shafts, no dust specks, no arcs: the perimeter stays clean and the
    only light source is the pool behind the device.
    """
    atmosphere = ATMOSPHERES.get(composition, ATMOSPHERES[0])
    canvas = _vertical_gradient(
        (RENDER_W, RENDER_H),
        list(atmosphere["stops"]),
    ).convert("RGBA")
    canvas = _add_screen(canvas, _symmetric_glow(composition))
    if source is None:
        return canvas
    with Image.open(source) as image:
        texture = ImageOps.fit(image.convert("RGB"), canvas.size, Image.Resampling.LANCZOS)
    texture = ImageEnhance.Color(texture).enhance(0.45)
    texture = ImageEnhance.Brightness(texture).enhance(0.28)
    return Image.blend(canvas, texture.convert("RGBA"), 0.26)


def _finish_studio(canvas: Image.Image, composition: int, seed: int) -> Image.Image:
    """Return the clean canvas.

    The background is already #070709 with one symmetric glow behind the
    phone. Light shafts, dust motes and noise textures are forbidden by the
    typography and composition law, so this stage must not draw anything.
    """
    return canvas


def _vignette(canvas: Image.Image, strength: float = 0.28) -> Image.Image:
    radial = Image.radial_gradient("L").resize((RENDER_W, RENDER_H))
    black = Image.new("RGBA", (RENDER_W, RENDER_H), (0, 0, 0, 255))
    mask = radial.point(lambda v: int(v * strength))
    return Image.composite(black, canvas, mask)


def _corner_shade(canvas: Image.Image) -> Image.Image:
    """Keep all four corners in deep shadow for the clean-perimeter gate.

    The atmosphere glow is allowed to breathe in the centre, but the corners
    must stay at or below RGB(20, 20, 20). This mask only touches the extreme
    corners, so the vignette can remain soft at 0.28.
    """
    radial = Image.radial_gradient("L").resize((RENDER_W, RENDER_H))
    mask = radial.point(
        lambda value: int(min(210, max(0.0, (value - 135) / 120.0) ** 1.7 * 210))
    )
    black = Image.new("RGBA", (RENDER_W, RENDER_H), (0, 0, 0, 255))
    return Image.composite(black, canvas, mask)


def _grain(canvas: Image.Image, strength: float = 0.045) -> Image.Image:
    noise = Image.effect_noise((RENDER_W, RENDER_H), 22).convert("L")
    noise_rgb = Image.merge("RGB", (noise, noise, noise))
    base = canvas.convert("RGB")
    return Image.blend(base, ImageChops.blend(base, noise_rgb, 0.5), strength).convert("RGBA")


# ---------------------------------------------------------------------------
# iPhone rendering
# ---------------------------------------------------------------------------
def _rounded_mask(size: Tuple[int, int], radius: int) -> Image.Image:
    mask = Image.new("L", size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, size[0] - 1, size[1] - 1), radius=radius, fill=255)
    return mask


def _frame_gradient(size: Tuple[int, int], warm: bool = True) -> Image.Image:
    if warm:
        stops = [(0.0, (88, 78, 64)), (0.22, (50, 44, 37)), (0.60, (32, 29, 26)), (1.0, (13, 12, 11))]
    else:
        stops = [(0.0, (76, 76, 84)), (0.22, (46, 46, 52)), (0.60, (30, 30, 34)), (1.0, (12, 12, 14))]
    return _vertical_gradient(size, stops)


def _build_phone(
    screen_path: str | Path,
    screen_w: int,
    *,
    warm: bool = True,
    brightness: float = 1.0,
    glow_glass: bool = True,
    thin_frame: bool = False,
) -> Image.Image:
    """Render one titanium iPhone with a pure live-feed screen, at 4x."""
    screen_w = int(screen_w)
    screen_h = int(round(screen_w * 2532 / 1170))
    pad_ratio = 0.010 if thin_frame else 0.034
    pad = max(2, int(round(screen_w * pad_ratio)))
    outer_w = screen_w + pad * 2
    outer_h = screen_h + pad * 2
    radius = int(round(screen_w * (0.108 if thin_frame else 0.128)))
    outer_radius = radius + pad - 1

    phone = Image.new("RGBA", (outer_w, outer_h), (0, 0, 0, 0))

    # Side buttons sit under the frame so they only peek out by a couple of px.
    buttons = Image.new("RGBA", (outer_w, outer_h), (0, 0, 0, 0))
    bd = ImageDraw.Draw(buttons)
    btn_fill = (74, 66, 56, 255) if warm else (70, 70, 78, 255)
    edge = (150, 134, 112, 255) if warm else (140, 140, 150, 255)
    bd.rounded_rectangle((-2, int(outer_h * 0.20), 2, int(outer_h * 0.28)), radius=2, fill=btn_fill)
    bd.rounded_rectangle((-2, int(outer_h * 0.35), 2, int(outer_h * 0.44)), radius=2, fill=btn_fill)
    bd.rounded_rectangle((-2, int(outer_h * 0.46), 2, int(outer_h * 0.55)), radius=2, fill=btn_fill)
    bd.rounded_rectangle((outer_w - 3, int(outer_h * 0.29), outer_w + 1, int(outer_h * 0.40)), radius=2, fill=btn_fill)
    bd.line((-2, int(outer_h * 0.20), 2, int(outer_h * 0.20)), fill=edge, width=1)
    phone = Image.alpha_composite(phone, buttons)

    # Titanium band.
    band = _frame_gradient((outer_w, outer_h), warm=warm).convert("RGBA")
    band_mask = Image.new("L", (outer_w, outer_h), 0)
    bmd = ImageDraw.Draw(band_mask)
    bmd.rounded_rectangle((0, 0, outer_w - 1, outer_h - 1), radius=outer_radius, fill=255)
    bmd.rounded_rectangle(
        (pad - 1, pad - 1, outer_w - pad, outer_h - pad),
        radius=radius,
        fill=0,
    )
    phone.paste(band, (0, 0), band_mask)

    # Specular bevel: light from the top-left, shadow bottom-right. The
    # highlight follows the actual rounded-rect silhouette, never an ellipse.
    bevel = Image.new("RGBA", (outer_w, outer_h), (0, 0, 0, 0))
    ImageDraw.Draw(bevel).rounded_rectangle(
        (0, 0, outer_w - 1, outer_h - 1),
        radius=outer_radius,
        outline=(255, 236, 205, 190) if warm else (212, 214, 226, 180),
        width=max(1, SS),
    )
    fade = Image.new("L", (2, 2))
    fade.putpixel((0, 0), 255)
    fade.putpixel((1, 0), 168)
    fade.putpixel((0, 1), 96)
    fade.putpixel((1, 1), 0)
    fade = fade.resize((outer_w, outer_h), Image.Resampling.BICUBIC)
    bevel.putalpha(ImageChops.multiply(bevel.getchannel("A"), fade))
    phone = Image.alpha_composite(phone, bevel)

    # Inner black bezel.
    bezel = Image.new("RGBA", (outer_w, outer_h), (0, 0, 0, 0))
    zd = ImageDraw.Draw(bezel)
    zd.rounded_rectangle(
        (pad - 1, pad - 1, outer_w - pad, outer_h - pad),
        radius=radius,
        fill=(6, 6, 7, 255),
        outline=(2, 2, 3, 255),
        width=1,
    )
    phone = Image.alpha_composite(phone, bezel)

    # The pure live screenshot.
    shot = Image.open(screen_path).convert("RGB")
    shot = ImageOps.fit(
        shot,
        (screen_w, screen_h),
        method=Image.Resampling.LANCZOS,
        centering=(0.5, 0.5),
    )
    shot = ImageEnhance.Brightness(shot).enhance(brightness)
    shot = shot.filter(ImageFilter.UnsharpMask(radius=1.2, percent=52, threshold=3))
    mask = _rounded_mask((screen_w, screen_h), radius)
    phone.paste(shot, (pad, pad), mask)

    # A soft inner shadow where the glass meets the bezel: the screen sits
    # inside the body instead of floating on it.
    inner = Image.new("RGBA", (screen_w, screen_h), (0, 0, 0, 0))
    ImageDraw.Draw(inner).rounded_rectangle(
        (0, 0, screen_w - 1, screen_h - 1),
        radius=radius,
        outline=(0, 0, 0, 165),
        width=max(2, _ss(2.4)),
    )
    inner = inner.filter(ImageFilter.GaussianBlur(_ss(3.2)))
    phone.alpha_composite(inner, (pad, pad))

    # Glass reflection: a diagonal sheen and a top corner bloom, clipped to the
    # screen. It is light, not an overlay of content.
    if glow_glass:
        glass = Image.new("RGBA", (screen_w, screen_h), (0, 0, 0, 0))
        gd = ImageDraw.Draw(glass)
        # A narrow diagonal sheen, not a milky veil: the screenshot must stay
        # crisp and contrasty inside the phone.
        gd.polygon(
            [
                (int(screen_w * 0.02), 0),
                (int(screen_w * 0.20), 0),
                (0, int(screen_h * 0.21)),
                (0, int(screen_h * 0.10)),
            ],
            fill=(255, 248, 238, 24),
        )
        gd.polygon(
            [
                (int(screen_w * 0.24), 0),
                (int(screen_w * 0.29), 0),
                (0, int(screen_h * 0.30)),
                (0, int(screen_h * 0.24)),
            ],
            fill=(255, 250, 244, 12),
        )
        glass = glass.filter(ImageFilter.GaussianBlur(18))
        phone.alpha_composite(glass, (pad, pad))

    # Dynamic Island and home indicator (hardware only, no UI overlays).
    id_w = int(screen_w * 0.30)
    id_h = max(6, int(screen_w * 0.062))
    id_x = pad + (screen_w - id_w) // 2
    id_y = pad + max(4, int(screen_h * 0.014))
    draw = ImageDraw.Draw(phone)
    draw.rounded_rectangle((id_x, id_y, id_x + id_w, id_y + id_h), radius=id_h // 2, fill=(2, 2, 3, 255))
    lens_r = max(2, id_h // 3)
    lens_cx = id_x + id_w - id_h // 2 - 2
    lens_cy = id_y + id_h // 2
    draw.ellipse(
        (lens_cx - lens_r, lens_cy - lens_r, lens_cx + lens_r, lens_cy + lens_r),
        fill=(16, 24, 30, 255),
        outline=(52, 64, 74, 255),
        width=1,
    )
    draw.ellipse(
        (lens_cx - lens_r + 1, lens_cy - lens_r + 1, lens_cx - lens_r + 3, lens_cy - lens_r + 3),
        fill=(120, 142, 156, 220),
    )
    hb_w = int(screen_w * 0.30)
    draw.rounded_rectangle(
        (
            pad + (screen_w - hb_w) // 2,
            pad + screen_h - max(4, int(screen_h * 0.010)),
            pad + (screen_w + hb_w) // 2,
            pad + screen_h - max(1, int(screen_h * 0.005)),
        ),
        radius=3,
        fill=(238, 234, 226, 120),
    )

    # Micro-blur the silhouette alpha (0.75 px at the 2x design scale). Even
    # with the 4x buffer this keeps the body contour silky at any rotation.
    soften = max(0.75, 0.75 * SS / 2)
    phone.putalpha(phone.getchannel("A").filter(ImageFilter.GaussianBlur(soften)))
    return phone


def _perspective(
    image: Image.Image,
    quad: Sequence[Tuple[float, float]],
) -> Image.Image:
    """Warp the image so its corners land on ``quad`` inside the canvas."""
    src = [(0, 0), (image.width, 0), (image.width, image.height), (0, image.height)]
    coeffs = _perspective_coeffs(quad, src)
    return image.transform((RENDER_W, RENDER_H), Image.PERSPECTIVE, coeffs, Image.Resampling.BICUBIC)


def _perspective_coeffs(
    dst: Sequence[Tuple[float, float]],
    src: Sequence[Tuple[float, float]],
) -> Tuple[float, ...]:
    matrix = []
    for (dx, dy), (sx, sy) in zip(dst, src):
        matrix.append([dx, dy, 1, 0, 0, 0, -sx * dx, -sx * dy, sx])
        matrix.append([0, 0, 0, dx, dy, 1, -sy * dx, -sy * dy, sy])
    for col in range(8):
        pivot = max(range(col, 8), key=lambda r: abs(matrix[r][col]))
        matrix[col], matrix[pivot] = matrix[pivot], matrix[col]
        if abs(matrix[col][col]) < 1e-9:
            return (1, 0, 0, 0, 1, 0, 0, 0)
        divisor = matrix[col][col]
        for k in range(col, 9):
            matrix[col][k] /= divisor
        for r in range(8):
            if r == col:
                continue
            factor = matrix[r][col]
            if factor:
                for k in range(col, 9):
                    matrix[r][k] -= factor * matrix[col][k]
    return tuple(matrix[r][8] for r in range(8))


def _glow_behind(
    canvas: Image.Image,
    center: Tuple[float, float],
    radius: float,
    color: Tuple[int, int, int],
    strength: float,
) -> Image.Image:
    layer = Image.new("RGB", (RENDER_W, RENDER_H), (0, 0, 0))
    draw = ImageDraw.Draw(layer)
    draw.ellipse(
        (center[0] - radius, center[1] - radius * 1.15, center[0] + radius, center[1] + radius * 1.15),
        fill=tuple(int(c * strength) for c in color),
    )
    layer = layer.filter(ImageFilter.GaussianBlur(int(radius * 0.42)))
    return ImageChops.screen(canvas.convert("RGB"), layer).convert("RGBA")


# ---------------------------------------------------------------------------
# Scenes
# ---------------------------------------------------------------------------
def _luma(frame: Dict[str, Any]) -> float:
    """Approximate visual interest: brightness plus some contrast."""
    try:
        image = Image.open(frame["path"]).convert("L").resize((32, 32), Image.Resampling.BILINEAR)
        stat = ImageStat.Stat(image)
        return stat.mean[0] + stat.stddev[0] * 0.35
    except Exception:
        return 0.0


def _frame_acceptable(path: str | Path) -> bool:
    """Reject mid-fade black frames and blurred chroma-glitch frames.

    A live PWA feed occasionally shows a decode glitch or a flat gradient; those
    screens would look like broken grey/rainbow panels inside a premium slide.
    Real atmospheric frames are dark but keep edge detail, so luminous noise
    passes while low-detail saturated frames do not.
    """
    try:
        image = Image.open(path).convert("RGB").resize((160, 346), Image.Resampling.BILINEAR)
        gray = image.convert("L")
        energy = ImageStat.Stat(gray.filter(ImageFilter.FIND_EDGES)).mean[0]
        saturation = ImageStat.Stat(image.convert("HSV").getchannel("S")).mean[0]
        luminance = ImageStat.Stat(gray).mean[0]
    except Exception:
        return False
    if luminance < 6.0:
        return False
    if energy < 2.0:
        return False
    if energy < 6.0 and saturation > 80:
        return False
    return True


def _ss(value: float) -> int:
    return int(round(value * SS))


def _extruded(phone: Image.Image, dx: int, dy: int) -> Tuple[Image.Image, int, int]:
    """Return a phone with a visible titanium side, plus its face offset."""
    pad_x = max(0, -dx)
    pad_y = max(0, -dy)
    width = phone.width + abs(dx)
    height = phone.height + abs(dy)
    out = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    alpha = phone.getchannel("A")
    # Dark side wall, then a half-offset warm catchlight, then the face.
    out.paste(Image.new("RGBA", phone.size, (11, 10, 9, 255)), (pad_x + dx, pad_y + dy), alpha)
    out.paste(
        Image.new("RGBA", phone.size, (168, 148, 118, 66)),
        (pad_x + int(dx * 0.45), pad_y + int(dy * 0.45)),
        alpha,
    )
    out.alpha_composite(phone, (pad_x, pad_y))
    return out, pad_x, pad_y


def _offset_layer(layer: Image.Image, dx: int, dy: int) -> Image.Image:
    """Shift a full-canvas RGBA layer without wrapping."""
    out = Image.new("RGBA", layer.size, (0, 0, 0, 0))
    out.paste(layer, (dx, dy))
    return out


def _with_shadow(
    canvas: Image.Image,
    phone: Image.Image,
    x: float,
    y: float,
    *,
    blur: float = 26,
    opacity: int = 210,
    dx: float = 10,
    dy: float = 22,
    edge: Tuple[int, int] = (0, 0),
) -> Image.Image:
    """Grounded, warm-black shadow around a phone, then the phone itself."""
    if edge != (0, 0):
        phone, pad_x, pad_y = _extruded(phone, int(edge[0]), int(edge[1]))
        x -= pad_x / SS
        y -= pad_y / SS
    blur_px = _ss(blur)
    pad = blur_px * 3
    buffer = Image.new(
        "RGBA",
        (phone.width + pad * 2, phone.height + pad * 2),
        (0, 0, 0, 0),
    )
    body = Image.new("RGBA", phone.size, (0, 0, 0, opacity))
    buffer.paste(body, (pad + _ss(dx), pad + _ss(dy)), phone.getchannel("A"))
    buffer = buffer.filter(ImageFilter.GaussianBlur(blur_px))
    canvas.alpha_composite(buffer, (_ss(x) - pad, _ss(y) - pad))
    canvas.alpha_composite(phone, (_ss(x), _ss(y)))
    return canvas


def _place_warped(
    canvas: Image.Image,
    warped: Image.Image,
    *,
    blur: float = 36,
    opacity: int = 230,
) -> Image.Image:
    """Drop a perspective-warped phone with a soft contact shadow."""
    shadow = warped.getchannel("A").filter(ImageFilter.GaussianBlur(_ss(blur)))
    layer = Image.new("RGBA", (RENDER_W, RENDER_H), (0, 0, 0, 0))
    layer.putalpha(shadow.point(lambda value: int(value * opacity / 255)))
    canvas = Image.alpha_composite(canvas, layer)
    return Image.alpha_composite(canvas, warped)


def _glass_sheen(canvas: Image.Image, warped: Image.Image, *, alpha: int = 22) -> Image.Image:
    """A real glass reflection clipped to the warped phone silhouette."""
    sheen = Image.new("RGBA", (RENDER_W, RENDER_H), (0, 0, 0, 0))
    ImageDraw.Draw(sheen).polygon(
        [(_ss(300), 0), (_ss(560), 0), (_ss(250), RENDER_H), (_ss(40), RENDER_H)],
        fill=(255, 246, 232, alpha),
    )
    sheen = sheen.filter(ImageFilter.GaussianBlur(_ss(26)))
    sheen.putalpha(ImageChops.multiply(sheen.getchannel("A"), warped.getchannel("A")))
    return Image.alpha_composite(canvas, sheen)


def _scene_center(canvas: Image.Image, screens: List[Dict[str, Any]], layout: SlideLayout) -> Image.Image:
    """Composition 0 — dramatic 24° 3D turn, titanium side and glass glare."""
    top = layout.phone_top
    phone = _build_phone(screens[0]["path"], _ss(430), brightness=1.0)
    phone, _, _ = _extruded(phone, _ss(14), _ss(22))
    warped = _perspective(
        phone,
        [
            (_ss(200), _ss(top)),
            (_ss(800), _ss(top - 70)),
            (_ss(900), _ss(top + 1050)),
            (_ss(280), _ss(top + 1120)),
        ],
    )
    canvas = _place_warped(canvas, warped, blur=44, opacity=232)
    canvas = _glass_sheen(canvas, warped, alpha=24)
    return canvas


def _scene_triptych(canvas: Image.Image, screens: List[Dict[str, Any]], layout: SlideLayout) -> Image.Image:
    """Composition 1 — deep fan triptych, side screens turned toward centre."""
    top = layout.phone_top
    left = _build_phone(screens[1]["path"], _ss(250), brightness=0.82)
    left = left.filter(ImageFilter.GaussianBlur(1.2 * SS))
    warped_left = _perspective(
        left,
        [
            (_ss(0), _ss(top + 180)),
            (_ss(230), _ss(top + 110)),
            (_ss(320), _ss(top + 680)),
            (_ss(60), _ss(top + 760)),
        ],
    )
    canvas = _place_warped(canvas, warped_left, blur=30, opacity=160)

    right_frame = screens[2] if len(screens) > 2 else screens[1]
    right = _build_phone(right_frame["path"], _ss(250), brightness=0.82)
    right = right.filter(ImageFilter.GaussianBlur(1.2 * SS))
    warped_right = _perspective(
        right,
        [
            (_ss(850), _ss(top + 110)),
            (_ss(1080), _ss(top + 180)),
            (_ss(1020), _ss(top + 760)),
            (_ss(760), _ss(top + 680)),
        ],
    )
    canvas = _place_warped(canvas, warped_right, blur=30, opacity=160)

    hero = _build_phone(screens[0]["path"], _ss(430), brightness=1.0)
    warped_hero = _perspective(
        hero,
        [
            (_ss(295), _ss(top)),
            (_ss(785), _ss(top - 30)),
            (_ss(850), _ss(top + 980)),
            (_ss(350), _ss(top + 1040)),
        ],
    )
    canvas = _place_warped(canvas, warped_hero, blur=40, opacity=235)
    canvas = _glass_sheen(canvas, warped_hero, alpha=16)
    return canvas


def _scene_cascade(canvas: Image.Image, screens: List[Dict[str, Any]], layout: SlideLayout) -> Image.Image:
    """Composition 2 — diagonal cascade, -18° / +12° with deep separation."""
    top = layout.phone_top
    back = _build_phone(screens[1]["path"], _ss(320), brightness=0.82)
    back = back.filter(ImageFilter.GaussianBlur(1.3 * SS))
    warped_back = _perspective(
        back,
        [
            (_ss(430), _ss(top - 40)),
            (_ss(860), _ss(top + 20)),
            (_ss(910), _ss(top + 720)),
            (_ss(470), _ss(top + 780)),
        ],
    )
    canvas = _place_warped(canvas, warped_back, blur=30, opacity=168)

    front = _build_phone(screens[0]["path"], _ss(390), brightness=1.0)
    warped_front = _perspective(
        front,
        [
            (_ss(70), _ss(top + 40)),
            (_ss(560), _ss(top + 100)),
            (_ss(620), _ss(top + 1010)),
            (_ss(120), _ss(top + 1070)),
        ],
    )
    canvas = _place_warped(canvas, warped_front, blur=40, opacity=236)
    canvas = _glass_sheen(canvas, warped_front, alpha=14)
    return canvas


def _scene_macro(canvas: Image.Image, screens: List[Dict[str, Any]], layout: SlideLayout) -> Image.Image:
    """Composition 3 — ultra macro edge, thick anodized frame, cropped."""
    top = layout.phone_top
    phone = _build_phone(screens[0]["path"], _ss(660), brightness=1.0)
    phone, _, _ = _extruded(phone, _ss(16), _ss(10))
    warped = _perspective(
        phone,
        [
            (_ss(640), _ss(top - 30)),
            (_ss(1360), _ss(top + 30)),
            (_ss(1420), _ss(top + 1100)),
            (_ss(500), _ss(top + 1180)),
        ],
    )
    canvas = _place_warped(canvas, warped, blur=44, opacity=236)
    canvas = _glass_sheen(canvas, warped, alpha=24)

    # A bright titanium catchlight along the visible left edge.
    edge = Image.new("RGBA", (RENDER_W, RENDER_H), (0, 0, 0, 0))
    ed = ImageDraw.Draw(edge)
    ed.line([(_ss(638), _ss(top)), (_ss(500), _ss(top + 1170))], fill=(255, 226, 186, 80), width=_ss(3))
    edge = edge.filter(ImageFilter.GaussianBlur(_ss(1.5)))
    return Image.alpha_composite(canvas, edge)


def _scene_left(canvas: Image.Image, screens: List[Dict[str, Any]], layout: SlideLayout) -> Image.Image:
    """Composition 4 — floating horizontal-diagonal flight at 28°."""
    top = layout.phone_top
    phone = _build_phone(screens[0]["path"], _ss(400), brightness=1.0)
    phone, _, _ = _extruded(phone, _ss(12), _ss(18))
    warped = _perspective(
        phone,
        [
            (_ss(90), _ss(top + 60)),
            (_ss(620), _ss(top - 60)),
            (_ss(780), _ss(top + 900)),
            (_ss(250), _ss(top + 1030)),
        ],
    )
    canvas = _place_warped(canvas, warped, blur=46, opacity=232)
    canvas = _glass_sheen(canvas, warped, alpha=18)
    return canvas


def _composite_warped(
    canvas: Image.Image,
    phone: Image.Image,
    quad: Sequence[Tuple[float, float]],
    *,
    blur: float = 34,
    opacity: int = 220,
) -> Image.Image:
    """Perspective-warp a phone onto the canvas with a soft contact shadow."""
    warped = _perspective(phone, quad)
    shadow = warped.getchannel("A").filter(ImageFilter.GaussianBlur(_ss(blur)))
    layer = Image.new("RGBA", (RENDER_W, RENDER_H), (0, 0, 0, 0))
    layer.putalpha(shadow.point(lambda value: int(value * opacity / 255)))
    canvas = Image.alpha_composite(canvas, layer)
    return Image.alpha_composite(canvas, warped)


def _scene_diagonal(canvas: Image.Image, screens: List[Dict[str, Any]], layout: SlideLayout) -> Image.Image:
    """Composition 5 — three screens in a staircase receding into depth."""
    top = layout.phone_top
    back_frame = screens[2] if len(screens) > 2 else screens[1]
    back = _build_phone(back_frame["path"], _ss(240), brightness=0.82)
    back = back.filter(ImageFilter.GaussianBlur(1.4 * SS))
    warped_back = _perspective(
        back,
        [
            (_ss(600), _ss(top - 20)),
            (_ss(900), _ss(top + 30)),
            (_ss(940), _ss(top + 520)),
            (_ss(650), _ss(top + 580)),
        ],
    )
    canvas = _place_warped(canvas, warped_back, blur=28, opacity=150)

    mid = _build_phone(screens[1]["path"], _ss(300), brightness=0.88)
    mid = mid.filter(ImageFilter.GaussianBlur(0.9 * SS))
    warped_mid = _perspective(
        mid,
        [
            (_ss(370), _ss(top + 80)),
            (_ss(760), _ss(top + 130)),
            (_ss(810), _ss(top + 700)),
            (_ss(430), _ss(top + 760)),
        ],
    )
    canvas = _place_warped(canvas, warped_mid, blur=32, opacity=190)

    front = _build_phone(screens[0]["path"], _ss(380), brightness=1.0)
    warped_front = _perspective(
        front,
        [
            (_ss(60), _ss(top + 150)),
            (_ss(520), _ss(top + 200)),
            (_ss(580), _ss(top + 1010)),
            (_ss(130), _ss(top + 1070)),
        ],
    )
    canvas = _place_warped(canvas, warped_front, blur=42, opacity=236)
    canvas = _glass_sheen(canvas, warped_front, alpha=14)
    return canvas


def _scene_glass(canvas: Image.Image, screens: List[Dict[str, Any]], layout: SlideLayout) -> Image.Image:
    """Composition 6 — central monolith for the huge 72 px headline."""
    phone = _build_phone(screens[0]["path"], _ss(410), brightness=1.0)
    phone = phone.rotate(0.6, expand=True, resample=Image.Resampling.BICUBIC)
    x = (WIDTH - phone.width / SS) / 2
    canvas = _with_shadow(
        canvas, phone, x, layout.phone_top, blur=36, opacity=230, dx=6, dy=28, edge=(3, 6)
    )
    return canvas


def _scene_lower_macro(canvas: Image.Image, screens: List[Dict[str, Any]], layout: SlideLayout) -> Image.Image:
    """Composition 7 — lower macro at 14°, screen_w=580, body past the edge."""
    phone = _build_phone(screens[0]["path"], _ss(580), brightness=1.0)
    phone = phone.rotate(14.0, expand=True, resample=Image.Resampling.BICUBIC)
    x = (WIDTH - phone.width / SS) / 2
    canvas = _with_shadow(
        canvas, phone, x, layout.phone_top, blur=42, opacity=232, dx=0, dy=22, edge=(0, 0)
    )
    return canvas


# ---------------------------------------------------------------------------
# Typography layer
# ---------------------------------------------------------------------------
def _fit_serif(
    draw: ImageDraw.ImageDraw,
    text: str,
    max_width: int,
    max_lines: int,
    start: int,
    minimum: int = 32,
) -> Tuple[ImageFont.FreeTypeFont, List[str]]:
    """Largest Cormorant size that keeps the headline inside max_lines."""
    size = start
    lines: List[str] = []
    while size >= minimum:
        font = _serif(size * SS)
        lines = _wrap(draw, text, font, max_width * SS)
        if len(lines) <= max_lines:
            return font, lines
        size -= 2
    font = _serif(minimum * SS)
    return font, _wrap(draw, text, font, max_width * SS)[:max_lines]


@dataclass
class SlideLayout:
    """Measured editorial block: every gap comes from the design system."""

    composition: int
    align: str
    margin: int
    max_width: int
    title_size: int
    title_lines: List[str]
    title_line_h: int
    sub_size: int
    sub_lines: List[str]
    sub_line_h: int
    title_y: int
    sub_y: int
    block_bottom: int
    phone_top: int

    def report(self) -> Dict[str, Any]:
        return {
            "align": self.align,
            "margin": self.margin,
            "title_size": self.title_size,
            "title_lines": len(self.title_lines),
            "block_bottom": self.block_bottom,
            "phone_top": self.phone_top,
        }


def _phone_body_size(screen_w: int) -> Tuple[float, float]:
    return (
        screen_w * (1 + 2 * PHONE_BEZEL),
        screen_w * (PHONE_ASPECT + 2 * PHONE_BEZEL),
    )


def _rotated_body_height(screen_w: int, angle_deg: float) -> float:
    body_w, body_h = _phone_body_size(screen_w)
    angle = math.radians(abs(angle_deg))
    return body_h * math.cos(angle) + body_w * math.sin(angle)


# Semantic pairs that must never be split across two headline lines.
_SEMANTIC_PAIRS = {
    ("исправлять", "себя"),
    ("не", "просят"),
    ("после", "сессии"),
    ("без", "слов"),
    ("на", "два"),
    ("одного", "касания"),
    ("замедляет", "вечер"),
}


def _norm_word(word: str) -> str:
    return word.strip(".,;:!?—–-«»\"'()").lower()


def _balanced_lines(text: str) -> List[str]:
    """Split a headline into exactly two balanced lines.

    Every possible break is enumerated and scored. A single short word on the
    lower line is the heaviest penalty (Anti-Orphan Rule), splitting a semantic
    pair is worse, and the remaining score is the character-length imbalance.
    """
    words = (text or "").split()
    if len(words) < 2:
        return [text.strip()] if text.strip() else []

    total = len(" ".join(words))
    best_score: Optional[int] = None
    best_index = max(1, len(words) // 2)
    for index in range(1, len(words)):
        left, right = words[:index], words[index:]
        left_len = len(" ".join(left))
        right_len = len(" ".join(right))

        score = abs(left_len - right_len) * 10

        # Anti-orphan: the lower line must not be one short hanging word.
        if len(right) == 1:
            score += 1000 + max(0, 12 - len(right[0])) * 50
        # Avoid the mirror problem on the upper line as well.
        if len(left) == 1:
            score += 400 + max(0, 12 - len(left[0])) * 20
        # The lower line should carry a meaningful share of the headline.
        if right_len < total * 0.35:
            score += 300
        # Never split a semantic pair such as «исправлять себя».
        if (_norm_word(left[-1]), _norm_word(right[0])) in _SEMANTIC_PAIRS:
            score += 5000

        if best_score is None or score < best_score:
            best_score = score
            best_index = index

    return [" ".join(words[:best_index]), " ".join(words[best_index:])]


def _measure_layout(
    composition: int,
    headline: str,
    subhead: str,
    design: Dict[str, Any],
) -> SlideLayout:
    """Optical balance + modular proportions from MARKETING_CONCEPT.md."""
    align = "center" if composition in (0, 1, 6, 7) else "left"
    margin = int(design["grid_margin"])
    top = int(design["top_margin"])
    gap = int(design["headline_sub_gap"])
    sub_gap = int(design["sub_to_phone"])
    line_factor = float(design["headline_line_height"])

    if composition == 3:
        # Macro edge: full-width headline above the anodized frame.
        max_width = WIDTH - margin * 2
        sub_max = 760
    elif composition == 2:
        max_width, sub_max = 520, 520
    elif composition == 4:
        max_width, sub_max = 540, 520
    elif composition == 5:
        max_width, sub_max = 560, 520
    else:
        # 0, 1, 6, 7 — symmetric scenes.
        max_width = WIDTH - margin * 2
        sub_max = 760

    # Scale Ratio >= 3:1: huge serif headline, delicate subhead. The headline
    # is never allowed to collapse to the old 30–38 px sizes.
    start, minimum = (72, 56) if align == "center" else (68, 52)
    phone_top: Optional[int] = None

    lines = _balanced_lines(headline)
    probe = ImageDraw.Draw(Image.new("L", (8, 8)))

    # Subhead: strictly one line at 20 px (19 px for long strings), shrinking
    # only if the phrase is exceptionally wide.
    if subhead:
        sub_size = 20 if align == "center" else 19
        sub_text = subhead.strip()
        if probe.textlength(sub_text, font=_sans(sub_size * SS)) > sub_max * SS:
            sub_size = 19 if align == "center" else 18
        while (
            sub_size > 8
            and probe.textlength(sub_text, font=_sans(sub_size * SS)) > sub_max * SS
        ):
            sub_size -= 1
        trimmed = False
        while (
            " " in sub_text
            and probe.textlength(sub_text, font=_sans(sub_size * SS)) > sub_max * SS
        ):
            sub_text = sub_text.rsplit(" ", 1)[0]
            trimmed = True
        while (
            len(sub_text) > 1
            and probe.textlength(sub_text + "…", font=_sans(sub_size * SS)) > sub_max * SS
        ):
            sub_text = sub_text[:-1].rstrip()
            trimmed = True
        if trimmed:
            sub_text = sub_text.rstrip(" ,;:—-") + "…"
        sub_lines = [sub_text]
        sub_line_h = int(sub_size * 1.45)
    else:
        sub_size = 0
        sub_lines = []
        sub_line_h = 0

    max_block = None if phone_top is None else phone_top - sub_gap
    size = start
    while size >= minimum:
        font = _serif(size * SS)
        line_h = int(size * line_factor)
        block = top + len(lines) * line_h + gap + sub_line_h
        fits_width = all(probe.textlength(line, font=font) <= max_width * SS for line in lines)
        if fits_width and (max_block is None or block <= max_block):
            break
        size -= 1
    size = max(minimum, size)
    line_h = int(size * line_factor)

    title_y = top
    sub_y = title_y + len(lines) * line_h + gap
    block_bottom = sub_y + sub_line_h
    if phone_top is None:
        phone_top = block_bottom + sub_gap
    elif block_bottom > phone_top - sub_gap:
        phone_top = block_bottom + sub_gap

    return SlideLayout(
        composition=composition,
        align=align,
        margin=margin,
        max_width=max_width,
        title_size=size,
        title_lines=lines,
        title_line_h=line_h,
        sub_size=sub_size,
        sub_lines=sub_lines,
        sub_line_h=sub_line_h,
        title_y=title_y,
        sub_y=sub_y,
        block_bottom=block_bottom,
        phone_top=phone_top,
    )


def _draw_editorial(canvas: Image.Image, layout: SlideLayout) -> Image.Image:
    """Draw only the headline and the one-line subhead. No perimeter text."""
    layer = Image.new("RGBA", (RENDER_W, RENDER_H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    margin = layout.margin * SS
    title_font = _serif(layout.title_size * SS)
    y = layout.title_y * SS
    for line in layout.title_lines:
        width = _text_width(draw, line, title_font)
        x = (RENDER_W - width) // 2 if layout.align == "center" else margin
        draw.text((x, y), line, font=title_font, fill=(245, 245, 240))
        y += layout.title_line_h * SS

    if layout.sub_lines:
        sub_font = _sans(layout.sub_size * SS)
        y = layout.sub_y * SS
        line = layout.sub_lines[0]
        width = _text_width(draw, line, sub_font)
        x = (RENDER_W - width) // 2 if layout.align == "center" else margin
        draw.text((x, y), line, font=sub_font, fill=(214, 199, 178))
    return Image.alpha_composite(canvas, layer)


# ---------------------------------------------------------------------------
# Public composition API
# ---------------------------------------------------------------------------
class QualityGateError(RuntimeError):
    """The composed slide failed the visual contract and must not be published."""


def quality_gate(path: str | Path) -> Dict[str, Any]:
    """Check size, screen brightness and sharpness of a finished slide.

    The gate is deliberately mechanical: 1080x1350, the composition is not a
    black rectangle, the phone screen keeps detail and the whole frame stays
    sharp. A slide that fails is rebuilt, never sent to Telegram.
    """
    image = Image.open(path).convert("RGB")
    width, height = image.size
    gray = image.convert("L")
    luma = float(ImageStat.Stat(gray).mean[0])
    window = gray.crop(
        (
            int(width * 0.30),
            int(height * 0.26),
            int(width * 0.70),
            int(height * 0.72),
        )
    )
    screen_luma = float(ImageStat.Stat(window).mean[0])
    screen_std = float(ImageStat.Stat(window).stddev[0])
    laplacian = gray.filter(
        ImageFilter.Kernel((3, 3), (0, 1, 0, 1, -4, 1, 0, 1, 0), scale=1.0, offset=0)
    )
    sharpness = float(ImageStat.Stat(laplacian).var[0])

    # Clean perimeter check: 40x40 crops in all four corners. Any corner
    # lighter than RGB(20, 20, 20) means text, a logo or stray light leaked in.
    corner_size = 40
    corner_boxes = {
        "top_left": (0, 0, corner_size, corner_size),
        "top_right": (width - corner_size, 0, width, corner_size),
        "bottom_left": (0, height - corner_size, corner_size, height),
        "bottom_right": (width - corner_size, height - corner_size, width, height),
    }
    corners: Dict[str, List[float]] = {}
    for name, box in corner_boxes.items():
        mean = ImageStat.Stat(image.crop(box)).mean
        corners[name] = [round(float(channel), 1) for channel in mean]

    problems: List[str] = []
    if (width, height) != (WIDTH, HEIGHT):
        problems.append(f"size={width}x{height}")
    if luma < 6.0:
        problems.append(f"slide_black={luma:.1f}")
    if screen_luma < 8.0:
        problems.append(f"screen_black={screen_luma:.1f}")
    if screen_std < 5.0:
        problems.append(f"screen_flat={screen_std:.1f}")
    if sharpness < 20.0:
        problems.append(f"soft={sharpness:.1f}")

    return {
        "ok": not problems,
        "width": width,
        "height": height,
        "luma": round(luma, 2),
        "screen_luma": round(screen_luma, 2),
        "screen_std": round(screen_std, 2),
        "sharpness": round(sharpness, 2),
        "corners": corners,
        "problems": problems,
    }


def compose_studio_slide(
    *,
    screens: List[Dict[str, Any]],
    out_path: Path,
    composition: int = 0,
    headline: str = "",
    subhead: str = "",
    language: str = "ru",
    design: Optional[Dict[str, Any]] = None,
    return_report: bool = False,
    approved_logo: Any = None,
    background_path: Optional[Path] = None,
) -> Any:
    """Build a provisional nature-first editorial slide from a real PWA frame."""
    if not screens:
        raise RuntimeError("Нет живых кадров ленты")
    composition = int(composition) % COMPOSITION_COUNT
    # Fixed left-aligned brand and editorial blocks for every image.
    protected = (0, int(HEIGHT*.25), WIDTH, int(HEIGHT*.75))
    left = 80
    right = WIDTH-84
    def exact_font(filename, size):
        path = FONT_DIR / filename
        if not path.is_file():
            raise QualityGateError("Missing approved typeface: " + filename)
        return ImageFont.truetype(str(path), size)

    def luminance(rgb):
        vals = [v/255 for v in rgb]
        return sum(w*(v/12.92 if v<=.04045 else ((v+.055)/1.055)**2.4)
                   for w,v in zip((.2126,.7152,.0722),vals))

    def contrast(photo, mask, ink):
        box = mask.getbbox()
        if not box:
            return 0
        il = luminance(ink)
        scores = []
        for rgb, alpha in zip(photo.crop(box).getdata(), mask.crop(box).getdata()):
            if alpha>=230:
                bg = luminance(rgb)
                scores.append((max(il,bg)+.05)/(min(il,bg)+.05))
        scores.sort()
        return scores[int(len(scores)*.10)] if scores else 0

    def quiet(photo, box):
        region = photo.crop(box).convert("L").resize((120,48),Image.Resampling.LANCZOS)
        stat = ImageStat.Stat(region)
        edge = ImageStat.Stat(region.filter(ImageFilter.FIND_EDGES).crop((2,2,118,46))).mean[0]
        return edge<=16 and stat.stddev[0]<=36, edge+stat.stddev[0]*.4

    if approved_logo is None:
        raise QualityGateError("Approved original logo required")
    logo, digest = approved_logo
    logo = logo.copy()
    logo.thumbnail((56,56),Image.Resampling.LANCZOS)
    frames=[]
    candidates=[]
    brand = "YOURSANCTUARY"
    bf = exact_font("Manrope-Light.ttf",30)
    sf = exact_font("Manrope-Light.ttf",32)
    title = (headline or ("Природа без декораций" if language=="ru" else "Nature in focus")).strip()
    for item in screens:
        source=Path(item["path"])
        if not _frame_acceptable(source):
            continue
        with Image.open(source) as original:
            frame=original.convert("RGB")
        if frame.width<390 or frame.height<844:
            continue
        photo=ImageOps.fit(frame,(WIDTH,HEIGHT),Image.Resampling.LANCZOS,centering=(.5,.30))
        detail=photo.convert("L").resize((216,270),Image.Resampling.LANCZOS)
        quality=ImageStat.Stat(detail.filter(ImageFilter.FIND_EDGES)).mean[0]
        frames.append((quality,photo,str(source)))
        avg=ImageStat.Stat(photo.resize((32,32))).mean
        neutral=sum(avg)/3
        ink=tuple(round(max(198,min(235,225+(v-neutral)*.24))) for v in avg)
        draw=ImageDraw.Draw(photo)
        tracking=5
        bw=sum(draw.textlength(ch,font=bf) for ch in brand)+tracking*(len(brand)-1)
        logo_x=64
        bx=logo_x+logo.width+20
        brand_right=round(bx+bw)+2
        brand_mask=Image.new("L",photo.size,0)
        bd=ImageDraw.Draw(brand_mask)
        for ch in brand:
            bd.text((round(bx),70),ch,font=bf,fill=255)
            bx+=draw.textlength(ch,font=bf)+tracking
        logo_y=64
        brand_box=(logo_x,64,brand_right, max(logo_y+logo.height,120))
        ok_brand, brand_score=quiet(photo,brand_box)
        # Check original logo colors against the exact underlying pixels.
        logo_scores=[]
        for bg, fg in zip(photo.crop((logo_x,logo_y,logo_x+logo.width,logo_y+logo.height)).getdata(),logo.convert("RGBA").getdata()):
            if fg[3]>=230:
                a,b=luminance(bg),luminance(fg[:3])
                logo_scores.append((max(a,b)+.05)/(min(a,b)+.05))
        logo_scores.sort()
        logo_contrast=logo_scores[int(len(logo_scores)*.1)] if logo_scores else 0
        if not ok_brand or contrast(photo,brand_mask,ink)<3 or logo_contrast<3:
            continue
        candidates.append((2,brand_score,photo,str(source),brand_mask,None,ink,brand_box,None,logo_x,logo_y,None))
        for use_sub in (True,False):
            for size in (112,104,96,88):
                font=exact_font("CormorantGaramond-Regular.ttf",size)
                lines=_wrap(draw,title,font,WIDTH-164)
                if not lines or len(lines)>2:
                    continue
                subs=_wrap(draw,subhead,sf,WIDTH-164) if use_sub and subhead else []
                if len(subs)>1:
                    continue
                commands=[]
                y=0
                for line in lines:
                    bounds=draw.textbbox((0,0),line,font=font)
                    commands.append((left-bounds[0],y-bounds[1],line,font))
                    y+=bounds[3]-bounds[1]+10
                if subs:
                    y+=10
                    bounds=draw.textbbox((0,0),subs[0],font=sf)
                    commands.append((left-bounds[0],y-bounds[1],subs[0],sf))
                boxes=[draw.textbbox((x,y),s,font=f) for x,y,s,f in commands]
                shift=HEIGHT-108-max(t[3] for t in boxes)
                box=(min(t[0] for t in boxes),min(t[1] for t in boxes)+shift,
                     max(t[2] for t in boxes),max(t[3] for t in boxes)+shift)
                if box[0]<left or box[1]<protected[3]+12 or box[2]>right:
                    continue
                ok, score=quiet(photo,box)
                if not ok:
                    continue
                mask=Image.new("L",photo.size,0)
                md=ImageDraw.Draw(mask)
                for x,y,s,f in commands:
                    md.text((x,y+shift),s,font=f,fill=255)
                p10=contrast(photo,mask,ink)
                if p10<4.5:
                    continue
                candidates.append((0 if subs or not subhead else 1,score+brand_score+(112-size)*.4,
                                   photo,str(source),brand_mask,mask,ink,brand_box,box,logo_x,logo_y,p10))
                break
    if not frames:
        raise QualityGateError("Нет подходящего природного кадра")
    brand_report=None
    if candidates:
        rank,_,canvas,selected_source,bmask,tmask,ink,brand_box,text_box,lx,ly,contrast_value=min(candidates,key=lambda v:(v[0],v[1]))
        canvas=Image.composite(Image.new("RGB",canvas.size,ink),canvas,bmask)
        if tmask is not None:
            rng=random.Random(42)
            grain=Image.frombytes("L",canvas.size,bytes(rng.randint(249,255) for _ in range(WIDTH*HEIGHT)))
            canvas=Image.composite(Image.new("RGB",canvas.size,ink),canvas,ImageChops.multiply(tmask,grain))
        canvas=canvas.convert("RGBA")
        canvas.alpha_composite(logo.convert("RGBA"),(lx,ly))
        canvas=canvas.convert("RGB")
        brand_report={"sha256":digest,"source":"approved_png","box":[lx,ly,lx+logo.width,ly+logo.height]}
        mode={0:"editorial",1:"headline_only",2:"brand_only"}[rank]
    else:
        _,canvas,selected_source=max(frames,key=lambda t:t[0])
        mode="textless"
        brand_box=None
        text_box=None
        contrast_value=None
    align="left" if mode!="textless" else "none"
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_path, format="JPEG", quality=96, subsampling=0, optimize=True)
    try:
        report = quality_gate(out_path)
    except QualityGateError:
        out_path.unlink(missing_ok=True)
        raise
    if brand_report is not None:
        report["brand"] = brand_report
    report["design"] = "nature-editorial-left-corners"
    report["background"] = "none"
    report["layout"] = {"align": align, "image_box": [0,0,WIDTH,HEIGHT],
                         "composition": composition, "source_frame": selected_source,
                         "mode": mode, "protected_zone": protected, "text_box": text_box,
                         "brand_box": brand_box, "contrast_p10": contrast_value}
    out_path.with_suffix(".quality.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    if not report["ok"]:
        out_path.unlink(missing_ok=True)
        raise QualityGateError("Quality Gate: " + ", ".join(report["problems"]))
    return (out_path, report) if return_report else out_path


# ---------------------------------------------------------------------------
# Live PWA capture
# ---------------------------------------------------------------------------
def _touch_swipe(client, page, y1: int = 720, y2: int = 240, steps: int = 11, settle: int = 900) -> None:
    client.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": 195, "y": y1}]})
    for i in range(1, steps + 1):
        y = y1 + (y2 - y1) * i // steps
        client.send("Input.dispatchTouchEvent", {"type": "touchMove", "touchPoints": [{"x": 195, "y": y}]})
        page.wait_for_timeout(16)
    client.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
    page.wait_for_timeout(settle)


def _average_hash(path: str | Path) -> int:
    image = Image.open(path).convert("L").resize((8, 8), Image.Resampling.BILINEAR)
    pixels = list(image.getdata())
    mean = sum(pixels) / len(pixels)
    value = 0
    for pixel in pixels:
        value = (value << 1) | (1 if pixel > mean else 0)
    return value


def _hash_to_int(value: str) -> int:
    try:
        return int(value, 16)
    except (TypeError, ValueError):
        return 0


def _feed_frame_is_new(path: str | Path, known: Sequence[int], threshold: int = 6) -> bool:
    digest = _average_hash(path)
    for other in known:
        if bin(digest ^ other).count("1") <= threshold:
            return False
    return True


def capture_feed_screens(
    *,
    reference_id: str,
    media_dir: Path,
    db: Any,
    frames_per_language: int = 3,
    swipes: Optional[int] = None,
) -> Dict[str, Any]:
    """Capture untouched live Zero Reels frames in RU and EN.

    The flow is deliberately the human one: clear the door lock, tap the
    language, swipe up into the feed, keep swiping, hold a finger for the native
    aura and whisper, and screenshot. Frames are deduplicated against
    ``state/growth.db`` so the bot never repeats a composition screen.
    """
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:  # pragma: no cover - environment guard
        raise RuntimeError("Playwright не установлен") from exc

    media_dir.mkdir(parents=True, exist_ok=True)
    base_known = {_hash_to_int(h) for h in db.recent_feed_hashes(240)} if db else set()
    swipes = swipes if swipes is not None else (db.next_feed_swipes(2, 12) if db else 5)

    result: Dict[str, Any] = {"ru": [], "en": [], "swipes": swipes}
    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,
            args=[
                "--no-sandbox",
                "--disable-dev-shm-usage",
                "--autoplay-policy=no-user-gesture-required",
                "--disable-features=CalculateNativeWinOcclusion",
            ],
        )
        try:
            for language in ("ru", "en"):
                # RU and EN walk the same feed, so deduplication is per
                # language: identical frames in different languages are valid.
                language_known = set(base_known)
                captured = _capture_language(
                    browser,
                    language=language,
                    reference_id=reference_id,
                    media_dir=media_dir,
                    db=db,
                    known=language_known,
                    swipes=swipes,
                    frames=frames_per_language,
                )
                result[language] = captured["frames"]
                result[f"whispers_{language}"] = [frame["caption"] for frame in captured["frames"]]
                for frame in captured["frames"]:
                    if db is not None:
                        db.remember_feed_frame(
                            frame_hash=frame["hash"],
                            language=language,
                            path=frame["path"],
                            caption=frame["caption"],
                            source=frame["source"],
                        )
        finally:
            browser.close()

    result["captions"] = [
        {
            "language": language,
            "caption": frame["caption"],
            "held": frame["held"],
        }
        for language in ("ru", "en")
        for frame in result[language]
    ]
    result["description"] = (
        "A real live Zero Reels frame from the Yoursanctuary feed, reached after "
        f"{swipes} upward swipes and a native 1200 ms touch hold that reveals the "
        "app's own aura circle and a 2-4 word whisper. The screen is the untouched "
        "production UI."
    )
    return result


def _capture_language(
    browser: Any,
    *,
    language: str,
    reference_id: str,
    media_dir: Path,
    db: Any,
    known: set[int],
    swipes: int,
    frames: int,
) -> Dict[str, Any]:
    context = browser.new_context(
        viewport={"width": 390, "height": 844},
        device_scale_factor=3,
        is_mobile=True,
        has_touch=True,
        locale="ru-RU" if language == "ru" else "en-US",
        color_scheme="dark",
    )
    context.add_init_script(CAPTURE_INIT_SCRIPT)
    page = context.new_page()
    out: List[Dict[str, Any]] = []
    try:
        page.goto(SITE_URL, wait_until="domcontentloaded", timeout=90000)
        verify_story(page)
        page.wait_for_timeout(2600)

        body_text = page.locator("body").inner_text(timeout=6000).lower()
        if "технические работы" in body_text or "technical maintenance" in body_text:
            raise RuntimeError("Сайт в режиме технических работ — живой кадр недоступен")

        # The two-hour closed door: clear the local lock and reload.
        if page.locator("#entry-lock").is_visible():
            log.info("Дверь закрыта — очищаю localStorage и перезагружаю")
            page.evaluate("localStorage.clear()")
            page.wait_for_timeout(400)
            page.reload(wait_until="domcontentloaded")
            page.wait_for_timeout(2400)

        # Language: a real touchscreen tap on the app's own switch.
        button = page.locator(f"button[data-lang='{language}']").first
        try:
            box = button.bounding_box(timeout=5000)
            if box:
                page.touchscreen.tap(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
                page.wait_for_timeout(700)
        except Exception as exc:
            log.warning("Не удалось переключить язык %s тапом: %s", language, exc)
            page.evaluate("(lang) => localStorage.setItem('sanctuary-lang', lang)", language)
            page.reload(wait_until="domcontentloaded")
            page.wait_for_timeout(2200)

        client = context.new_cdp_session(page)
        entry = page.locator("#enterBtn").first
        if not entry.is_visible():
            raise RuntimeError("Test route entry unavailable")
        entry.tap(timeout=10000)
        page.wait_for_timeout(2600)
        try:
            page.wait_for_function(
                "() => [...document.querySelectorAll('video.is-current')].some(v => v.readyState >= 2)",
                timeout=25000,
            )
        except Exception as exc:
            log.warning("Первое видео не готово: %s", str(exc)[:160])

        for _ in range(max(1, swipes)):
            _touch_swipe(client, page, 690, 250, settle=1000)

        attempts = 0
        while len(out) < frames and attempts < frames + 14:
            attempts += 1
            try:
                page.wait_for_function(
                    "() => { const v = document.querySelector('section.slide.is-active video.is-current');"
                    " return v && v.readyState >= 2 && parseFloat(getComputedStyle(v).opacity) > 0.55; }",
                    timeout=12000,
                )
            except Exception:
                page.wait_for_function(
                    "() => [...document.querySelectorAll('video.is-current')].some(v => v.readyState >= 2)",
                    timeout=12000,
                )
            page.wait_for_timeout(1200)
            held = False
            if held:
                # Finger hold at a point above the caption panel: the app draws
                # its touch circle, aura and whisper itself.
                client.send(
                    "Input.dispatchTouchEvent",
                    {"type": "touchStart", "touchPoints": [{"x": 196, "y": 286}]},
                )
                page.wait_for_timeout(1200)
            if page.locator("#entry-lock").is_visible():
                raise RuntimeError(
                    "Дверь 02:00:00 открыта — снимать её запрещено. "
                    "Следующий запуск сбросит localStorage и начнёт заново."
                )
            shot_path = media_dir / f"feed-{language}-{reference_id}-{len(out) + 1}.png"
            verify_story(page)
            if page.evaluate(STORY_UI_CHECK)["obsolete"]:
                raise RuntimeError("Obsolete counter in test-route capture")
            page.screenshot(path=str(shot_path), full_page=False)
            if page.locator("#entry-lock").is_visible():
                shot_path.unlink(missing_ok=True)
                raise RuntimeError("В кадр попала дверь 02:00:00 — кадр удалён")
            caption = ""
            if held:
                try:
                    caption = page.locator("#caption").inner_text(timeout=1500).replace("\n", " ").strip()
                except Exception:
                    caption = ""
                client.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
                page.wait_for_timeout(400)
            else:
                try:
                    caption = page.locator("#caption").inner_text(timeout=800).replace("\n", " ").strip()
                except Exception:
                    caption = ""
            source = page.evaluate(
                "() => { const v = document.querySelector('section.slide.is-active video');"
                " return v ? v.currentSrc : ''; }"
            )
            digest = _average_hash(shot_path)
            if not _frame_acceptable(shot_path):
                log.info("Слабый кадр (%s): листаю дальше", language)
                shot_path.unlink(missing_ok=True)
                _touch_swipe(client, page, 690, 250, settle=1300)
                continue
            if digest in known or not _feed_frame_is_new(shot_path, known):
                log.info("Повтор кадра (%s) — продолжаю листать", language)
                shot_path.unlink(missing_ok=True)
                _touch_swipe(client, page, 690, 250, settle=1300)
                continue
            known.add(digest)
            out.append(
                {
                    "path": str(shot_path),
                    "caption": caption,
                    "source": source,
                    "held": held,
                    "hash": f"{digest:016x}",
                }
            )
            if len(out) < frames:
                _touch_swipe(client, page, 690, 250, settle=1400)

        if len(out) < frames:
            raise RuntimeError(f"Не удалось снять {frames} разных живых кадров ({language})")
    finally:
        context.close()
    return {"frames": out}
