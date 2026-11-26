"""Студийные слайды Zero Reels 1080x1350 из живых кадров ленты.

Больше никаких нейросетевых «волн» и пустых заглушек: экран внутри iPhone —
это настоящий Retina-скриншот https://yoursanctuary.ru, снятый Playwright в
мобильном контексте iPhone (390x844, DPR 3) после свайпов и сенсорного
удержания. Четыре студийные композиции собирает studio_compositor с
двукратным суперсэмплингом. Только статичные PNG/JPG, никакого MP4.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from config import BASE_DIR
from db import GrowthDB
from studio_compositor import HEIGHT, WIDTH, capture_feed_screens, compose_studio_slide

log = logging.getLogger(__name__)


@dataclass
class GeneratedMedia:
    reference_id: str
    kind: str
    provider: str
    image_path: str
    width: int
    height: int
    video_path: str = ""
    prompt: str = ""
    negative_prompt: str = ""
    seed: int = 0
    screen_state: str = ""
    screen_description: str = ""
    screen_ru_path: str = ""
    screen_en_path: str = ""
    admin_image_path: str = ""
    admin_video_path: str = ""
    composition: int = 0
    engine: str = ""
    feed_ru_paths: List[str] = field(default_factory=list)
    feed_en_paths: List[str] = field(default_factory=list)
    captions: List[Dict[str, Any]] = field(default_factory=list)

    @property
    def bytes(self) -> int:
        path = Path(self.video_path or self.image_path)
        return path.stat().st_size if path.exists() else 0


class MediaGenerator:
    """Живые кадры ленты + студийная композиция 4:5."""

    def __init__(self, base_dir: Path | str = BASE_DIR):
        self.base_dir = Path(base_dir)
        self.media_dir = self.base_dir / "state" / "media"
        self.media_dir.mkdir(parents=True, exist_ok=True)

    def next_kind(self, db: GrowthDB) -> str:
        # The product standard is strictly static studio photography.
        return "photo"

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
            composition = int(composition_override) % 4
            db.set_meta("studio_composition", str(composition))
        else:
            composition = db.next_studio_composition(4)

        feed = capture_feed_screens(
            reference_id=ref_id,
            media_dir=self.media_dir,
            db=db,
        )
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        ru_path = self.media_dir / f"{stamp}-{ref_id}-zero-reels-ru.jpg"
        en_path = self.media_dir / f"{stamp}-{ref_id}-zero-reels-en.jpg"
        compose_studio_slide(
            screens=feed["ru"],
            out_path=ru_path,
            composition=composition,
            headline=str(slide_text.get("ru_headline") or ""),
            subhead=str(slide_text.get("ru_subhead") or ""),
            language="ru",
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
            "Zero Reels готов: composition=%s swipes=%s whispers_ru=%s whispers_en=%s",
            composition,
            feed["swipes"],
            feed.get("whispers_ru"),
            feed.get("whispers_en"),
        )
        return GeneratedMedia(
            reference_id=ref_id,
            kind="photo",
            provider="playwright:live-feed+studio",
            image_path=str(ru_path),
            video_path="",
            width=WIDTH,
            height=HEIGHT,
            screen_state="feed",
            screen_description=feed["description"],
            screen_ru_path=feed["ru"][0]["path"],
            screen_en_path=feed["en"][0]["path"],
            admin_image_path=str(en_path),
            admin_video_path="",
            composition=composition,
            engine="playwright:live-feed",
            feed_ru_paths=[frame["path"] for frame in feed["ru"]],
            feed_en_paths=[frame["path"] for frame in feed["en"]],
            captions=feed["captions"],
        )
