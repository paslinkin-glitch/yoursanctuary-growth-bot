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
            (language) => {
              const entry = document.querySelector('.entry');
              if (entry) entry.style.display = 'none';
              const finale = document.querySelector('.finale');
              if (finale) finale.classList.add('is-visible');
              const art = document.querySelector('.finale-art-block');
              if (art) art.style.display = 'none';
              if (language === 'ru') {
                const reflection = document.querySelector('.finale-reflection');
                if (reflection) {
                  reflection.style.setProperty('display', 'none', 'important');
                  reflection.style.setProperty('visibility', 'hidden', 'important');
                }
              }
              const cd = document.querySelector('#finale-countdown');
              if (cd) {
                cd.textContent = '02:00:00';
                setInterval(() => {
                  if (cd.textContent !== '02:00:00') cd.textContent = '02:00:00';
                }, 80);
              }
            }
            """,
            language,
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
            (language) => {
              const latin = /[A-Za-z]{2,}/;
              const cyrillic = /[А-Яа-яЁё]/;
              document.querySelectorAll('.finale *').forEach((el) => {
                if (el.children.length) return;
                const text = (el.textContent || '').trim();
                if (!text) return;
                if (language === 'ru' && latin.test(text) && !/yoursanctuary/i.test(text)) {
                  el.style.setProperty('display', 'none', 'important');
                }
                if (language === 'en' && cyrillic.test(text)) {
                  el.style.setProperty('display', 'none', 'important');
                }
              });
              const cd = document.querySelector('#finale-countdown');
              if (cd) cd.textContent = '02:00:00';
            }
            """,
            language,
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
                if language == "ru":
                    page.add_style_tag(
                        content=".finale-reflection{display:none !important;visibility:hidden !important;}"
                    )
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


def _make_card(
    screen_path: str,
    width: int,
    *,
    frame: bool = True,
    glass: bool = False,
) -> Image.Image:
    screen_h = int(round(width * 2532 / 1170))
    pad = 18 if frame else 0
    layer = Image.new("RGBA", (width + pad * 2, screen_h + pad * 2), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    radius = 48
    if frame:
        draw.rounded_rectangle(
            (0, 0, layer.width - 1, layer.height - 1),
            radius=radius + pad,
            fill=(35, 35, 39, 255),
            outline=(132, 119, 99, 250),
            width=3,
        )
        draw.rounded_rectangle(
            (2, 2, layer.width - 3, layer.height - 3),
            radius=radius + pad - 2,
            outline=(188, 172, 144, 120),
            width=1,
        )
        draw.rounded_rectangle(
            (pad - 3, pad - 3, pad + width + 3, pad + screen_h + 3),
            radius=radius + 3,
            fill=(8, 8, 10, 255),
            outline=(216, 195, 160, 80),
            width=1,
        )
    elif glass:
        draw.rounded_rectangle(
            (0, 0, layer.width - 1, layer.height - 1),
            radius=radius,
            fill=(235, 230, 220, 9),
            outline=(255, 250, 240, 40),
            width=2,
        )

    screen = Image.open(screen_path).convert("RGB")
    screen = screen.resize((width, screen_h), Image.Resampling.LANCZOS)
    screen = ImageEnhance.Contrast(screen).enhance(1.03)
    mask = _rounded_mask((width, screen_h), radius)
    x = pad
    y = pad
    layer.paste(screen, (x, y), mask)

    gloss = Image.new("RGBA", (width, screen_h), (0, 0, 0, 0))
    gd = ImageDraw.Draw(gloss)
    gd.polygon(
        [(0, 0), (width * 0.72, 0), (0, screen_h * 0.52)],
        fill=(255, 255, 255, 12),
    )
    gd.polygon(
        [(0, 0), (width, 0), (width, screen_h * 0.10)],
        fill=(255, 255, 255, 9),
    )
    gloss = gloss.filter(ImageFilter.GaussianBlur(14))
    screen_layer = Image.new("RGBA", (width, screen_h), (0, 0, 0, 255))
    screen_layer.paste(screen, (0, 0))
    screen_layer = Image.alpha_composite(screen_layer, gloss)
    layer.paste(screen_layer, (x, y), mask)
    return layer


def _paste_card(
    canvas: Image.Image,
    card: Image.Image,
    x: int,
    y: int,
    *,
    angle: float = 0,
    opacity: float = 1.0,
    shadow: bool = True,
) -> Image.Image:
    if angle:
        card = card.rotate(angle, expand=True, resample=Image.Resampling.BICUBIC)
    if opacity < 1.0:
        alpha = card.getchannel("A").point(lambda v: int(v * opacity))
        card.putalpha(alpha)
    if shadow:
        shadow_layer = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
        sd = ImageDraw.Draw(shadow_layer)
        sd.rounded_rectangle(
            (x - 34, y + 18, x + card.width + 34, y + card.height + 46),
            radius=56,
            fill=(0, 0, 0, 180),
        )
        shadow_layer = shadow_layer.filter(ImageFilter.GaussianBlur(46))
        canvas = Image.alpha_composite(canvas, shadow_layer)
    canvas.alpha_composite(card, (x, y))
    return canvas


def _draw_cup(canvas: Image.Image) -> Image.Image:
    cup = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    cd = ImageDraw.Draw(cup)
    cd.ellipse((80, 1060, 300, 1260), fill=(32, 30, 28, 245))
    cd.rounded_rectangle((100, 1120, 280, 1300), radius=54, fill=(38, 35, 32, 245))
    cd.ellipse((100, 1080, 280, 1160), fill=(65, 58, 49, 255))
    cd.ellipse((120, 1090, 260, 1140), fill=(12, 11, 10, 255))
    cd.arc((80, 1080, 300, 1260), 200, 340, fill=(194, 160, 112, 80), width=2)
    cup = cup.filter(ImageFilter.GaussianBlur(5))
    return Image.alpha_composite(canvas, cup)


def _draw_hand(canvas: Image.Image) -> Image.Image:
    hand = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    hd = ImageDraw.Draw(hand)
    hd.polygon(
        [(640, 1220), (940, 1140), (1080, 1370), (1080, 1920), (420, 1920), (470, 1540)],
        fill=(13, 11, 10, 245),
    )
    for i, (x, y, r) in enumerate([(690, 1180, 54), (825, 1130, 58), (950, 1120, 58), (1050, 1150, 52)]):
        hd.ellipse((x - r, y - r, x + r, y + r), fill=(13, 11, 10, 245))
    hand = hand.filter(ImageFilter.GaussianBlur(8))
    return Image.alpha_composite(canvas, hand)


def _draw_laptop(canvas: Image.Image) -> Image.Image:
    laptop = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    ld = ImageDraw.Draw(laptop)
    ld.rounded_rectangle((120, 340, 960, 820), radius=20, fill=(17, 17, 19, 235))
    ld.rounded_rectangle((145, 365, 935, 770), radius=10, fill=(7, 7, 9, 255))
    ld.rectangle((120, 810, 960, 830), fill=(22, 21, 20, 255))
    laptop = laptop.filter(ImageFilter.GaussianBlur(6))
    return Image.alpha_composite(canvas, laptop)


def _draw_water(canvas: Image.Image) -> Image.Image:
    water = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    wd = ImageDraw.Draw(water)
    for i in range(18):
        yy = 1330 + i * 28
        wd.line([(0, yy), (WIDTH, yy - 8)], fill=(190, 165, 128, max(4, 16 - i)), width=2)
    water = water.filter(ImageFilter.GaussianBlur(8))
    return Image.alpha_composite(canvas, water)


def _signature(canvas: Image.Image) -> Image.Image:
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
        (238, 233, 222, 89),
        spacing,
    )
    return Image.alpha_composite(canvas, signature)


def compose_studio_frame(
    *,
    background: Image.Image,
    screen_path: str,
    out_path: Path,
    composition: int = 0,
) -> Path:
    """Ten different studio layouts, all built from the live screen."""
    composition = int(composition) % 4
    bg = background.convert("RGB").resize((WIDTH, HEIGHT), Image.Resampling.LANCZOS)
    bg = ImageEnhance.Brightness(bg).enhance(0.87)
    bg = ImageEnhance.Contrast(bg).enhance(1.06)
    canvas = bg.convert("RGBA")

    # A small amber/smoke wash differentiates the layouts.
    wash = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    wd = ImageDraw.Draw(wash)
    wd.ellipse((350, -200, 1250, 1050), fill=(172, 112, 48, 18 if composition in (1, 3) else 8))
    wash = wash.filter(ImageFilter.GaussianBlur(130))
    canvas = Image.alpha_composite(canvas, wash)

    if composition == 0:
        # 1. Macro: one straight phone, 80% of the frame, thin titanium.
        card = _make_card(screen_path, 800)
        canvas = _paste_card(canvas, card, 140, 110)
    elif composition == 1:
        # 2. One phone on slate/leather, warm amber side light.
        card = _make_card(screen_path, 560)
        canvas = _paste_card(canvas, card, 260, 360)
        light = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
        ld = ImageDraw.Draw(light)
        ld.ellipse((-180, 500, 460, 1500), fill=(208, 142, 64, 30))
        light = light.filter(ImageFilter.GaussianBlur(120))
        canvas = Image.alpha_composite(canvas, light)
    elif composition == 2:
        # 3. Glass monolith, no phone frame, floating over velvet.
        card = _make_card(screen_path, 620, frame=False, glass=True)
        canvas = _paste_card(canvas, card, 230, 340)
        glow = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
        gd = ImageDraw.Draw(glow)
        gd.ellipse((250, 1380, 830, 1780), fill=(188, 132, 68, 24))
        glow = glow.filter(ImageFilter.GaussianBlur(90))
        canvas = Image.alpha_composite(canvas, glow)
    else:
        # 4. Close-up aura in a dark frame.
        card = _make_card(screen_path, 780)
        canvas = _paste_card(canvas, card, 150, 140)
        aura = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
        ad = ImageDraw.Draw(aura)
        ad.ellipse((0, 900, 1080, 1920), fill=(196, 132, 60, 26))
        aura = aura.filter(ImageFilter.GaussianBlur(150))
        canvas = Image.alpha_composite(canvas, aura)

    canvas = _signature(canvas)
    grain = Image.effect_noise((WIDTH, HEIGHT), 7).convert("RGB")
    canvas = Image.blend(canvas.convert("RGB"), grain, 0.010).convert("RGBA")
    vignette = Image.radial_gradient("L").resize((WIDTH, HEIGHT))
    black = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 255))
    vignette = vignette.point(lambda v: int(v * 0.28))
    canvas = Image.composite(black, canvas, vignette)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.convert("RGB").save(out_path, format="JPEG", quality=94, optimize=True)
    return out_path
