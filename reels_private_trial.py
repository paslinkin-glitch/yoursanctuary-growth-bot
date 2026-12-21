"""Standalone, read-only manual calibration. No queue, delivery or publication."""
import json
import os
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from ai_client import ModelRouter
from reel_control import shot_count
from reel_review import review_rank
from config import db_path
from db import GrowthDB
from licensed_media import acquire_verified, SourceExhausted
from manual_media_preview import _review_cut
from media_pipeline import build_video_reel, ReelSourceCache, file_sha256, REEL_MAX_BYTES
from media_production import validate_video_source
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
    duration = re.search(r"\b(\d+)\s*(?:секунд[ауы]?|сек|с)\b", prompt, re.I)
    seconds = int(duration[1]) if duration else 12
    if not 8 <= seconds <= 18:
        raise ValueError("Expected 8–18 seconds")
    no_titles = bool(re.search(r"\bбез\s+(?:титров|текста|надписей)\b", prompt, re.I))
    report.update(seconds=seconds, no_titles=no_titles)
    report["stage"] = "scenario"
    route = plan_reel(prompt, router, {})
    shots = route["scenes"]
    if len(shots) != 3:
        raise ValueError("Expected three scenes")
    report["stage"] = "stock"
    report["search"] = []
    chosen, reserve, used = [], None, set(OWNER_REJECTED_SHA256)

    def find(i, scene, retry=False):
        found, searched = [], set()
        for attempt in ([1] if retry else range(3)):
            queries, mapping = scene_search([scene], attempt, [], searched)
            if retry and queries == [scene["query"]]:
                return [], scene
            searched.update(queries)
            report["search"].append(queries)
            try:
                fresh, _ = acquire_verified(
                    stock, queries, "video", work / f"{i}-{attempt}-{retry}",
                    lambda: router.tracker.ensure_available(600), used,
                    search_round=attempt, video_limit=2, scenes=mapping, compare=not retry and reserve is None)
            except SourceExhausted as exc:
                fresh = exc.candidates
            for c in fresh:
                if (not c.license_url or not c.author or c.ai_generated or not c.origin_verified
                        or c.sha256 in used or file_sha256(Path(c.local_path)) != c.sha256):
                    continue
                try:
                    validate_video_source(c, cache.probe(Path(c.local_path)))
                except (RuntimeError, subprocess.SubprocessError, OSError):
                    continue
                used.add(c.sha256)
                found.append(c)
            if found:
                return found, dict(scene, query=queries[0])
        return [], scene

    selected = []
    for i, scene in enumerate(shots):
        found, matched = find(i, scene)
        if not found:
            if scene["role"] == "bridging" and shot_count(prompt) is None:
                report["omitted"] = scene["role"]
                continue
            raise RuntimeError(f"No verified source for scene {i+1}")
        selected.append(matched)
        chosen.append(found[0])
        if len(found) > 1 and reserve is None:
            reserve = found[1]

    report["stage"] = "judge"
    reviews = report["reviews"] = []
    cut = _review_cut(router, prompt, selected, seconds, chosen, reserve, cache, reviews)
    # Keep the first timeline intact until the replacement wins the existing ranking.
    if cut.review and len(cut.review["rejected"]) == 1:
        idx = cut.review["rejected"][0] - 1
        try:
            fresh, matched = find(idx, selected[idx], retry=True)
            if fresh:
                revised, clips = selected.copy(), list(cut.clips)
                revised[idx], clips[idx] = matched, fresh[0]
                other = _review_cut(router, prompt, revised, seconds, clips, None, cache, reviews)
                if other.review and review_rank(other.review) > review_rank(cut.review):
                    cut = other
        except (RuntimeError, subprocess.SubprocessError, OSError) as exc:
            report["replacement_error"] = type(exc).__name__
    report["review"] = cut.review
    brief = cut.review["brief"] if cut.review else None
    if brief == "conflict" or (report.get("omitted") and brief != "match"):
        raise RuntimeError("Brief conflict or unconfirmed shortened sequence")
    manual = bool(not cut.review or cut.review["rejected"] or report.get("omitted"))
    report["manual_fallback"] = manual
    report["judge_unavailable"] = cut.review is None
    report["sources"] = [dict(url=c.page_url, author=c.author, license=c.license_url) for c in cut.clips]
    report["stage"] = "render"
    title = "" if no_titles else route["visual_title"]
    path = work / "preview.mp4"
    meta = build_video_reel([c.local_path for c in cut.clips], path, work / "edit",
                            title=title, subtitle="" if no_titles else route["visual_subtitle"], brand_line="",
                            title_profile="literary" if len(title) <= 20 else "diary",
                            total_seconds=seconds, locked_timeline=cut.timeline, source_cache=cache)
    if abs(meta["duration"] - seconds) > 0.04 or (no_titles and meta.get("title_bbox_pct")):
        raise RuntimeError("Preview does not match requested timing or title policy")
    report["stage"] = "audit"
    qa = audit_video(path, prompt, "", None, workdir=work / "edit")
    if (not qa.passed or qa.artifact_sha256 != file_sha256(path)
            or path.stat().st_size > REEL_MAX_BYTES or meta["continuity"]["black_intervals"]):
        raise RuntimeError("Technical review failed")
    report.update(stage="complete", artifact_sha256=qa.artifact_sha256)
    path.replace(out / ("manual-review.mp4" if manual else "preview.mp4"))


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
