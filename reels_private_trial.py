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
from reel_review import continuity_rank, repair_plan, MIN_PLAN, MIN_QUERY
from reel_brief_review import split_brief, final_review
from config import db_path
from db import GrowthDB
from licensed_media import acquire_verified, SourceExhausted
from manual_media_preview import _review_cut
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
    action = re.compile(r"^(?:pour|steam|flow|drip|open|clos|close|walk|run|runn|fall|break|cut|cutt|fill|pick|turn|driv|drive|stir|stirr|mix|melt|roll|fly|jump|blow|sway|wash|write|writ|rain|snow)(?:s|ed|ing)?$")
    verbs = [w for w in original.split() if action.fullmatch(w)]
    stem = lambda word: re.sub(r"(?:ing|ed|s)$", "", word)
    present = {stem(w) for w in query.split()}
    missing = [w for w in verbs if stem(w) not in present]
    return " ".join((missing + query.split())[:8])


# Only unambiguous shared conditions may be recovered from the visual brief.
# Never apply a time change or a quoted line of dialogue to every shot.
CONDITIONS = (
    (r"закат\w*|sunset", "sunset dusk sundown"),
    (r"рассвет\w*|восход\w*|sunrise", "sunrise dawn"),
    (r"утр(?:о|ом|а|ен\w*)|morning", "morning"),
    (r"вечер\w*|evening", "evening"),
    (r"ноч(?:ь|ью|и|н\w*)|night", "night nighttime"),
    (r"зим(?:а|ой|н\w*)|winter", "winter"),
    (r"осен\w*|autumn", "autumn fall"),
    (r"лет(?:о|ом|н\w*)|summer", "summer"),
    (r"весн\w*|весенн\w*|spring", "spring"),
    (r"туман\w*|fog", "fog foggy mist misty"),
    (r"дожд(?:ь|я|ём|ем|лив\w*)|rain", "rain rainy raining"),
    (r"снег(?:а|ом|у|опад\w*)?|snow", "snow snowy snowfall"),
)


def shared_settings(prompt):
    visual = re.split(r"\b(?:в титрах|текст титров|реплики)\b", prompt.casefold())[0]
    visual = re.sub(r'«[^»]*»|"[^"]*"', '', visual)
    if re.search(r"\b(?:сначала|затем|потом|только в|в конце|в начале|переход от|смена|from|then)\b", visual):
        return []
    groups = []
    for pattern, names in CONDITIONS:
        match = re.search(r"\b(?:"+pattern+r")\b", visual)
        if match and not re.search(r"\b(?:без|нет|не|после|до|кроме|no|without|after|before)\b[^,.!?;]{0,28}$",
                                   visual[:match.start()]):
            groups.append(names.split())
    # Opposing times or seasons belong to individual scenes.
    for category in ({"sunrise","sunset","morning","evening","night"},
                     {"spring","summer","autumn","winter"}):
        if sum(g[0] in category for g in groups)>1:
            groups = [g for g in groups if g[0] not in category]
    return groups


# Stock tags describe visible things. Keep the original brief intact for the judge.
STYLE = set("""diffuse diffused soft harsh muted moody cinematic atmospheric aesthetic beautiful
dreamy dramatic ethereal nostalgic melancholy melancholic lonely peaceful gentle cozy emotional
lighting light backlit backlighting bokeh glowy glow softly shallow focus depth contrast palette
film grain feeling mood atmosphere warm cool delicate subtle poetic magical dreamy tranquil
closeup cinematic wide macro shot footage through in on under with the at from a an and of""".split())
SEARCHABLE = {w for _, group in CONDITIONS for w in group.split()} | set(
    "overcast cloudy clouds sunny storm stormy lightning windy sunlight moonlight twilight daylight".split())


def stock_scene(scene):
    # Metadata checks must not require a stock author to describe an artistic effect.
    return dict(scene, setting=[w for w in scene["setting"] if w in SEARCHABLE],
                context=[w for w in scene["context"] if w not in STYLE])


def protect_query(query, scene, groups, *, role_groups=()):
    scene = stock_scene(scene)
    terms = list(dict.fromkeys(w for w in query.split() if w not in STYLE or (w == "light" and ("light" in scene["subjects"] or len(set(query.split()) - STYLE) == 1))))
    required = list(groups) + list(role_groups)
    if scene["setting"] and not any(set(scene["setting"]).intersection(g) for g in required):
        required.append(scene["setting"])
    keys = [next((w for w in g if w in terms),g[0]) for g in required]
    subjects = [w for w in scene["subjects"] if w not in STYLE]
    subject = next((w for w in terms if w in subjects),None)
    if not subject and subjects and not terms:
        subject = subjects[0]
        terms.append(subject)
    actions = [w for w in terms if preserve_action(w,"") or w.endswith("ing")]
    context = [w for w in terms if w in scene["context"]]
    priority = ([subject] if subject else []) + actions[:1] + context[:1] + keys + terms
    if role_groups:
        essential = list(dict.fromkeys(([subject] if subject else []) + actions[:1] + keys))
        priority = essential + context + terms
        limit = max(5, len(essential))
    else:
        limit = 5
    chosen = list(dict.fromkeys(priority))[:limit]
    ordered = [w for w in terms if w not in keys] + list(dict.fromkeys(keys))
    return " ".join(w for w in ordered if w in chosen)


# Strip stylistic modifiers only in the working copy used to plan footage.
# Preserve the source brief for captions, exclusions and final review.
VISUAL_STYLE = re.compile(
    r"\b(?:атмосферн|кинематографичн|кинематографическ|ностальгическ|поэтичн|"
    r"меланхоличн|мечтательн|завораживающ|умиротворяющ|драматичн|живописн)\w*\b"
    r"|\b(?:рассеян{1,2}|мягк|приглуш[её]нн|нежн|волшебн|загадочн)\w*\s+"
    r"(?=(?:свет|освещени|сияни|подсветк)\w*\b)", re.I)


def literal_text(text):
    clean = VISUAL_STYLE.sub("",text)
    return re.sub(r"\s+([.,!?])",r"\1"," ".join(clean.split()))


def literal_plan(route):
    scenes = []
    for row in route["scenes"]:
        scene = stock_scene(row)
        scene["cue"] = literal_text(row["cue"]) or row["subjects"][0]
        for key in ("query","fallback_query"):
            scene[key] = protect_query(row[key],scene,[])
        scenes.append(scene)
    return dict(route,scenes=scenes,concept=" → ".join(s["cue"] for s in scenes),
                stock_queries=[s["query"] for s in scenes])


MANUAL_FEEDBACK_PATH = Path(__file__).resolve().parent / "agent" / "manual-reel-calibration.json"


def manual_feedback(prompt):
    """Read owner-reviewed cases afresh; never turn a rejection into a global style example."""
    try:
        bank = json.loads(MANUAL_FEEDBACK_PATH.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    canonical = lambda text: " ".join(text.casefold().split())
    rows = bank.get("entries", [])
    return [row for row in rows if row.get("status") == "rejected"
            and isinstance(row.get("brief"),str) and canonical(row["brief"]) == canonical(prompt)]



def feedback_search_conditions(rows):
    """Only literal shared stock conditions from recorded owner review."""
    groups=[]
    for row in rows:
        for terms in row.get("search_shared_conditions", []):
            if not isinstance(terms,list):
                continue
            group=list(dict.fromkeys(x for x in terms if isinstance(x,str) and x in SEARCHABLE))
            if group and not any(set(group)==set(previous) for previous in groups):
                groups.append(group)
    return groups



def feedback_role_conditions(rows, role):
    """Literal stock anchors scoped to an owner-reviewed role in the same brief."""
    groups = []
    for row in rows:
        by_role = row.get("search_role_conditions", {})
        terms = by_role.get(role, ()) if isinstance(by_role, dict) else ()
        if not isinstance(terms, list):
            continue
        for values in terms:
            if not isinstance(values, list):
                continue
            group = list(dict.fromkeys(w for w in values if isinstance(w,str)
                                      and re.fullmatch(r"[a-z]{2,22}",w) and w not in STYLE))
            if group and not any(set(group) & set(previous) for previous in groups):
                groups.append(group)
    return groups[:4]


def feedback_role_exclusions(rows, role):
    """Apply literal rejected substitutions only to this brief and role."""
    return list(dict.fromkeys(
        term for row in rows for term in row.get("search_role_exclusions", {}).get(role, [])
        if isinstance(term, str) and re.fullmatch(r"[a-z]{2,22}(?: [a-z]{2,22})?", term)
    ))[:12]


def feedback_required_metadata(rows, role):
    """All scoped groups must have some positive evidence before visual review."""
    groups = []
    for row in rows:
        for aliases in row.get("required_object_metadata", {}).get(role, []):
            group = [w for w in aliases if isinstance(w, str) and re.fullmatch(r"[a-z]{2,22}", w)]
            if group and group not in groups:
                groups.append(group)
    return groups[:4]


def run(work, out, report):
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
    collection = os.getenv("REELS_COLLECTION") == "1"
    parts = split_brief(prompt)
    planning = literal_text(parts["visual"]) or "Собрать рилс"
    feedback = manual_feedback(prompt)
    required_objects = [row["required_same_object"] for row in feedback
                        if isinstance(row.get("required_same_object"), str)
                        and 1 <= len(row["required_same_object"]) <= 100]
    if required_objects:
        router.required_same_object = required_objects[-1]
        report["required_same_object"] = required_objects[-1]
    notes = list(dict.fromkeys(row.get("visual_requirement","") for row in feedback))
    if feedback:
        report["manual_feedback_loaded"] = [row["id"] for row in feedback]
        planning += " " + " ".join(note for note in notes[-3:] if note)
    if shot_count(prompt) and not shot_count(planning):
        planning += f" {shot_count(prompt)} плана."
    report["brief_parts"] = parts
    if collection and not shot_count(prompt) and seconds >= 13:
        planning += " 4 плана."
    report["visual_brief"] = planning
    route = literal_plan(plan_reel(planning, router, {}, hint=(
        "Уже в concept и cue перечисляй только то, что видно: конкретный предмет, "
        "действие, простое условие. Например: море на закате, свет из окна, поезд прибывает. "
        "Без оценочных эпитетов, описания настроения, качества света и требований к камере. "
        "Эмоциональную перемену покажи сменой наблюдаемых действий. Не выдумывай реквизит. "
        "Для стока 2–4 английских слова. В обоих запросах сохрани объект и действие. "
        "Отличай условия съёмки от реплик и отрицаний. Не добавляй людей без указания.")))
    report["visual_plan"] = route["concept"]
    shots = route["scenes"]
    groups = shared_settings(planning)
    for group in feedback_search_conditions(feedback):
        if not any(set(group) & set(existing) for existing in groups):
            groups.append(group)
    report["shared_conditions"] = [g[0] for g in groups]
    report["scene_settings"] = [s["setting"] for s in shots]
    if not 2 <= len(shots) <= 8:
        raise ValueError("Invalid scene count")
    report["stage"] = "stock"
    report["search"] = []
    pools, queries_by_hash, conditional_hashes = [], {}, set()
    chosen, reserve, used = [], None, set(OWNER_REJECTED_SHA256)

    linked = related_plans(shots)
    reserve_at = max(linked, default=0)
    report["linked_rows"] = [i + 1 for i in sorted(linked)]

    def find(i, scene, retry=False, anchor=None, rebuilt=False):
        found, searched = [], set()
        excluded_by_owner = {sha for row in feedback for sha in row.get("exclude", {}).get(scene["role"], [])
                             if isinstance(sha,str) and re.fullmatch(r"[a-f0-9]{64}",sha)}
        for attempt in ([1, 2] if retry and collection else [1] if retry else range(3)):
            queries, mapping = scene_search([scene], attempt, [], searched)
            if collection:
                original = scene if rebuilt else next(s for s in shots if s["role"] == scene["role"])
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
            role_groups = feedback_role_conditions(feedback, scene["role"])
            queries = [protect_query(queries[0], scene, groups, role_groups=role_groups)]
            stock_input = stock_scene(scene)
            stock_input["owner_exclusions"] = feedback_role_exclusions(feedback, scene["role"])
            stock_input["required_object_metadata"] = feedback_required_metadata(feedback, scene["role"])
            mapping = {queries[0]: stock_input}
            if retry and queries == [scene["query"]] and attempt < 2:
                continue
            if collection and queries[0] in searched and len(found) >= 2:
                # Exhausted synonyms: keep the action and rotate the stock provider.
                if attempt == 1:
                    continue
            if collection and not queries[0]:
                continue
            searched.update(queries)
            report["search"].append(queries)
            try:
                fresh, trace = acquire_verified(
                    stock, queries, "video", work / f"{i}-{attempt}-{retry}-{rebuilt}",
                    lambda: router.tracker.ensure_available(600), used | excluded_by_owner,
                    search_round=attempt, video_limit=2, scenes=mapping, compare=not retry and (collection or i == reserve_at),
                    anchor=anchor, allow_incomplete_metadata=collection and attempt >= 2)
            except SourceExhausted as exc:
                fresh, trace = exc.candidates, exc.searches
            conditional_hashes.update(c["downloaded_sha256"] for row in trace
                                      for c in row.get("candidates", [])
                                      if c.get("selection_basis") == "frames_required" and c.get("downloaded_sha256"))
            for c in fresh:
                if (not c.license_url or not c.author or c.ai_generated or not c.origin_verified
                        or c.sha256 in used or c.sha256 in excluded_by_owner
                        or file_sha256(Path(c.local_path)) != c.sha256):
                    continue
                try:
                    validate_video_source(c, cache.probe(Path(c.local_path)))
                except (RuntimeError, subprocess.SubprocessError, OSError):
                    continue
                used.add(c.sha256)
                queries_by_hash[c.sha256] = queries[0]
                found.append(c)
                if collection and len(found) == 4:
                    break
            if found and (not collection or retry or len(found) >= 4):
                break
        return (found, dict(scene, query=queries_by_hash[found[0].sha256])) if found else ([], scene)

    selected = []
    for i, scene in enumerate(shots):
        anchor = chosen[-1] if i in linked and chosen and chosen[-1].scene_role == shots[i-1]["role"] else None
        found, matched = find(i, scene, anchor=anchor)
        if not found:
            if scene["role"] == "bridging" and shot_count(prompt) is None:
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
        selected = [dict(s, query=queries_by_hash[c.sha256]) for s,c in zip(selected,chosen)]
        order = sorted(range(len(chosen)), key=lambda i: (i in linked, i), reverse=True)
        reserve = next((spares[i][0] for i in order if spares[i]), None)
    report["stage"] = "judge"
    reviews = report["reviews"] = []
    cut = _review_cut(router, planning, selected, seconds, chosen, reserve, cache, reviews)
    # Keep the first timeline intact until the replacement wins the existing ranking.
    if cut.review and cut.review["rejected"] and (collection or len(cut.review["rejected"]) == 1):
        revised, clips = selected.copy(), list(cut.clips)
        timeline = [dict(row) for row in cut.timeline]
        changed = []
        rebuild = set()
        if cut.review.get("replan"):
            scores = cut.review["scores"]
            rebuild = {n-1 for n in cut.review["rejected"] if scores.get("plan",1)<MIN_PLAN
                       or scores.get(f"query_{n}",1)<MIN_QUERY}
            candidate = dict(route, scenes=selected.copy())
            roles = {selected[i]["role"] for i in rebuild}
            report["replan_rows"] = sorted(i+1 for i in rebuild)
            if roles and repair_plan(router,planning,candidate,roles):
                new_plan = literal_plan(candidate)["scenes"]
            else:
                report["replan_unavailable"] = True
                rebuild.clear()
        for number in cut.review["rejected"]:
            idx = number - 1
            anchor = clips[idx-1] if idx and (idx in linked or cut.review.get("continuity") == f"shot_{number}") else None
            try:
                active = {c.sha256 for c in clips}
                attempted = set()
                source_scene = new_plan[idx] if idx in rebuild else selected[idx]
                candidates = spares[idx] if collection and idx not in rebuild else []
                for use_live_search in (False, True):
                    if use_live_search:
                        candidates, _ = find(idx,source_scene,retry=idx not in rebuild,
                                             anchor=anchor,rebuilt=idx in rebuild)
                    chosen_slot = None
                    for candidate in candidates:
                        if candidate.sha256 in active or candidate.sha256 in attempted:
                            continue
                        attempted.add(candidate.sha256)
                        try:
                            window = cache.replacement(Path(candidate.local_path), timeline[idx], .15)
                        except (RuntimeError, subprocess.SubprocessError, OSError) as exc:
                            report["replacement_error"] = type(exc).__name__
                            continue
                        if window:
                            chosen_slot = candidate
                            timeline[idx] = window
                            q = queries_by_hash[candidate.sha256]
                            revised[idx], clips[idx] = dict(source_scene, query=q), candidate
                            changed.append(number)
                            break
                    if chosen_slot:
                        break
            except (RuntimeError, subprocess.SubprocessError, OSError) as exc:
                report["replacement_error"] = type(exc).__name__
        if changed:
            report["replacement_rows"] = changed
            try:
                other = _review_cut(router, planning, revised, seconds, clips, None, cache, reviews, locked_timeline=timeline)
                if other.review and continuity_rank(other.review) > continuity_rank(cut.review):
                    cut = other
            except (RuntimeError, subprocess.SubprocessError, OSError) as exc:
                report["replacement_error"] = type(exc).__name__
    report["review"] = cut.review
    report["visually_required_slots"] = [i+1 for i,c in enumerate(cut.clips) if c.sha256 in conditional_hashes]
    brief = cut.review["brief"] if cut.review else None
    if brief == "conflict" or (report.get("omitted") and brief != "match"):
        raise RuntimeError("Brief conflict or unconfirmed shortened sequence")
    manual = bool(not cut.review or cut.review["rejected"] or report.get("omitted"))
    if cut.review and cut.review.get("continuity", "unclear") != "consistent":
        manual = True
        report["warning"] = "Проверьте постоянство предмета: " + cut.review.get("continuity", "unclear")
    report["manual_fallback"] = manual
    report["judge_unavailable"] = cut.review is None
    report["sources"] = [dict(url=c.page_url, author=c.author, license=c.license_url) for c in cut.clips]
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
    report["stage"] = "final_review"
    result = final_review(router,path,cut.timeline,prompt,report.get("lines",[]),work)
    report["final_review"] = result
    manual = (manual or result["status"] != "pass" or bool(report.get("weak_layout"))
              or result.get("artifact_sha256") != qa.artifact_sha256)
    report["manual_fallback"] = manual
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
