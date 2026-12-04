"""Nature-first editorial slides using real PWA screenshots."""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from config import BASE_DIR, env
from db import GrowthDB
from studio_compositor import (
    COMPOSITION_COUNT,
    DESIGN_SYSTEM,
    HEIGHT,
    QualityGateError,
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
    design: str = ""
    layout: Dict[str, Any] = field(default_factory=dict)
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
        # Spatial Editorial 2026: one universal system for every composition.
        self.design = dict(DESIGN_SYSTEM)

    def design_system(self) -> Dict[str, Any]:
        """The tokens the slide builder hands to the compositor."""
        return dict(self.design)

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
        from brand_overlay import load_approved_logo
        approved_logo = load_approved_logo()
        if reference.get("status") != "approved":
            raise RuntimeError("Для создания слайда нужен согласованный референс")
        kind = "photo"
        ref_id = str(reference.get("id") or "unknown")
        slide_text = slide_text or {}

        if composition_override is not None:
            composition = int(composition_override) % COMPOSITION_COUNT
            db.set_meta("studio_composition", str(composition))
        else:
            composition = db.next_studio_composition(COMPOSITION_COUNT)

        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        product = (slide_text.get("format") or reference.get("format") or "product") == "product"
        if product:
            from creative_studio.live_product_capture import capture
            from creative_studio.studio_mockup import licensed_asset
            manifest = env("YS_STUDIO_DEVICE_MANIFEST")
            if not manifest:
                raise QualityGateError("Product preview: licensed device manifest unavailable; use internal studio_preview test")
            asset = licensed_asset(manifest)
            feed = {language: capture(self.media_dir / f"{stamp}-{ref_id}-{language}-story20", language)
                    for language in ("ru", "en")}
            feed.update({"swipes": 0, "description": "Authentic entry and player from pinned 20-scene TEST route; not production release", "captions": []})
        else:
            feed = capture_feed_screens(reference_id=ref_id, media_dir=self.media_dir, db=db)
        ru_path = self.media_dir / f"{stamp}-{ref_id}-zero-reels-ru.jpg"
        en_path = self.media_dir / f"{stamp}-{ref_id}-zero-reels-en.jpg"
        # This editorial format uses the actual live frame; no AI background.

        def compose_pair(source):
            reports = []
            for language, path in (("ru", ru_path), ("en", en_path)):
                if product:
                    from creative_studio.studio_mockup import render
                    from studio_compositor import quality_gate
                    design_report = render(
                        screens=feed[language], output=path,
                        headline=str(slide_text.get(f"{language}_headline") or ""),
                        language=language, approved_logo=approved_logo, asset=asset,
                    )
                    report = quality_gate(path)
                    report.update(design_report)
                    if not report["ok"]:
                        path.unlink(missing_ok=True)
                        raise QualityGateError("Editorial product: " + ", ".join(report["problems"]))
                    reports.append(report)
                    continue
                _, report = compose_studio_slide(
                    screens=feed[language],
                    out_path=path,
                    composition=composition,
                    headline=str(slide_text.get(f"{language}_headline") or ""),
                    subhead=str(slide_text.get(f"{language}_subhead") or ""),
                    language=language,
                    design=self.design,
                    approved_logo=approved_logo,
                    background_path=source,
                    return_report=True,
                )
                reports.append(report)
            return reports[0]

        ru_report = compose_pair(None)
        ru_report.update({"internal_only": True, "route": "test-20", "artistic_review": "pending"})
        log.info(
            "Zero Reels готов: design=%s composition=%s align=%s swipes=%s luma=%s sharpness=%s",
            ru_report.get("design"),
            composition,
            ru_report.get("layout", {}).get("align"),
            feed["swipes"],
            ru_report.get("luma"),
            ru_report.get("sharpness"),
        )
        return GeneratedMedia(
            reference_id=ref_id,
            kind="photo",
            provider="playwright:story20-test+editorial",
            image_path=str(ru_path),
            width=WIDTH,
            height=HEIGHT,
            secondary_image_path=str(en_path),
            prompt="",
            screen_state="feed",
            screen_description=feed["description"],
            screen_ru_path=feed["ru"][0]["path"],
            screen_en_path=feed["en"][0]["path"],
            composition=composition,
            engine="static:4:5",
            design=str(ru_report.get("design") or self.design["name"]),
            layout=dict(ru_report.get("layout") or {}),
            scenes=[path.name for path in scene_library()],
            quality=ru_report,
            feed_ru_paths=[frame["path"] for frame in feed["ru"]],
            feed_en_paths=[frame["path"] for frame in feed["en"]],
            captions=feed["captions"],
        )
