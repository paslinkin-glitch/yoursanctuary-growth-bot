"""Статичные студийные слайды 1080x1350 (4:5) из живых кадров ленты.

Никаких MP4, слайдшоу и нейросетевых «волн»: экран внутри iPhone — это
настоящий Retina-скриншот https://yoursanctuary.ru, снятый Playwright в
мобильном контексте iPhone (390x844, DPR 3) после свайпов и сенсорного
удержания. Фон — одно из шести реальных студийных фото из ``assets/scenes``,
программно тонированное в #070709 / #D6C7B2. Композицию собирает
``studio_compositor`` с двукратным суперсэмплингом и Quality Gate.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from config import BASE_DIR
from db import GrowthDB
from studio_compositor import (
    COMPOSITION_COUNT,
    HEIGHT,
    WIDTH,
    capture_feed_screens,
    compose_studio_slide,
    prepare_scene_library,
    scene_library,
)

log = logging.getLogger(__name__)


@dataclass
class GeneratedMedia:
    reference_id: str
    kind: str
    provider: str
    image_path: str
    width: int
    height: int
    secondary_image_path: str = ""
    prompt: str = ""
    negative_prompt: str = ""
    seed: int = 0
    screen_state: str = "feed"
    screen_description: str = ""
    screen_ru_path: str = ""
    screen_en_path: str = ""
    composition: int = 0
    engine: str = "static:photo"
    scenes: List[str] = field(default_factory=list)
    quality: Dict[str, Any] = field(default_factory=dict)
    feed_ru_paths: List[str] = field(default_factory=list)
    feed_en_paths: List[str] = field(default_factory=list)
    captions: List[Dict[str, Any]] = field(default_factory=list)

    @property
    def bytes(self) -> int:
        path = Path(self.image_path)
        return path.stat().st_size if path.exists() else 0


class MediaGenerator:
    """Живые кадры ленты + студийная фотография + Quality Gate."""

    def __init__(self, base_dir: Path | str = BASE_DIR):
        self.base_dir = Path(base_dir)
        self.media_dir = self.base_dir / "state" / "media"
        self.media_dir.mkdir(parents=True, exist_ok=True)
        self.scenes_dir = self.base_dir / "assets" / "scenes"

    def next_kind(self, db: GrowthDB) -> str:
        # The product standard is strictly static studio photography.
        return "photo"

    def prepare_scenes(self) -> List[str]:
        """Tint every scene photo into the palette (used by the cloud job)."""
        prepare_scene_library()
        return [path.name for path in scene_library()]

    def generate(
        self,
        reference: Dict[str, Any],
        kind: str,
        *,
        db: Optional[GrowthDB] = None,
        composition_override: Optional[int] = None,
        slide_text: Optional[Dict[str, str]] = None,
    ) -> GeneratedMedia:
        if db is None:
            raise RuntimeError("Для Zero Reels нужен state/growth.db")
        kind = "photo"
        ref_id = str(reference.get("id") or "unknown")
        slide_text = slide_text or {}

        if composition_override is not None:
            composition = int(composition_override) % COMPOSITION_COUNT
            db.set_meta("studio_composition", str(composition))
        else:
            composition = db.next_studio_composition(COMPOSITION_COUNT)

        feed = capture_feed_screens(
            reference_id=ref_id,
            media_dir=self.media_dir,
            db=db,
        )
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        ru_path = self.media_dir / f"{stamp}-{ref_id}-zero-reels-ru.jpg"
        en_path = self.media_dir / f"{stamp}-{ref_id}-zero-reels-en.jpg"
        ru_path, ru_report = compose_studio_slide(
            screens=feed["ru"],
            out_path=ru_path,
            composition=composition,
            headline=str(slide_text.get("ru_headline") or ""),
            subhead=str(slide_text.get("ru_subhead") or ""),
            language="ru",
            return_report=True,
        )
        compose_studio_slide(
            screens=feed["en"],
            out_path=en_path,
            composition=composition,
            headline=str(slide_text.get("en_headline") or ""),
            subhead=str(slide_text.get("en_subhead") or ""),
            language="en",
        )
        log.info(
            "Zero Reels готов: composition=%s swipes=%s luma=%s sharpness=%s",
            composition,
            feed["swipes"],
            ru_report.get("luma"),
            ru_report.get("sharpness"),
        )
        return GeneratedMedia(
            reference_id=ref_id,
            kind="photo",
            provider="playwright:live-feed+studio-photo",
            image_path=str(ru_path),
            width=WIDTH,
            height=HEIGHT,
            secondary_image_path=str(en_path),
            screen_state="feed",
            screen_description=feed["description"],
            screen_ru_path=feed["ru"][0]["path"],
            screen_en_path=feed["en"][0]["path"],
            composition=composition,
            engine="static:4:5",
            scenes=[path.name for path in scene_library()],
            quality=ru_report,
            feed_ru_paths=[frame["path"] for frame in feed["ru"]],
            feed_en_paths=[frame["path"] for frame in feed["en"]],
            captions=feed["captions"],
        )
