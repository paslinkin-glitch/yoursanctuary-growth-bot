"""Studio compositor: real Yoursanctuary screen + dark-luxury background.

The screenshot is taken from the live production site with Playwright at
device_scale_factor=3. The phone/card, titanium edge, shadow, glass reflection,
film grain and signature are drawn with Pillow at 1080x1920.
"""
from __future__ import annotations

import logging
import math
from pathlib import Path
from typing import Any, Dict, Tuple

from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageStat

log = logging.getLogger(__name__)

SITE_URL = "https://yoursanctuary.ru"
WIDTH = 1080
HEIGHT = 1920
SCREEN_STATES = ("door", "stages")

SCREEN_DESCRIPTIONS = {
    "door": (
        "The real app screen is the closed door: the line "
        "\"The door closes for two hours so the silence can settle\", "
        "a 02:00:00 countdown and the action \"Notify me in 2 hours\". "
        "The screen is about a deliberate two-hour pause, not a feed."
    ),
    "stages": (
        "The real app screen shows the quiet descent through the stages "
        "01 / BEGINNING, 02 / DEPTH, 03 / SILENCE and 04 / EXIT, "
        "with no feed, no likes and no counters."
    ),
}


def _font(size: int) -> ImageFont.FreeTypeFont:
    candidates = [
        r"C:\Windows\Fonts\segoeuil.ttf",
        r"C:\Windows\Fonts\segoeuisl.ttf",
        r"C:\Windows\Fonts\arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-ExtraLight.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ]
    for candidate in candidates:
        try:
            if Path(candidate).exists():
                return ImageFont.truetype(candidate, size)
        except Exception:
            continue
    return ImageFont.load_default()


def _letter_spaced_text(
    draw: ImageDraw.ImageDraw,
    xy: Tuple[int, int],
    text: str,
    font: ImageFont.FreeTypeFont,
    fill: Tuple[int, int, int, int],
    spacing: int = 2,
) -> None:
    x, y = xy
    for char in text:
        draw.text((x, y), char, font=font, fill=fill)
        x += int(draw.textlength(char, font=font)) + spacing


def _capture_page(page, language: str, state: str, out_path: Path) -> None:
    page.wait_for_timeout(1200)
    # The app's own state: the locked door / finale, or a stage slide.
    if state == "door":
        page.evaluate(
            """
            () => {
              const entry = document.querySelector('.entry');
              if (entry) entry.style.display = 'none';
              const finale = document.querySelector('.finale');
              if (finale) finale.classList.add('is-visible');
              const art = document.querySelector('.finale-art-block');
              if (art) art.style.display = 'none';
              const cd = document.querySelector('#finale-countdown');
              if (cd) {
                cd.textContent = '02:00:00';
                setInterval(() => {
                  if (cd.textContent !== '02:00:00') cd.textContent = '02:00:00';
                }, 80);
              }
            }
            """
        )
        page.wait_for_timeout(1500)
    else:
        page.evaluate(
            """
            () => {
              const entry = document.querySelector('.entry');
              if (entry) entry.style.display = 'none';
              const slides = document.querySelectorAll('section.slide');
              slides.forEach((s) => s.classList.remove('is-active'));
              if (slides[0]) slides[0].classList.add('is-active');
            }
            """
        )
        page.wait_for_timeout(1800)

    if state == "door":
        page.evaluate(
            """
            () => {
              const cd = document.querySelector('#finale-countdown');
              if (cd) cd.textContent = '02:00:00';
            }
            """
        )
        page.wait_for_timeout(120)
    page.screenshot(path=str(out_path), full_page=False)
    image = Image.open(out_path)
    stat = ImageStat.Stat(image.convert("L"))
    if image.width < 300 or image.height < 600 or stat.stddev[0] < 1.0:
        raise RuntimeError("скриншот сайта получился пустым")


def capture_site_screens(
    *,
    state: str,
    reference_id: str,
    media_dir: Path,
) -> Dict[str, Any]:
    """Capture RU and EN real screens from the live site."""
    if state not in SCREEN_STATES:
        state = "door"
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise RuntimeError("Playwright не установлен для студийного скриншота") from exc

    media_dir.mkdir(parents=True, exist_ok=True)
    paths: Dict[str, str] = {}
    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,
            args=["--no-sandbox", "--disable-dev-shm-usage"],
        )
        try:
            for language, locale in (("ru", "ru-RU"), ("en", "en-US")):
                context = browser.new_context(
                    viewport={"width": 390, "height": 844},
                    device_scale_factor=3,
                    is_mobile=True,
                    has_touch=True,
                    locale=locale,
                )
                page = context.new_page()
                page.goto(SITE_URL, wait_until="domcontentloaded", timeout=90000)
                page.wait_for_timeout(2600)
                try:
                    page.wait_for_function("document.fonts.status === 'loaded'", timeout=8000)
                except Exception:
                    pass
                # If the site is in maintenance, do not fake a product screen.
                body_text = page.locator("body").inner_text(timeout=5000).lower()
                if "технические работы" in body_text or "maintenance" in body_text:
                    raise RuntimeError("сайт сейчас в режиме технических работ")
                try:
                    page.locator(f"button[data-lang='{language}']").first.click(timeout=4000)
                    page.wait_for_timeout(500)
                except Exception:
                    log.warning("Не переключился язык %s на сайте", language)
                out_path = media_dir / f"screen-{state}-{language}-{reference_id}.png"
                _capture_page(page, language, state, out_path)
                paths[language] = str(out_path)
                context.close()
        finally:
            browser.close()

    return {
        "state": state,
        "ru": paths["ru"],
        "en": paths["en"],
        "description": SCREEN_DESCRIPTIONS[state],
    }


def _rounded_mask(size: Tuple[int, int], radius: int) -> Image.Image:
    mask = Image.new("L", size, 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        (0, 0, size[0] - 1, size[1] - 1),
        radius=radius,
        fill=255,
    )
    return mask


def compose_studio_frame(
    *,
    background: Image.Image,
    screen_path: str,
    out_path: Path,
) -> Path:
    """Place the real screen into a titanium/glass phone on a Flux scene."""
    bg = background.convert("RGB").resize((WIDTH, HEIGHT), Image.Resampling.LANCZOS)
    # Keep the scene tactile and dark; the screen is the only bright object.
    bg = ImageEnhance.Brightness(bg).enhance(0.88)
    bg = ImageEnhance.Contrast(bg).enhance(1.06)

    screen_w = 560
    screen_h = int(round(screen_w * 2532 / 1170))
    x = (WIDTH - screen_w) // 2
    y = 360
    radius = 48
    frame_pad = 18

    canvas = bg.convert("RGBA")

    # Wide, soft studio shadow.
    shadow = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    sd = ImageDraw.Draw(shadow)
    sd.rounded_rectangle(
        (x - 46, y - 28, x + screen_w + 46, y + screen_h + 62),
        radius=radius + 46,
        fill=(0, 0, 0, 185),
    )
    shadow = shadow.filter(ImageFilter.GaussianBlur(54))
    canvas = Image.alpha_composite(canvas, shadow)

    # Amber ambient bounce behind the glass.
    glow = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse(
        (x - 150, y - 120, x + screen_w + 150, y + screen_h + 180),
        fill=(188, 126, 54, 28),
    )
    glow = glow.filter(ImageFilter.GaussianBlur(110))
    canvas = Image.alpha_composite(canvas, glow)

    # A barely visible glass backplate gives the object physical depth.
    plate = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    pd = ImageDraw.Draw(plate)
    pd.rounded_rectangle(
        (x - 30, y - 30, x + screen_w + 30, y + screen_h + 30),
        radius=radius + 30,
        fill=(238, 232, 220, 7),
        outline=(255, 250, 240, 18),
        width=1,
    )
    canvas = Image.alpha_composite(canvas, plate)

    # Titanium frame: several thin layers, never a plastic slab.
    frame = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    fd = ImageDraw.Draw(frame)
    fd.rounded_rectangle(
        (x - frame_pad, y - frame_pad, x + screen_w + frame_pad, y + screen_h + frame_pad),
        radius=radius + frame_pad,
        fill=(35, 35, 39, 255),
        outline=(132, 119, 99, 250),
        width=3,
    )
    fd.rounded_rectangle(
        (x - frame_pad + 2, y - frame_pad + 2, x + screen_w + frame_pad - 2, y + screen_h + frame_pad - 2),
        radius=radius + frame_pad - 2,
        outline=(188, 172, 144, 120),
        width=1,
    )
    fd.rounded_rectangle(
        (x - 3, y - 3, x + screen_w + 3, y + screen_h + 3),
        radius=radius + 3,
        fill=(8, 8, 10, 255),
        outline=(216, 195, 160, 80),
        width=1,
    )
    canvas = Image.alpha_composite(canvas, frame)

    # Real site screen, scaled with Lanczos and never blurred.
    screen = Image.open(screen_path).convert("RGB")
    screen = screen.resize((screen_w, screen_h), Image.Resampling.LANCZOS)
    screen = ImageEnhance.Contrast(screen).enhance(1.03)
    mask = _rounded_mask((screen_w, screen_h), radius)
    canvas.paste(screen, (x, y), mask)

    # Glass reflection across the top-left of the screen.
    gloss = Image.new("RGBA", (screen_w, screen_h), (0, 0, 0, 0))
    gd = ImageDraw.Draw(gloss)
    gd.polygon(
        [(0, 0), (screen_w * 0.72, 0), (0, screen_h * 0.52)],
        fill=(255, 255, 255, 14),
    )
    gd.polygon(
        [(0, 0), (screen_w, 0), (screen_w, screen_h * 0.12)],
        fill=(255, 255, 255, 10),
    )
    gloss = gloss.filter(ImageFilter.GaussianBlur(16))
    screen_layer = Image.new("RGBA", (screen_w, screen_h), (0, 0, 0, 255))
    screen_layer.paste(screen, (0, 0))
    screen_layer = Image.alpha_composite(screen_layer, gloss)
    canvas.paste(screen_layer, (x, y), mask)

    # Thin inner light along the titanium edge.
    edge = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    ed = ImageDraw.Draw(edge)
    ed.line(
        [(x + 26, y - frame_pad + 1), (x + screen_w - 26, y - frame_pad + 1)],
        fill=(232, 211, 174, 125),
        width=1,
    )
    ed.line(
        [(x + 34, y + screen_h + frame_pad - 1), (x + screen_w - 34, y + screen_h + frame_pad - 1)],
        fill=(0, 0, 0, 150),
        width=2,
    )
    ed.line(
        [(x - frame_pad + 1, y + 76), (x - frame_pad + 1, y + screen_h - 76)],
        fill=(198, 148, 87, 95),
        width=2,
    )
    ed.line(
        [(x + screen_w + frame_pad - 1, y + 94), (x + screen_w + frame_pad - 1, y + screen_h - 94)],
        fill=(174, 127, 72, 55),
        width=1,
    )
    canvas = Image.alpha_composite(canvas, edge)

    # Delicate studio signature at 40% opacity.
    signature = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    sig_draw = ImageDraw.Draw(signature)
    font = _font(22)
    text = "yoursanctuary.ru"
    spacing = 2
    total = sum(int(sig_draw.textlength(ch, font=font)) + spacing for ch in text)
    _letter_spaced_text(
        sig_draw,
        ((WIDTH - total) // 2, HEIGHT - 72),
        text,
        font,
        (238, 233, 222, 102),
        spacing,
    )
    canvas = Image.alpha_composite(canvas, signature)

    # Subtle film grain and a restrained vignette.
    grain = Image.effect_noise((WIDTH, HEIGHT), 7).convert("RGB")
    canvas = Image.blend(canvas.convert("RGB"), grain, 0.010).convert("RGBA")
    vignette = Image.radial_gradient("L").resize((WIDTH, HEIGHT))
    black = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 255))
    vignette = vignette.point(lambda v: int(v * 0.30))
    canvas = Image.composite(black, canvas, vignette)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.convert("RGB").save(out_path, format="JPEG", quality=94, optimize=True)
    return out_path
