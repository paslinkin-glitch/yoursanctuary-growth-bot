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

from config import BASE_DIR, env_bool, env_int
from db import GrowthDB

log = logging.getLogger(__name__)

POLLINATIONS_BASE = "https://image.pollinations.ai/prompt/"
# Pollinations отдаёт бесплатно один кадр в 45 секунд на IP; 720x1280
# генерируется быстрее, а финальный JPEG всё равно приводится к 1080x1920.
POLLINATIONS_WIDTH = 720
POLLINATIONS_HEIGHT = 1280
WIDTH = 1080
HEIGHT = 1920
VIDEO_SECONDS = 6
VIDEO_FPS = 24

NEGATIVE_SUFFIX = (
    "no text, no letters, no numbers, no typography, no UI, no buttons, no phone "
    "mockup, no screens, no logo, no watermark, no people, no product, no crypto, "
    "no finance, no charts, no dashboard, no neon, no cartoon, no 3d character, "
    "no bright white background, no advertisement, no clutter"
)

STYLE_SUFFIX = (
    "Vertical 9:16 cinematic fine-art still for a premium sleep and calm space. "
    "Matte graphite black background close to #0A0A0C, deep atmospheric shadows, "
    "frosted smoked glass layers, tactile stone and soft grain, restrained dark "
    "luxury, a quiet warm amber or pale moon glow in the darkness, minimal and "
    "meditative, sophisticated editorial composition, high detail, no text, no "
    "letters, no numbers, no UI, no buttons, no phone, no logo, no watermark, "
    "no people. " + NEGATIVE_SUFFIX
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
        seed_prompt = str(reference.get("image_prompt") or "").strip()
        if not seed_prompt:
            seed_prompt = (
                "A deep matte graphite field with a soft amber moon glow, frosted "
                "glass haze, tactile grain and quiet luxurious darkness."
            )
        prompt = (
            f"{seed_prompt} {STYLE_SUFFIX}"
        )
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

    def _make_video(self, image_path: Path, reference_id: str) -> Optional[Path]:
        try:
            import imageio_ffmpeg

            ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
        except Exception as exc:
            log.warning("ffmpeg недоступен, оставляю фото: %s", exc)
            return None
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        path = self.media_dir / f"{stamp}-{reference_id}-loop.mp4"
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
    def generate(self, reference: Dict[str, Any], kind: str) -> GeneratedMedia:
        kind = "video" if kind == "video" else "photo"
        ref_id = str(reference.get("id") or "unknown")
        prompt = self.build_prompt(reference)
        negative = self.negative_prompt(reference)
        seed = self._seed_for(ref_id, kind)
        provider = "unknown"
        try:
            image, provider = self._fetch_pollinations(prompt, seed)
        except Exception as exc:
            log.warning("Все бесплатные генераторы недоступны: %s", exc)
            if not self.allow_procedural:
                raise
            image, provider = self._procedural_dark_image(seed)
        image = self._postprocess(image)
        image_path = self._save_image(image, ref_id, kind)
        video_path = ""
        actual_kind = "photo"
        if kind == "video":
            video = self._make_video(image_path, ref_id)
            if video:
                video_path = str(video)
                actual_kind = "video"
            else:
                provider += "+photo-fallback"
        return GeneratedMedia(
            reference_id=ref_id,
            kind=actual_kind,
            provider=provider,
            prompt=prompt,
            negative_prompt=negative,
            image_path=str(image_path),
            video_path=video_path,
            width=WIDTH,
            height=HEIGHT,
            seed=seed,
        )
