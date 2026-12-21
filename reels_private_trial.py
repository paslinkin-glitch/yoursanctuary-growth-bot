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
from reel_reference_gate import review_export
from reel_review import continuity_rank
from config import db_path
from db import GrowthDB
from licensed_media import acquire_verified, normalize_source, SourceExhausted
from manual_media_preview import ReelCut, _review_cut
from reel_direction import build_video_reel
from media_pipeline import ReelSourceCache, file_sha256, REEL_MAX_BYTES
from media_production import validate_video_source
from qa_gate import audit_video, OWNER_REJECTED_SHA256
from reel_scenario import plan_reel, scene_search
from stock_media import StockAggregator


def related_plans(shots):
    """Prioritize a repeated concrete item over background, style or location."""
    groups = ("cup mug teacup tumbler", "car automobile taxi", "train locomotive",
              "phone smartphone", "bag suitcase backpack", "glass goblet",
              "bottle", "book", "umbrella", "shoe sneaker", "bicycle bike", "boat ship")
    def items(scene):
        terms = set(re.findall(r"[a-z]+", " ".join([scene["query"], scene["fallback_query"],
                                                  *scene["subjects"], *scene["context"]]).lower()))
        return {g for g in groups if any(w in terms or w+"s" in terms for w in g.split())}
    visible = [items(scene) for scene in shots]
    return {i for i in range(1, len(shots)) if visible[i] & visible[i-1]}


def preserve_action(original, query):
    """Fallback keywords may simplify framing, never drop the visible event."""
    action = re.compile(r"^(?:pour|steam|flow|drip|open|clos|close|walk|run|runn|fall|break|cut|cutt|fill|pick|turn|driv|drive|stir|stirr|mix|melt|roll|fly|jump|wash|write|writ|rain|snow)(?:s|ed|ing)?$")
    verbs = [w for w in original.split() if action.fullmatch(w)]
    stem = lambda word: re.sub(r"(?:ing|ed|s)$", "", word)
    present = {stem(w) for w in query.split()}
    missing = [w for w in verbs if stem(w) not in present]
    return " ".join((missing + query.split())[:8])


def run(work, out, report, *, reference_gate=False):
    if not os.getenv("OPENROUTER_API_KEY"):
        raise RuntimeError("Missing judge credentials")
    router = ModelRouter()
    router.check_object_continuity = True
    db = GrowthDB(db_path())
    db.init()
    router.tracker.daily_used_start = db.get_daily_tokens(datetime.now(timezone.utc).date().isoformat())
    stock, cache = StockAggregator(), ReelSourceCache()
    prompt = os.environ["REELS_BRIEF"].strip()
    if not 1 <= len(prompt) <= 500:
        raise ValueError("Brief outside bounds")
    duration = re.search(r"\b(\d+)\s*(?:секунд[ауы]?|сек|с)\b", prompt, re.I)
    seconds = int(duration[1]) if duration else 16
    if not 8 <= seconds <= 18:
        raise ValueError("Expected 8–18 seconds")
    no_titles = bool(re.search(r"\bбез\s+(?:титров|текста|надписей)\b", prompt, re.I))
    report.update(seconds=seconds, no_titles=no_titles)
    report["stage"] = "scenario"
    collection = reference_gate or os.getenv("REELS_COLLECTION") == "1"
    if collection:
        planning = prompt
        route = plan_reel(planning, router, {}, hint=(
            "Не добавляй руки, людей или реквизит без указания в брифе. "
            "Для предметного плана ищи сам предмет. В обеих поисковых фразах "
            "сохрани действие и объект. Для продолжения действия повтори название предмета. "
            "Это разведочный план, не финальная раскадровка: ищи причину и видимое последствие, "
            "сохрани запас по длительности. Не назначай общий реквизит без необходимости."))
    else:
        route = plan_reel(prompt, router, {})
    shots = route["scenes"]
    if not 2 <= len(shots) <= 8:
        raise ValueError("Invalid scene count")
    report["stage"] = "stock"
    report["search"] = []
    used_pages = set()
    if reference_gate:
        report["stock_attempts"] = []
    pools, queries_by_hash, needs_frames = [], {}, set()
    chosen, reserve, used = [], None, set(OWNER_REJECTED_SHA256)

    linked = related_plans(shots)
    reserve_at = max(linked, default=0)
    report["linked_rows"] = [i + 1 for i in sorted(linked)]

    def find(i, scene, retry=False, anchor=None, active=()):
        found, searched = [], set()
        # A plausible alternative in one pool must not consume the only usable
        # clip for the next role. Uniqueness is enforced on the selected cut.
        split_pools = reference_gate and getattr(router, "self_edit_enabled", False) is True
        seen_hashes = (set(OWNER_REJECTED_SHA256) | {c.sha256 for c in active}) if split_pools else used
        seen_pages = ({normalize_source(c.page_url) for c in active}) if split_pools else used_pages
        attempts = ([1, 2] if reference_gate else [1]) if retry else range(3)
        for attempt in attempts:
            queries, mapping = scene_search([scene], attempt, [], searched)
            if collection:
                original = next(s for s in shots if s["role"] == scene["role"])
                queries = [preserve_action(original["query"], queries[0])]
                mapping = {queries[0]: scene}
            if retry and anchor:
                # Use only attributes actually present in the anchor metadata.
                words = set(re.findall(r"[a-z]+", (anchor.title + " " + anchor.description).lower()))
                hints = [w for w in ("ceramic", "porcelain", "metal", "wooden", "white", "black",
                                     "red", "blue", "green") if w in words and w not in queries[0].split()]
                if hints:
                    queries = [" ".join((queries[0].split() + hints[:2])[:8])]
                    mapping = {queries[0]: scene}
            if retry and queries == [scene["query"]] and (not reference_gate or attempt < 2):
                continue
            if collection and not queries[0]:
                continue
            searched.update(queries)
            report["search"].append(queries)
            options = {}
            if reference_gate:
                options = dict(provider_priority=("mixkit", "coverr", "pexels", "dareful", "pixabay"),
                               excluded_refs=sorted(seen_pages),
                               allow_incomplete_metadata=attempt >= 2)
            try:
                fresh, trace = acquire_verified(
                    stock, queries, "video", work / f"{i}-{attempt}-{retry}",
                    lambda: router.tracker.ensure_available(600), seen_hashes,
                    search_round=attempt, video_limit=2, scenes=mapping, compare=not retry and (collection or i == reserve_at),
                    anchor=anchor, **options)
            except SourceExhausted as exc:
                fresh, trace = exc.candidates, exc.searches
            if reference_gate:
                report["stock_attempts"].extend(
                    {k: row[k] for k in ("provider", "query", "completed", "matching_descriptions",
                                         "pending_frame_review", "reason") if k in row}
                    for row in trace)
                needs_frames.update((scene["role"], entry["downloaded_sha256"])
                                    for row in trace for entry in row.get("candidates", [])
                                    if entry.get("selection_basis") == "frames_required" and entry.get("downloaded_sha256"))
            for c in fresh:
                if reference_gate and normalize_source(c.page_url) in seen_pages:
                    continue
                if (not c.license_url or not c.author or c.ai_generated or not c.origin_verified
                        or c.sha256 in seen_hashes or file_sha256(Path(c.local_path)) != c.sha256):
                    continue
                try:
                    validate_video_source(c, cache.probe(Path(c.local_path)))
                except (RuntimeError, subprocess.SubprocessError, OSError):
                    continue
                seen_hashes.add(c.sha256)
                if reference_gate:
                    seen_pages.add(normalize_source(c.page_url))
                queries_by_hash[(scene["role"], c.sha256)] = queries[0]
                found.append(c)
                if collection and len(found) == 4:
                    break
            if found and (not collection or (retry and (not reference_gate or len(found) >= 2))
                          or len(found) >= 4):
                break
        return (found, dict(scene, query=queries_by_hash[(scene["role"], found[0].sha256)])) if found else ([], scene)

    selected = []
    for i, scene in enumerate(shots):
        anchor = chosen[-1] if i in linked and chosen and chosen[-1].scene_role == shots[i-1]["role"] else None
        found, matched = find(i, scene, anchor=anchor)
        if not found:
            if scene["role"].startswith("bridging") and shot_count(prompt) is None:
                report["omitted"] = scene["role"]
                continue
            raise RuntimeError(f"No verified source for scene {i+1}")
        selected.append(matched)
        pools.append(found)
        chosen.append(found[0])
        if len(found) > 1 and reserve is None:
            reserve = found[1]

    if collection:
        from reel_collection import shortlist
        report["stage"] = "collection"
        linked = related_plans(selected)
        chosen, spares = shortlist(pools, selected, linked, seconds, cache, report)
        selected = [dict(s, query=queries_by_hash[(s["role"], c.sha256)]) for s,c in zip(selected,chosen)]
        order = sorted(range(len(chosen)), key=lambda i: (i in linked, i), reverse=True)
        reserve = next((spares[i][0] for i in order if spares[i]), None)
    report["stage"] = "judge"
    reviews = report["reviews"] = []
    cut = _review_cut(router, prompt, selected, seconds, chosen, reserve, cache, reviews)
    repaired = False
    # Keep accepted shots and their exact timing. One broken reserve must not
    # roll back an independent, valid replacement in another slot.
    if cut.review and cut.review["rejected"] and (collection or len(cut.review["rejected"]) == 1):
        revised, clips, timeline = selected.copy(), list(cut.clips), list(cut.timeline)
        changed = []
        for number in sorted(set(cut.review["rejected"])):
            idx = number - 1
            anchor = clips[idx-1] if idx and (idx in linked or cut.review.get("continuity") == f"shot_{number}") else None
            active_hashes = {clip.sha256 for clip in clips}
            tried = set()
            try:
                candidates = spares[idx] if collection else []
                for discovery in range(2):
                    replaced = False
                    for candidate in candidates:
                        if candidate.sha256 in active_hashes or candidate.sha256 in tried:
                            continue
                        tried.add(candidate.sha256)
                        if reference_gate:
                            try:
                                row = cache.replacement(Path(candidate.local_path), timeline[idx], .15)
                            except (RuntimeError, subprocess.SubprocessError, OSError) as exc:
                                report["replacement_error"] = type(exc).__name__
                                continue
                            if row is None:
                                continue
                            timeline[idx] = row
                        query = queries_by_hash[(selected[idx]["role"], candidate.sha256)]
                        revised[idx], clips[idx] = dict(selected[idx], query=query), candidate
                        changed.append(number)
                        replaced = True
                        break
                    if replaced or discovery:
                        break
                    candidates, _ = find(idx, selected[idx], retry=True, anchor=anchor, active=clips)
            except (RuntimeError, subprocess.SubprocessError, OSError) as exc:
                report["replacement_error"] = type(exc).__name__
        if changed:
            report["replacement_rows"] = changed
            if reference_gate:
                # Reserve the second Decision call for the actual completed video.
                cut = ReelCut(clips, timeline, revised, cut.review)
                repaired = True
            else:
                try:
                    other = _review_cut(router, prompt, revised, seconds, clips, None, cache, reviews)
                    if other.review and continuity_rank(other.review) > continuity_rank(cut.review):
                        cut = other
                except (RuntimeError, subprocess.SubprocessError, OSError) as exc:
                    report["replacement_error"] = type(exc).__name__
    report["review"] = cut.review
    if reference_gate:
        report["review_is_pre_replacement"] = repaired
    brief = cut.review["brief"] if cut.review else None
    if (brief == "conflict" and not repaired) or (report.get("omitted") and brief != "match"):
        raise RuntimeError("Brief conflict or unconfirmed shortened sequence")
    manual = bool(not cut.review or cut.review["rejected"] or report.get("omitted"))
    if cut.review and cut.review.get("continuity", "unclear") != "consistent":
        manual = True
        report["warning"] = "Проверьте постоянство предмета: " + cut.review.get("continuity", "unclear")
    report["manual_fallback"] = manual
    report["judge_unavailable"] = cut.review is None
    report["sources"] = [dict(url=c.page_url, author=c.author, license=c.license_url, sha256=c.sha256)
                         for c in cut.clips]
    report["timeline"] = [{k: row[k] for k in ("start", "frames") if k in row} for row in cut.timeline]
    report["stage"] = "render"
    title = "" if no_titles else route["visual_title"]
    path = work / "preview.mp4"
    meta = build_video_reel([c.local_path for c in cut.clips], path, work / "edit",
                            title=title, subtitle="" if no_titles else route["visual_subtitle"], brand_line="",
                            router=router, prompt=prompt, report=report,
                            total_seconds=seconds, locked_timeline=cut.timeline, source_cache=cache)
    if abs(meta["duration"] - seconds) > 0.04 or (no_titles and meta.get("title_bbox_pct")):
        raise RuntimeError("Preview does not match requested timing or title policy")
    report["stage"] = "audit"
    qa = audit_video(path, prompt, "", None, workdir=work / "edit")
    if (not qa.passed or qa.artifact_sha256 != file_sha256(path)
            or path.stat().st_size > REEL_MAX_BYTES or meta["continuity"]["black_intervals"]):
        raise RuntimeError("Technical review failed")
    if reference_gate:
        report["stage"] = "reference_review"
        view = cut.review or {}
        scores = view.get("scores", {})
        story_in_caption = (report.get("caption_origin") == "agent_self_edited"
                            and view.get("brief") == "match" and view.get("continuity") == "consistent"
                            and not view.get("replan") and view.get("weakest_shot",0) >= .35
                            and scores.get("plan",0) >= .45 and scores.get("story",1) < .42)
        if repaired or (cut.review and not cut.review["rejected"]) or story_in_caption:
            final = review_export(path, work / "final-proof", router, prompt)
            report["reference_review"] = final
            verdict = final.get("criteria", {}).get("brief")
            pending_roles = [clip.scene_role for clip in cut.clips if (clip.scene_role, clip.sha256) in needs_frames]
            if pending_roles:
                report["metadata_fallback_roles"] = pending_roles
            brief_unconfirmed = verdict == "mismatch" or ((brief == "conflict" or pending_roles) and verdict != "match")
            if brief_unconfirmed:
                report["warning"] = "Черновик: соответствие кадров брифу не подтверждено."
            manual = brief_unconfirmed or final["status"] != "match" or final["sha256"] != qa.artifact_sha256
        else:
            report["reference_review"] = {"status": "not_verified", "reason": "preliminary_review_unresolved"}
        manual = manual or bool(report.get("weak_layout"))
        report["manual_fallback"] = manual
    report.update(stage="complete", artifact_sha256=qa.artifact_sha256,
                  outcome="draft" if manual else ("reference_match" if reference_gate else "preview"),
                  autonomy_verified=bool(reference_gate and not manual and (
                      no_titles or report.get("caption_origin") == "agent_self_edited")))
    accepted_name = "reel.mp4" if reference_gate else "preview.mp4"
    path.replace(out / ("manual-review.mp4" if manual else accepted_name))


if __name__ == "__main__":
    output = Path("private-trial")
    output.mkdir()
    status = {"publication_authorized": False, "stage": "init"}
    try:
        with TemporaryDirectory(dir=".") as tmp:
            run(Path(tmp), output, status, reference_gate=True)
    except Exception as exc:
        status["failure"] = type(exc).__name__
        raise SystemExit(f"Failed at {status['stage']}: {type(exc).__name__}") from None
    finally:
        (output / "report.json").write_text(json.dumps(status, ensure_ascii=False, indent=2))
