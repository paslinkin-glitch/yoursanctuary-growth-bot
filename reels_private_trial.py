"""Standalone, read-only manual calibration. No queue, delivery or publication."""
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from ai_client import ModelRouter
from config import db_path
from db import GrowthDB
from licensed_media import acquire_verified, SourceExhausted
from manual_media_preview import _review_cut
from media_pipeline import build_video_reel, ReelSourceCache, file_sha256, REEL_MAX_BYTES
from media_production import validate_video_source, SourceQualityRejected
from qa_gate import audit_video, OWNER_REJECTED_SHA256
from reel_scenario import plan_reel, scene_search
from stock_media import StockAggregator


def run(work, out, report):
    if not os.getenv("OPENROUTER_API_KEY"):
        raise RuntimeError("Missing judge credentials")
    router = ModelRouter()
    db = GrowthDB(db_path())
    db.init()
    router.tracker.daily_used_start = db.get_daily_tokens(datetime.now(timezone.utc).date().isoformat())
    stock, cache = StockAggregator(), ReelSourceCache()
    prompt = os.environ["REELS_BRIEF"].strip()
    if not 1 <= len(prompt) <= 500:
        raise ValueError("Brief outside bounds")
    report["stage"] = "scenario"
    route = plan_reel(prompt, router, {})
    shots = route["scenes"]
    if len(shots) != 3:
        raise ValueError("Expected three scenes")
    report["stage"] = "stock"
    report["search"] = []
    chosen, reserve, used = [], None, set(OWNER_REJECTED_SHA256)
    for i, scene in enumerate(shots):
        found, searched = [], set()
        for attempt in range(3):
            queries, mapping = scene_search([scene], attempt, [], searched)
            searched.update(queries)
            report["search"].append(queries)
            try:
                fresh, _ = acquire_verified(
                    stock, queries, "video", work / f"{i}-{attempt}",
                    lambda: router.tracker.ensure_available(600), used,
                    search_round=attempt, video_limit=2, scenes=mapping, compare=reserve is None)
            except SourceExhausted as exc:
                fresh = exc.candidates
            for c in fresh:
                if (not c.license_url or not c.author or c.ai_generated or not c.origin_verified
                        or c.sha256 in used or file_sha256(Path(c.local_path)) != c.sha256):
                    continue
                try:
                    validate_video_source(c, cache.probe(Path(c.local_path)))
                except SourceQualityRejected:
                    continue
                used.add(c.sha256)
                found.append(c)
            if found:
                scene["query"] = queries[0]
                break
        if not found:
            raise RuntimeError(f"No verified source for scene {i+1}")
        chosen.append(found[0])
        if len(found) > 1 and reserve is None:
            reserve = found[1]
    report["stage"] = "judge"
    cut = _review_cut(router, prompt, shots, 12, chosen, reserve, cache, [])
    report["review"] = cut.review
    if not cut.review or cut.review["rejected"]:
        raise RuntimeError("No passing verdict")
    report["sources"] = [dict(url=c.page_url, author=c.author, license=c.license_url) for c in cut.clips]
    report["stage"] = "render"
    title = route["visual_title"]
    path = work / "preview.mp4"
    meta = build_video_reel([c.local_path for c in cut.clips], path, work / "edit",
                            title=title, subtitle=route["visual_subtitle"], brand_line="",
                            title_profile="literary" if len(title) <= 20 else "diary",
                            total_seconds=12, locked_timeline=cut.timeline, source_cache=cache)
    report["stage"] = "audit"
    qa = audit_video(path, prompt, "", None, workdir=work / "edit")
    if (not qa.passed or qa.artifact_sha256 != file_sha256(path)
            or path.stat().st_size > REEL_MAX_BYTES or meta["continuity"]["black_intervals"]):
        raise RuntimeError("Technical review failed")
    report.update(stage="complete", artifact_sha256=qa.artifact_sha256)
    path.replace(out / "preview.mp4")


if __name__ == "__main__":
    output = Path("private-trial")
    output.mkdir()
    status = {"publication_authorized": False, "stage": "init"}
    try:
        with TemporaryDirectory(dir=".") as tmp:
            run(Path(tmp), output, status)
    except Exception as exc:
        status["failure"] = type(exc).__name__
        raise SystemExit(f"Failed at {status['stage']}: {type(exc).__name__}") from None
    finally:
        (output / "report.json").write_text(json.dumps(status, ensure_ascii=False, indent=2))
