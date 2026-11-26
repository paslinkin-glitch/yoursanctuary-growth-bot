"""Бесплатная генерация Dark Luxury Quiet Space кадров и видео-петель.

Основной источник — Pollinations.ai (без ключа и карты). Если он временно
недоступен, используется локальная процедурная тёмная композиция. Видео
делается бесплатной плавной анимацией уже сгенерированного кадра через
ffmpeg из пакета imageio-ffmpeg; никакого платного API не требуется.
"""
from __future__ import annotations

import hashlib
import json
import logging
import random
import re
import subprocess
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional, Tuple
from urllib.parse import quote

import requests
from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageOps, ImageStat

from config import BASE_DIR, env, env_bool, env_int
from studio_compositor import capture_site_screens, compose_studio_frame
from db import GrowthDB

log = logging.getLogger(__name__)

POLLINATIONS_BASE = "https://image.pollinations.ai/prompt/"
# Pollinations отдаёт бесплатно один кадр в 45 секунд на IP; 1024x1792
# даёт максимальную детализацию сцены, финальный кадр — 1080x1920.
POLLINATIONS_WIDTH = 1024
POLLINATIONS_HEIGHT = 1792
WIDTH = 1080
HEIGHT = 1920
VIDEO_SECONDS = 6
VIDEO_FPS = 24

NEGATIVE_SUFFIX = (
    "no text, no letters, no numbers, no typography, no UI, no buttons, no phone "
    "mockup, no screens, no logo, no watermark, no people, no product, no crypto, "
    "no finance, no charts, no dashboard, no neon, no cartoon, no 3d character, "
    "no bright white background, no advertisement, no clutter, no corridor, "
    "no hallway, no ceiling light, no fluorescent light, no office, no hotel"
)

STYLE_SUFFIX = (
    "Vertical 9:16 photorealistic architectural interior for a premium dark "
    "wellness brand: matte charcoal slate, smoked frosted glass, brushed "
    "titanium, deep velvet shadows, a soft amber side light and a pale moon "
    "glow, shallow depth of field, fine analog grain, Architectural Digest "
    "and Apple dark product photography, quiet and spacious, sophisticated "
    "editorial composition, no text, no letters, no numbers, no UI, no "
    "buttons, no phone, no screens, no devices, no logo, no watermark, no "
    "people, no hands. " + NEGATIVE_SUFFIX
)


@dataclass
class GeneratedMedia:
    reference_id: str
    kind: str
    provider: str
    prompt: str
    negative_prompt: str
    image_path: str
    video_path: str
    width: int
    height: int
    seed: int
    screen_state: str = ""
    screen_description: str = ""
    screen_ru_path: str = ""
    screen_en_path: str = ""
    admin_image_path: str = ""
    admin_video_path: str = ""
    composition: int = 0

    @property
    def bytes(self) -> int:
        path = Path(self.video_path or self.image_path)
        return path.stat().st_size if path.exists() else 0


class MediaGenerator:
    def __init__(self, base_dir: Path | str = BASE_DIR):
        self.base_dir = Path(base_dir)
        self.media_dir = self.base_dir / "state" / "media"
        self.media_dir.mkdir(parents=True, exist_ok=True)
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": "YoursanctuaryGrowthBot/1.0"})
        self.pollinations_timeout = max(30, env_int("POLLINATIONS_TIMEOUT", 180))
        self.allow_procedural = env_bool("ALLOW_PROCEDURAL_MEDIA", True)

    # ------------------------------------------------------------------
    # Формат и промт
    # ------------------------------------------------------------------
    def next_kind(self, db: GrowthDB) -> str:
        last = db.last_generated_kind()
        return "video" if last == "photo" else "photo"

    @staticmethod
    def build_prompt(reference: Dict[str, Any]) -> str:
        # Only the scene and materials come from the Dribbble reference.
        # The UI itself is a real screenshot of yoursanctuary.ru, never a
        # generated mockup, so no screen or device may appear in the Flux scene.
        palette = str(reference.get("palette") or "").strip()
        seed_prompt = (
            "Extreme close-up still life for a dark luxury sleep brand: a thick "
            "slab of honed charcoal slate on a black plinth, a leaning pane of "
            "smoked frosted glass, a brushed titanium edge, one warm amber light "
            "from the left and a faint pale moon glow. Abstract material study, "
            "shallow depth of field, background dissolved into black velvet, "
            "tactile stone grain, no room, no hallway, no ceiling, no lamp, no "
            "window, no door, no architecture. "
            f"Palette: {palette}."
        ).strip()
        prompt = f"{seed_prompt} {STYLE_SUFFIX}"
        return prompt[:2200].strip()

    @staticmethod
    def negative_prompt(reference: Dict[str, Any]) -> str:
        base = str(reference.get("negative_prompt") or "").strip()
        return (base + ", " + NEGATIVE_SUFFIX).strip(", ")[:1200]

    def _seed_for(self, reference_id: str, kind: str) -> int:
        raw = f"{reference_id}|{kind}|{datetime.now(timezone.utc).date().isoformat()}"
        # Pollinations принимает seed в пределах 32-bit signed int.
        return int(hashlib.sha1(raw.encode("utf-8")).hexdigest()[:8], 16) % 2_147_483_647

    # ------------------------------------------------------------------
    # Pollinations и локальный резерв
    # ------------------------------------------------------------------
    def _fetch_pollinations(self, prompt: str, seed: int) -> Tuple[Image.Image, str]:
        import io

        errors = []
        url = POLLINATIONS_BASE + quote(prompt, safe="")
        for attempt in range(3):
            model = "flux" if attempt < 2 else "turbo"
            params = {
                "width": POLLINATIONS_WIDTH,
                "height": POLLINATIONS_HEIGHT,
                "model": model,
                "nologo": "true",
                "enhance": "true",
                "seed": seed + attempt * 17,
            }
            try:
                response = self.session.get(
                    url,
                    params=params,
                    timeout=(20, self.pollinations_timeout),
                )
                content_type = (response.headers.get("Content-Type") or "").lower()
                if response.status_code == 402:
                    detail = response.text[:220].replace("\n", " ")
                    errors.append(f"pollinations:{model}: FREE_LIMIT {detail}")
                    wait = 50
                    try:
                        payload = response.json()
                        message = str(payload.get("error", {}).get("message", ""))
                        match = re.search(r"Retry after (\d+)s", message)
                        if match:
                            wait = min(65, max(8, int(match.group(1)) + 4))
                    except (ValueError, TypeError):
                        pass
                    log.warning(
                        "Pollinations free limit; жду %s секунд и повторяю", wait
                    )
                    if attempt < 2:
                        time.sleep(wait)
                        continue
                if response.status_code == 400:
                    detail = response.text[:500].replace("\n", " ")
                    errors.append(f"pollinations:{model}: HTTP 400 {detail}")
                    log.warning("Pollinations 400: %s", detail)
                    break
                if response.status_code != 200 or "image" not in content_type:
                    errors.append(
                        f"pollinations:{model}: HTTP {response.status_code} {content_type}"
                    )
                    time.sleep(4 + attempt * 3)
                    continue
                if len(response.content) < 12_000:
                    errors.append(f"pollinations:{model}: слишком маленький файл")
                    continue
                image = Image.open(io.BytesIO(response.content)).convert("RGB")
                log.info(
                    "Pollinations OK: model=%s bytes=%s size=%sx%s",
                    model,
                    len(response.content),
                    image.width,
                    image.height,
                )
                return image, f"pollinations:{model}"
            except Exception as exc:
                errors.append(f"pollinations:{model}: {str(exc)[:160]}")
                time.sleep(2 + attempt * 3)
        raise RuntimeError("; ".join(errors[-4:]) or "Pollinations недоступен")

    def _procedural_dark_image(self, seed: int) -> Tuple[Image.Image, str]:
        rng = random.Random(seed)
        image = Image.new("RGB", (WIDTH, HEIGHT), (10, 10, 13))
        draw = ImageDraw.Draw(image)
        # Глубокий вертикальный градиент.
        for y in range(HEIGHT):
            value = 7 + int(8 * (1 - y / HEIGHT))
            draw.line([(0, y), (WIDTH, y)], fill=(value, value, min(255, value + 2)))
        glow = Image.new("RGB", (WIDTH, HEIGHT), (0, 0, 0))
        gd = ImageDraw.Draw(glow)
        gd.ellipse(
            (
                int(WIDTH * 0.48),
                int(-HEIGHT * 0.05),
                int(WIDTH * 1.25),
                int(HEIGHT * 0.55),
            ),
            fill=(92 + rng.randint(0, 20), 58, 25),
        )
        gd.ellipse(
            (
                int(-WIDTH * 0.45),
                int(HEIGHT * 0.45),
                int(WIDTH * 0.55),
                int(HEIGHT * 1.1),
            ),
            fill=(40, 48, 70),
        )
        glow = glow.filter(ImageFilter.GaussianBlur(180))
        image = Image.blend(image, Image.blend(image, glow, 0.72), 0.68)
        # Матовое стекло и зерно.
        veil = Image.new("RGB", (WIDTH, HEIGHT), (20, 22, 26))
        veil = veil.filter(ImageFilter.GaussianBlur(90))
        image = Image.blend(image, veil, 0.12)
        noise = Image.effect_noise((WIDTH, HEIGHT), 13).convert("RGB")
        image = Image.blend(image, noise, 0.025)
        return image, "procedural:dark-luxury"

    # ------------------------------------------------------------------
    # Постобработка
    # ------------------------------------------------------------------
    def _postprocess(self, image: Image.Image) -> Image.Image:
        # Бесплатный Pollinations иногда оставляет свой маленький watermark
        # в нижней полосе. Срезаем 8% снизу до финального кропа.
        image = image.convert("RGB")
        if image.height > 400:
            keep = int(image.height * 0.92)
            image = image.crop((0, 0, image.width, keep))
        image = ImageOps.fit(
            image,
            (WIDTH, HEIGHT),
            method=Image.Resampling.LANCZOS,
            centering=(0.5, 0.5),
        )
        mean = ImageStat.Stat(image.convert("L")).mean[0]
        if mean > 62:
            image = ImageEnhance.Brightness(image).enhance(max(0.45, 58 / max(mean, 1)))
        # Виньетка: тёмные края, свет в центре.
        radial = Image.radial_gradient("L").resize((WIDTH, HEIGHT))
        black = Image.new("RGB", (WIDTH, HEIGHT), (0, 0, 0))
        image = Image.composite(black, image, radial.point(lambda value: int(value * 0.42)))
        # Мягкое тёплое янтарное свечение в верхней трети.
        glow = Image.new("RGB", (WIDTH, HEIGHT), (0, 0, 0))
        gd = ImageDraw.Draw(glow)
        gd.ellipse(
            (int(WIDTH * 0.52), int(-HEIGHT * 0.05), int(WIDTH * 1.3), int(HEIGHT * 0.55)),
            fill=(118, 68, 24),
        )
        glow = glow.filter(ImageFilter.GaussianBlur(190))
        image = Image.blend(image, ImageChops.screen(image, glow), 0.34)
        grain = Image.effect_noise((WIDTH, HEIGHT), 8).convert("RGB")
        image = Image.blend(image, grain, 0.018)
        return image

    def _save_image(self, image: Image.Image, reference_id: str, kind: str) -> Path:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        path = self.media_dir / f"{stamp}-{reference_id}-{kind}.jpg"
        image.save(path, format="JPEG", quality=92, optimize=True)
        return path

    def _make_video(self, image_path: Path, reference_id: str, suffix: str = "ru") -> Optional[Path]:
        try:
            import imageio_ffmpeg

            ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
        except Exception as exc:
            log.warning("ffmpeg недоступен, оставляю фото: %s", exc)
            return None
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        path = self.media_dir / f"{stamp}-{reference_id}-{suffix}-loop.mp4"
        frames = VIDEO_SECONDS * VIDEO_FPS
        vf = (
            "scale=1350:2400,"
            "zoompan=z='min(zoom+0.00035,1.06)':"
            "x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
            f"d={frames}:s={WIDTH}x{HEIGHT}:fps={VIDEO_FPS},"
            "format=yuv420p"
        )
        cmd = [
            ffmpeg,
            "-y",
            "-loop",
            "1",
            "-i",
            str(image_path),
            "-vf",
            vf,
            "-t",
            str(VIDEO_SECONDS),
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "21",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            "-an",
            str(path),
        ]
        try:
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=240,
            )
        except Exception as exc:
            log.warning("Видео-анимация не удалась: %s", exc)
            return None
        if result.returncode != 0 or not path.exists() or path.stat().st_size < 10_000:
            log.warning("ffmpeg вернул ошибку: %s", (result.stderr or "")[-500:])
            return None
        log.info("Видео-петля готова: %s байт", path.stat().st_size)
        return path

    # ------------------------------------------------------------------
    # Публичный API
    # ------------------------------------------------------------------
    def generate(
        self,
        reference: Dict[str, Any],
        kind: str,
        *,
        db: Optional[GrowthDB] = None,
    ) -> GeneratedMedia:
        kind = "video" if kind == "video" else "photo"
        ref_id = str(reference.get("id") or "unknown")
        composition = db.next_studio_composition(10) if db is not None else 0
        screen_state = env("STUDIO_SCREEN_STATE", "door").strip().lower() or "door"
        prompt = self.build_prompt(reference)
        negative = self.negative_prompt(reference)
        seed = self._seed_for(ref_id, kind)

        provider = "unknown"
        try:
            background, provider = self._fetch_pollinations(prompt, seed)
        except Exception as exc:
            log.warning("Все бесплатные генераторы фона недоступны: %s", exc)
            if not self.allow_procedural:
                raise
            background, provider = self._procedural_dark_image(seed)
        background = self._postprocess(background)

        # The product screen is always the real production site, captured at
        # device_scale_factor=3. If this fails, fail loudly rather than fake UI.
        screens = capture_site_screens(
            state=screen_state,
            reference_id=ref_id,
            media_dir=self.media_dir,
        )
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        ru_path = self.media_dir / f"{stamp}-{ref_id}-studio-ru.jpg"
        en_path = self.media_dir / f"{stamp}-{ref_id}-studio-en.jpg"
        compose_studio_frame(
            background=background,
            screen_path=screens["ru"],
            out_path=ru_path,
            composition=composition,
        )
        compose_studio_frame(
            background=background,
            screen_path=screens["en"],
            out_path=en_path,
            composition=composition,
        )

        video_path = ""
        admin_video_path = ""
        actual_kind = "photo"
        if kind == "video":
            ru_video = self._make_video(ru_path, ref_id, "ru")
            en_video = self._make_video(en_path, ref_id, "en")
            if ru_video:
                video_path = str(ru_video)
                actual_kind = "video"
            if en_video:
                admin_video_path = str(en_video)
            if not ru_video:
                provider += "+photo-fallback"

        provider = provider + "+playwright-studio"
        log.info(
            "Studio frame готов: state=%s provider=%s ru=%s en=%s video=%s",
            screens["state"],
            provider,
            ru_path.name,
            en_path.name,
            bool(video_path),
        )
        return GeneratedMedia(
            reference_id=ref_id,
            kind=actual_kind,
            provider=provider,
            prompt=prompt,
            negative_prompt=negative,
            image_path=str(ru_path),
            video_path=video_path,
            width=WIDTH,
            height=HEIGHT,
            seed=seed,
            screen_state=screens["state"],
            screen_description=screens["description"],
            screen_ru_path=screens["ru"],
            screen_en_path=screens["en"],
            admin_image_path=str(en_path),
            admin_video_path=admin_video_path,
            composition=composition,
        )
