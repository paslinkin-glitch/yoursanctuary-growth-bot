"""Studio compositor: real Yoursanctuary screen + dark-luxury background.

The screenshot is taken from the live production site with Playwright at
device_scale_factor=3. The phone/card, titanium edge, shadow, glass reflection,
film grain and signature are drawn with Pillow at 1080x1350 (4:5).
"""
from __future__ import annotations

import logging
import math
import textwrap
from pathlib import Path
from typing import Any, Dict, Tuple

from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps, ImageStat

log = logging.getLogger(__name__)

SITE_URL = "https://yoursanctuary.ru"
WIDTH = 1080
HEIGHT = 1350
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


def _serif_font(size: int) -> ImageFont.FreeTypeFont:
    candidates = [
        r"C:\Windows\Fonts\georgia.ttf",
        r"C:\Windows\Fonts	imes.ttf",
        r"C:\Windows\Fonts\constan.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf",
    ]
    for candidate in candidates:
        try:
            if Path(candidate).exists():
                return ImageFont.truetype(candidate, size)
        except Exception:
            continue
    return _font(size)


def _draw_editorial(
    canvas: Image.Image,
    headline: str,
    subhead: str,
    language: str,
) -> Image.Image:
    layer = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    small = _font(14)
    d.text((44, 26), "DIGITAL SANCTUARY", font=small, fill=(214, 199, 178, 150))
    d.text((WIDTH - 44 - int(d.textlength("TELEGRAM", font=small)), 26), "TELEGRAM", font=small, fill=(214, 199, 178, 120))

    headline = (headline or "").strip()
    subhead = (subhead or "").strip()
    if headline:
        font = _serif_font(52 if len(headline) <= 34 else 46)
        lines = textwrap.wrap(headline, width=28)[:2]
        line_h = int(font.size * 1.18)
        total_h = len(lines) * line_h
        y = 68
        for line in lines:
            w = int(d.textlength(line, font=font))
            d.text(((WIDTH - w) // 2, y), line, font=font, fill=(245, 242, 235, 242))
            y += line_h
        sub_y = 68 + total_h + 12
    else:
        sub_y = 78
    if subhead:
        sfont = _font(23)
        slines = textwrap.wrap(subhead, width=54)[:2]
        for line in slines:
            w = int(d.textlength(line, font=sfont))
            d.text(((WIDTH - w) // 2, sub_y), line, font=sfont, fill=(214, 199, 178, 190))
            sub_y += 30
    return Image.alpha_composite(canvas, layer)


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


def _studio_background() -> Image.Image:
    img = Image.new("RGB", (WIDTH, HEIGHT), (5, 5, 7))
    d = ImageDraw.Draw(img)
    d.ellipse((-380, -300, 760, 880), fill=(58, 36, 24))
    d.ellipse((520, -320, 1480, 760), fill=(32, 30, 62))
    d.ellipse((160, 880, 1100, 1760), fill=(22, 20, 28))
    img = img.filter(ImageFilter.GaussianBlur(150))
    img = ImageEnhance.Contrast(img).enhance(1.08)
    return img


def _iphone(
    art: Image.Image,
    screen_path: str,
    width: int,
) -> Image.Image:
    screen_h = int(round(width * 2532 / 1170))
    pad = 17
    radius = 58
    layer = Image.new("RGBA", (width + pad * 2, screen_h + pad * 2), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    d.rounded_rectangle(
        (0, 0, layer.width - 1, layer.height - 1),
        radius=radius + pad,
        fill=(34, 34, 38, 255),
        outline=(128, 114, 94, 250),
        width=3,
    )
    d.rounded_rectangle(
        (2, 2, layer.width - 3, layer.height - 3),
        radius=radius + pad - 2,
        outline=(186, 168, 138, 95),
        width=1,
    )
    d.rounded_rectangle(
        (pad - 3, pad - 3, pad + width + 3, pad + screen_h + 3),
        radius=radius + 3,
        fill=(6, 6, 8, 255),
        outline=(216, 194, 158, 74),
        width=1,
    )

    screen = ImageOps.fit(
        art.convert("RGB"),
        (width, screen_h),
        method=Image.Resampling.LANCZOS,
        centering=(0.5, 0.42),
    )
    screen = ImageEnhance.Color(screen).enhance(1.08)
    screen = ImageEnhance.Contrast(screen).enhance(1.04)

    # Real app UI floats over the dream art in two glass zones.
    gd = ImageDraw.Draw(screen, "RGBA")
    for box in [
        (int(width * 0.045), int(screen_h * 0.08), int(width * 0.955), int(screen_h * 0.60)),
        (int(width * 0.10), int(screen_h * 0.66), int(width * 0.90), int(screen_h * 0.80)),
    ]:
        gd.rounded_rectangle(box, radius=30, fill=(4, 4, 8, 105), outline=(255, 255, 255, 32), width=1)

    site = Image.open(screen_path).convert("RGB").resize(
        (width, screen_h), Image.Resampling.LANCZOS
    )
    screen = Image.blend(screen, ImageChops.screen(screen, site), 0.95)

    # iPhone status bar and Dynamic Island.
    sd = ImageDraw.Draw(screen)
    font = _font(max(16, int(width * 0.030)))
    sd.text((int(width * 0.075), int(width * 0.025)), "9:41", font=font, fill=(245, 242, 235))
    pill_w = int(width * 0.30)
    pill_h = max(18, int(width * 0.055))
    px = (width - pill_w) // 2
    py = int(width * 0.018)
    sd.rounded_rectangle((px, py, px + pill_w, py + pill_h), radius=pill_h // 2, fill=(2, 2, 3))
    sd.ellipse((px + pill_w - pill_h + 6, py + 5, px + pill_w - 7, py + pill_h - 5), fill=(22, 30, 36))
    # Battery / signal marks on the right.
    sd.line([(width - 88, 34), (width - 88, 44)], fill=(240, 238, 232), width=2)
    sd.line([(width - 81, 28), (width - 81, 44)], fill=(240, 238, 232), width=2)
    sd.line([(width - 74, 22), (width - 74, 44)], fill=(240, 238, 232), width=2)
    sd.rounded_rectangle((width - 58, 24, width - 30, 42), radius=4, outline=(240, 238, 232), width=1)
    sd.rectangle((width - 56, 27, width - 34, 39), fill=(240, 238, 232))

    mask = _rounded_mask((width, screen_h), radius)
    layer.paste(screen, (pad, pad), mask)

    # Home indicator.
    hd = ImageDraw.Draw(layer)
    hd.rounded_rectangle(
        (
            pad + int(width * 0.36),
            pad + screen_h - 16,
            pad + int(width * 0.64),
            pad + screen_h - 11,
        ),
        radius=3,
        fill=(238, 234, 226, 130),
    )
    return layer


def _paste_phone(
    canvas: Image.Image,
    phone: Image.Image,
    x: int,
    y: int,
    *,
    shadow: bool = True,
) -> Image.Image:
    if shadow:
        sh = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
        sd = ImageDraw.Draw(sh)
        sd.rounded_rectangle(
            (x - 34, y + 30, x + phone.width + 34, y + phone.height + 58),
            radius=70,
            fill=(0, 0, 0, 195),
        )
        sh = sh.filter(ImageFilter.GaussianBlur(55))
        canvas = Image.alpha_composite(canvas, sh)
    canvas.alpha_composite(phone, (x, y))
    return canvas


def _studio_signature(canvas: Image.Image) -> Image.Image:
    sig = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    d = ImageDraw.Draw(sig)
    font = _font(21)
    text = "yoursanctuary.ru"
    total = sum(int(d.textlength(ch, font=font)) + 2 for ch in text)
    _letter_spaced_text(
        d,
        ((WIDTH - total) // 2, HEIGHT - 58),
        text,
        font,
        (238, 233, 222, 89),
        2,
    )
    return Image.alpha_composite(canvas, sig)


def compose_studio_frame(
    *,
    background: Image.Image,
    screen_path: str,
    out_path: Path,
    composition: int = 0,
    art_engine: str = "",
    headline: str = "",
    subhead: str = "",
    language: str = "ru",
) -> Path:
    """Two 1080x1350 editorial layouts: central iPhone or three-screen cascade."""
    composition = int(composition) % 2
    canvas = _studio_background().convert("RGBA")
    art = background.convert("RGB")
    canvas = _draw_editorial(canvas, headline, subhead, language)

    if composition == 0:
        phone = _iphone(art, screen_path, 430)
        canvas = _paste_phone(canvas, phone, 325, 300)
    else:
        for i, (w, x, y) in enumerate([(300, 100, 540), (300, 390, 500), (300, 680, 540)]):
            phone = _iphone(art, screen_path, w)
            canvas = _paste_phone(canvas, phone, x, y, shadow=True)

    canvas = _studio_signature(canvas)
    grain = Image.effect_noise((WIDTH, HEIGHT), 6).convert("RGB")
    canvas = Image.blend(canvas.convert("RGB"), grain, 0.008).convert("RGBA")
    vignette = Image.radial_gradient("L").resize((WIDTH, HEIGHT))
    black = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 255))
    vignette = vignette.point(lambda v: int(v * 0.26))
    canvas = Image.composite(black, canvas, vignette)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.convert("RGB").save(out_path, format="JPEG", quality=95, optimize=True)
    return out_path
