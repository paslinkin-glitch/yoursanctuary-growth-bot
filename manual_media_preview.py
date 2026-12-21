"""Приватные черновики с технической проверкой и ручным одобрением владельца."""
from __future__ import annotations

import itertools
import json
import logging
import re
import subprocess
import tempfile
from dataclasses import dataclass
from typing import Any, Sequence
from pathlib import Path

from ai_client import ModelRouter, TokenBudgetExceeded
from config import BASE_DIR, env
from licensed_media import acquire_verified, SourceExhausted
from media_pipeline import (REEL_MAX_BYTES, ReelSourceCache, VideoContinuityError, build_video_reel,
                            render_editorial_photo, probe_video)
from media_production import (CAT, REPORTS, build_reel_blocker, checkpoint, dump, gate_assert, git_run,
    run_cli, forbidden_capture_request, resolve_photo_typography, resolve_video_typography,
    source_view, retry_stock_queries, validate_video_source)
from cloud_visual_qa import exact_hash
from operator_contract import text_gate_passed
from qa_gate import audit_photo, audit_video
from reel_control import shot_count
from reel_scenario import Scene, edit_plan, scene_search
from reel_review import MAX_REVIEWS, ReviewUnavailable, repair_plan, review_rank, review_sequence
from stock_media import OWNER_REJECTED_SHA256, StockCandidate




# Measured on the delivered exports. These are observations, not owner votes.
_BASELINE = {
    318525826: ("Тише, чем кажется", ["light_jump"]),
    318525832: ("Тихий переход", ["portrait_overlap"]),
    318525837: ("Тишина перед началом", ["dark_end", "still_end"]),
}

def _recent_reels():
    rows = []
    for path in sorted(REPORTS.glob("task-*-*.manual-review.json"), reverse=True):
        try:
            row = json.loads(path.read_text(encoding="utf-8"))
            if row.get("kind") != "video" or row.get("delivery_status") != "verified":
                continue
            uid = int(row["update_id"])
            title, flags = _BASELINE.get(uid, ("", []))
            meta = row.get("render_meta", {})
            rows.append((uid, meta.get("selection", {}).get("title", title),
                         row.get("caption",""), meta.get("art_signals", {}).get("flags", flags)))
            if len(rows) == 8:
                break
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
    return rows

def _weights(rows):
    return {key:sum(key in flags for _,_,_,flags in rows[:5])
            for key in ("light_jump","dark_end","still_end","portrait_overlap")}

def _art_signals(path, cuts):
    # Estimate tonal discontinuity and motion on the exact final export.
    raw = subprocess.check_output(["ffmpeg","-nostdin","-v","error","-i",str(path),
        "-vf","scale=54:96,format=gray","-f","rawvideo","-"],timeout=45)
    size = 54*96
    frames = [raw[i:i+size] for i in range(0,len(raw)-size+1,size)]
    indices = [round(t*30) for t in cuts if 0 < round(t*30) < len(frames)]
    end = frames[indices[-1] if indices else len(frames)//2:]
    if len(end)<2:
        return {"flags":[], "measured":False}
    jump = max((abs(sum(frames[i])-sum(frames[i-1]))/size for i in indices),default=0)
    dark = sum(v<32 for frame in end for v in frame)/(size*len(end))
    motion = sum(abs(a-b) for x,y in zip(end,end[1:]) for a,b in zip(x,y))/(size*(len(end)-1))
    flags = []
    if jump>70: flags.append("light_jump")
    if dark>.60: flags.append("dark_end")
    if motion<.30 and len(end)>=120: flags.append("still_end")
    return {"measured":True,"flags":flags,"max_cut_luma_delta":round(jump,2),
            "end_dark_fraction":round(dark,3),"end_motion":round(motion,3)}

def _rank_reels(candidates, shots, seconds, work, prompt, history=()):
    """Сохраняем порядок сцен при выборе совместимых по яркости и длительности клипов."""
    count = len(shots)
    queries = [shot["query"] for shot in shots]
    if len(candidates) < count:
        return
    by_role = {c.scene_role: c for c in candidates}
    if len(candidates) == count and all(s["role"] in by_role for s in shots):
        clips = tuple(by_role[s["role"]] for s in shots)
        if sum(max(0, c.duration - .12) for c in clips) >= seconds:
            yield clips, None
        return
    from PIL import Image, ImageStat
    def words(value):
        return set(re.findall(r"[a-zа-яё]{3,}", str(value).lower())) - {
            "the","and","with","slow","motion","video","beautiful","calm","quiet","atmosphere"}
    weights = _weights(history)
    topics = [words(q) for q in queries]
    nature = words("sea ocean forest mountain mountains hills lake sunrise sunset field meadow sky beach landscape coast valley horizon woodland waterfall path river")
    detail = words("hand hands curtain curtains window coffee book cup closeup macro droplets detail ripples")
    portrait = words("portrait face selfie woman man girl boy model people iphone smartphone")
    requested_person = bool(re.search(r"человек|женщин|мужчин|портрет|лицо|люди|телефон|смартфон|person|portrait", prompt, re.I))
    rows = []
    for c in candidates:
        tags = words(f"{c.title} {c.tags} {c.page_url.split('/')[-1]}")
        levels = []
        pixels = []
        for index in (1, 2, 3):
            frame = work / f"source-{c.sha256[:10]}-{index}.jpg"
            if frame.is_file():
                with Image.open(frame) as im:
                    sample = im.convert("L").resize((36,64))
                    pixels.append(sample.tobytes())
                    levels.append(ImageStat.Stat(sample).mean[0])
        match = [min(3,len(tags & q)) for q in topics]
        base = 3 * max(match,default=0)
        if tags & portrait and not requested_person:
            base -= 6 + min(3,weights["portrait_overlap"])
        if levels and max(levels) < 32:
            base -= 4
        still = len(pixels)>1 and all(sum(abs(a-b) for a,b in zip(x,y))/len(x)<3 for x,y in zip(pixels,pixels[1:]))
        rows.append((tags, levels, match, base, still))
    beam = [(0, ())]
    for pos in range(count):
        pool = []
        for score, seq in beam:
            for j, (tags, levels, match, base, still) in enumerate(rows):
                if j in seq or candidates[j].scene_role != shots[pos]["role"]:
                    continue
                value = score + base
                if match:
                    value += 2 * match[pos]
                if pos == 0 and tags & detail:
                    value += 3
                if pos == count-1 and tags & nature:
                    value += 4
                if pos == count-1 and levels:
                    if not re.search(r"темн|тёмн|ночн|силуэт",prompt,re.I) and sum(levels)/len(levels)<45:
                        value -= 2 * weights["dark_end"]
                    if still and not re.search(r"статич|неподвиж",prompt,re.I):
                        value -= weights["still_end"]
                if seq:
                    previous, light, _, _, _ = rows[seq[-1]]
                    value += min(3, len(tags & previous))
                    if light and levels:
                        value -= abs(light[-1]-levels[0])/30 * (1 + .4*weights["light_jump"])
                pool.append((value,seq+(j,)))
        beam = sorted(pool,key=lambda item:-item[0])[:64]
    # Запасной вариант также обязан сохранять порядок сцен.
    longest = []
    for shot in shots:
        available = [i for i, c in enumerate(candidates)
                     if i not in longest and c.scene_role == shot["role"]]
        if not available:
            return
        longest.append(max(available, key=lambda i: candidates[i].duration))
    if not any(set(seq) == set(longest) for _, seq in beam):
        beam.append((None, tuple(longest)))
    for score, seq in beam:
        clips = tuple(candidates[j] for j in seq)
        if sum(max(0,c.duration-.12) for c in clips) >= seconds:
            yield clips, round(score,2) if score is not None else None

@dataclass(frozen=True)
class ReelCut:
    """Сохраняем монтаж вместе со сценами, даже если проверка недоступна."""
    clips: list[StockCandidate]
    timeline: list[dict[str, Any]]
    scenes: list[Scene]
    review: dict[str, Any] | None

    def replacement_roles(self) -> set[str]:
        if not self.review or self.review["attempt"] >= MAX_REVIEWS:
            return set()
        return {self.scenes[i - 1]["role"] for i in self.review["rejected"]}


def preview_notice(meta: dict[str, Any]) -> str:
    """Предупреждение видит только владелец в Telegram."""
    notes = []
    if meta.get("manual_fallback"):
        attempt = meta.get("selected_review")
        if attempt:
            rejected = meta["scene_reviews"][attempt - 1]["rejected"]
            label = "план" if len(rejected) == 1 else "планы"
            notes.append(f"возможны расхождения с запросом. Проверьте {label} " + ", ".join(map(str, rejected)))
        else:
            notes.append("кадры не проверены автоматически. Проверьте вручную")
    if meta.get("planned_clips"):
        notes.append(f"использовано {meta['clips_used']} из {meta['planned_clips']} планов")
    return "Черновик • " + " • ".join(notes or ["художественная проверка вручную"]) + "\n\n"


def _review_cut(router: ModelRouter, prompt: str, shots: list[Scene], seconds: float,
                choice: Sequence[StockCandidate], reserve: StockCandidate | None,
                sources: ReelSourceCache, reviews: list[dict[str, Any]], *, locked_timeline=None,
                ) -> ReelCut:
    """Отбираем замену до кодирования. Проверяем и монтируем одни и те же отрезки."""
    chosen = list(choice)
    plan = edit_plan(shots)
    clips = sources.clips([c.local_path for c in chosen])
    if locked_timeline is None:
        timeline = sources.timeline(clips, seconds, plan)
    else:
        if len(locked_timeline) != len(clips) or sum(row["frames"] for row in locked_timeline) != seconds*30:
            raise RuntimeError("Invalid replacement timeline")
        timeline = [dict(row) for row in locked_timeline]
    strips = []
    for (path, _), row in zip(clips, timeline):
        strip, row["mean_luma"] = sources.sample(path, row["start"], row["duration"])
        strips.append(strip)

    alternative = None
    if reserve:
        index = next(i for i, c in enumerate(chosen) if c.scene_role == reserve.scene_role)
        path = Path(reserve.local_path)
        try:
            other = sources.replacement(path, timeline[index], plan[index]["start_fraction"])
            if other:
                strip, other["mean_luma"] = sources.sample(path, other["start"], other["duration"])
                alternative = (index, reserve.sha256, strip)
        except (VideoContinuityError, OSError, subprocess.SubprocessError):
            # Неисправный резерв не препятствует проверке основной версии.
            pass
    try:
        review = review_sequence(router, prompt, shots, [c.sha256 for c in chosen],
                                 reviews, strips, alternative=alternative)
    except (ReviewUnavailable, TokenBudgetExceeded) as exc:
        logging.warning("reel_review unavailable=%s", type(exc).__name__)
        return ReelCut(chosen, timeline, shots, None)
    if review["comparison"].get("selected") and reserve and alternative:
        chosen[index] = reserve
        timeline[index] = other
    gate_assert([c.sha256 for c in chosen] == review["ordered_sha256"],
                "Не удалось подтвердить выбранную последовательность кадров")
    return ReelCut(chosen, timeline, shots, review)


def prepare_manual_preview(runner, uid, draft_id, prompt, route, caption, text_qa,
                           directory, excluded_hashes=()):
    gate_assert(env("GITHUB_ACTIONS")=="true" and env("GITHUB_REF_NAME")=="main",
                "Черновики только в штатном GitHub исполнителе")
    gate_assert(text_gate_passed(text_qa) and len(caption.encode("utf-16-le"))//2<=600,
                "Подпись не прошла контроль")
    gate_assert(not forbidden_capture_request(prompt), "Захват интерфейса/новый логотип запрещён")
    gate_assert(not (re.search(r"(?i)\bкарусел[ьияею]\b",prompt) and not re.search(r"(?i)без карусели",prompt)),
                "Карусель требует отдельного конвейера")
    kind=route["kind"]
    rev=route.get("_revision")
    from reel_edits import restore
    gate_assert(kind in {"photo","video"},"Недопустимый тип медиа")
    if kind=="video":
        gate_assert(not re.search(r"(?i)(добавь музыку|с музыкой|озвучь|добавь звук)",prompt),
                    "Добавленное аудио запрещено")
        m=re.search(r"(?i)(\d+)\s*(?:секунд|сек\b|с\b)",prompt)
        seconds=int(m[1]) if m else 10
        requested_count = shot_count(prompt)
        count = requested_count if requested_count is not None else 2
        gate_assert(8<=seconds<=18 and 2<=count<=8,"Допустимо 8–18 секунд и 2–8 планов")
        if rev:
            parent=rev["parent"]
            previous=parent["render_meta"]
            seconds=previous["duration"]
            count=len(parent["sources"])
            title,subtitle=rev["title"],rev["subtitle"]
            policy={"required":bool(title or subtitle or rev["brand"])}
        else:
            if not m:seconds=12
            shots = route["scenes"]
            count = len(shots)
            title,subtitle,policy=resolve_video_typography(runner,prompt,route)
    else:
        title,subtitle,policy=resolve_photo_typography(runner,prompt,route)
        count=1
    gate_assert(not re.search(r"(?i)смени мир свайпом|yoursanctuary",title+" "+subtitle),
                "Устаревший бренд в титре")
    brand="Твое пространство" if policy["required"] and re.search(r"(?i)реклам|баннер|промо",prompt) else ""
    if rev:brand=rev["brand"]
    run_cli(["agent/material-catalog.mjs",CAT])
    catalog=json.loads(CAT.read_text(encoding="utf-8"))
    excluded=set(excluded_hashes)|set(OWNER_REJECTED_SHA256)
    refs=[]
    for entry in catalog["entries"]:
        excluded.update([entry["artifact_sha256"],*entry["source_sha256s"]])
        refs.extend(entry["source_refs"])
    gate_assert(not list(REPORTS.glob(f"task-{uid}-*.quality.json")) and
                not list(REPORTS.glob(f"task-{uid}-*.manual-review.json")),
                "Материал уже сохранён; повторное производство запрещено")
    for old in REPORTS.glob("task-*-*.manual-review.json"):
        row=json.loads(old.read_text(encoding="utf-8"))
        excluded.add(row["artifact_sha256"])
        for item in row["sources"]:
            excluded.add(item["sha256"])
            refs.extend([item["page_url"],item["download_url"]])
    directory.mkdir(parents=True,exist_ok=True)
    path=directory/(draft_id+(".png" if kind=="photo" else ".mp4"))
    searches=[]; candidates=[]; completed=set(); tried=set(); attempts=0; failures=[]
    attempted_hashes=set(excluded); attempted_refs=list(refs)
    limit=2 if kind=="video" else 3
    history = _recent_reels() if kind=="video" else []
    review_enabled = kind == "video" and not rev and bool(env("OPENROUTER_API_KEY"))
    source_cache = ReelSourceCache() if review_enabled else None
    reviews = []
    cuts: list[ReelCut] = []
    planned_count = count
    search_rounds = 0
    shot_queries: dict[str, str] = {}
    revised_at = 0
    selected=None
    processing_failed = False
    with tempfile.TemporaryDirectory(prefix="ys-manual-preview-") as tmp:
        work=Path(tmp)
        # Один резервный поиск, если первый полный набор нашли лишь на третьем круге.
        for round_no in range(1 if rev else 3 + int(review_enabled)):
            if round_no >= 3 and not reviews:
                break
            checkpoint(runner)
            batch=work/f"batch-{round_no}"
            scenes = None
            compare = False
            if rev:
                try:
                    fresh,logs=restore(runner,rev,work,checkpoint),[]
                except Exception as error:
                    raise RuntimeError("Не удалось подтвердить исходные клипы. Новый ролик не создавался.") from None
            else:
                search_rounds += 1
                if kind == "video":
                    queries, scenes = scene_search(shots, round_no - revised_at,
                                                  [c.scene_role for c in candidates],
                                                  {s["query"] for s in searches if "query" in s})
                    compare = bool(reviews) and len(queries) == 1 and len(reviews[-1]["rejected"]) == 1
                else:
                    queries = retry_stock_queries(route["stock_queries"], round_no)
                try:
                    fresh,logs=acquire_verified(runner.stock,queries,kind,batch,lambda:checkpoint(runner),
                        attempted_hashes,attempted_refs,search_round=round_no,
                        video_limit=count,scenes=scenes,compare=compare,
                        series_id=next((c.series_id for c in candidates if c.series_id), ""))
                except SourceExhausted as exc:
                    fresh,logs=exc.candidates,exc.searches
            searches.extend(logs)
            completed.update(r["provider"] for r in logs if r.get("completed"))
            if review_enabled and scenes:
                by_role = {scene["role"]: query for query, scene in scenes.items()}
                shot_queries.update({c.sha256: by_role[c.scene_role] for c in fresh})
            for c in fresh:
                attempted_hashes.add(c.sha256)
                attempted_refs.extend([c.page_url,c.download_url])
                try:
                    gate_assert(c.license_url and c.author and exact_hash(c.local_path)==c.sha256,
                                "Не подтверждены права или точный исходник")
                    if kind=="video":
                        gate_assert(c.origin_verified is True and not c.ai_generated,"Камерное происхождение не подтверждено")
                    if source_cache is not None:
                        # Gemini смотрит точные отрезки монтажа. Общий лист кадров ему не нужен.
                        validate_video_source(c, source_cache.probe(Path(c.local_path)))
                    else:
                        source_view(c, work)
                    candidates.append(c)
                except Exception as exc:
                    failures.append(str(exc)[:180])
            if kind=="photo" and len(completed)<2:
                continue
            if rev:
                gate_assert([c.sha256 for c in candidates]==[v["sha256"] for v in parent["sources"]],"Не удалось восстановить исходники")
                choices=[(tuple(candidates),None)]
            elif kind == "video":
                if round_no == 2 and not cuts and requested_count is None:
                    # Сокращаем только свободный сценарий после исчерпания поиска.
                    available = {c.scene_role for c in candidates}
                    remaining = [s for s in shots if s["role"] in available]
                    if 2 <= len(remaining) < count:
                        shots = remaining
                        count = len(shots)
                choices = _rank_reels(candidates, shots, seconds, work, prompt, history)
            else:
                choices = ((pair, None) for pair in itertools.combinations(candidates, count))
            if review_enabled:
                ranked = next(choices, None)
                if ranked is not None:
                    choice, _ = ranked
                    checkpoint(runner)
                    matched = [{**s, "query": shot_queries[c.sha256]} for s, c in zip(shots, choice)]
                    reserve = next((c for c in fresh if c in candidates and c not in choice), None) if compare else None
                    try:
                        current = _review_cut(runner.router, prompt, matched, seconds, choice,
                                              reserve, source_cache, reviews)
                    except (OSError, subprocess.SubprocessError, RuntimeError):
                        if not cuts:
                            processing_failed = True
                            break
                    else:
                        cuts.append(current)
                        roles = current.replacement_roles()
                        if roles and count == planned_count:
                            checkpoint(runner)
                            if current.review and current.review["replan"] and repair_plan(runner.router, prompt, route, roles):
                                revised_at = round_no + 1
                                shots = route["scenes"]
                            candidates = [c for c in candidates if c.scene_role not in roles]
                            continue
                elif round_no < 3:
                    continue
                if not cuts:
                    break
                # До следующего варианта доходим только при техническом браке предыдущего.
                cuts.sort(key=lambda cut: review_rank(cut.review) if cut.review else (), reverse=True)
                exports = ((cut.clips, None, cut) for cut in cuts)
            else:
                exports = ((clips, score, None) for clips, score in choices)

            for choice, rank_score, cut in exports:
                if cut is None:
                    key=tuple(sorted(c.sha256 for c in choice))
                    if key in tried:continue
                    if kind=="video" and sum(max(0,c.duration-.12) for c in choice)<seconds:
                        continue
                    if attempts>=limit:break
                    tried.add(key)
                attempts += 1
                checkpoint(runner)
                try:
                    if kind=="photo":
                        size=(1080,1920) if route.get("aspect")=="9:16" else (1080,1350)
                        meta=render_editorial_photo(choice[0].local_path,path,size=size,title=title,
                                                   subtitle=subtitle,brand_line=brand)
                        tech=audit_photo(path,prompt,caption,None,expected_size=size,used_hashes=excluded)
                    else:
                        edit = work / f"edit-{attempts}"
                        if cut is not None:
                            shots = cut.scenes
                        timeline = previous["editorial_timeline"] if rev else None
                        if cut is not None:
                            timeline = cut.timeline
                        style = rev["style"] if rev else {}
                        profile=style.get("profile") if rev else style.get("profile") or ("literary" if len(title)<=20 else "diary")
                        portrait=any(re.search(r"(?i)\b(portrait|face|woman|man|selfie)\b",f"{c.title} {c.tags}") for c in choice)
                        meta=build_video_reel([c.local_path for c in choice],path,edit,
                            title=title,subtitle=subtitle,brand_line=brand,total_seconds=seconds,
                            title_profile=profile,color_look=style.get("grade"),
                            text_position=style.get("y") if rev or not portrait else 62,text_ink=style.get("ink"),
                            edit_plan=None if rev else edit_plan(shots),
                            source_cache=source_cache, locked_timeline=timeline,
                            cache_dir=work / "segments" if len(cuts) > 1 else None,
                            size_factor=style.get("size_factor",1),exposure=style.get("exposure",0))
                        if rev:
                            gate_assert(meta["cut_times"]==previous["cut_times"],"Изменились точки монтажа")
                            meta["parent_draft"]=parent["draft_id"]
                            meta["parent_sha256"]=parent["artifact_sha256"]
                            meta["template_feedback"]=rev["feedback"]
                        if not rev:
                            meta["scenes"] = shots
                            if count < planned_count:
                                meta["planned_clips"] = planned_count
                            review = cut.review if cut else None
                            meta["scene_reviews"] = reviews
                            meta["selected_review"] = review["attempt"] if review else None
                            meta["manual_fallback"] = not review or bool(review["rejected"])
                        meta["selection"]={"method":"locked_revision" if rev else "scene_queries","score":rank_score,
                            "candidate_count":len(candidates),"template":rev["template"] if rev else None,
                            "title":title,"subtitle":subtitle,"brand":brand,
                            "size_factor":style.get("size_factor",1),"exposure":style.get("exposure",0),
                            "ordered_sha256":[c.sha256 for c in choice]}
                        info=probe_video(path)
                        gate_assert((info["width"],info["height"],info["codec"])==(1080,1920,"h264")
                                    and abs(info["duration"]-seconds)<=.25 and meta["clips_used"]==count,
                                    "Неверный формат, длительность или число планов")
                        audio=subprocess.check_output(["ffprobe","-v","error","-select_streams","a",
                            "-show_entries","stream=index","-of","csv=p=0",str(path)],timeout=30)
                        gate_assert(not audio.strip(),"Найден запрещённый аудиопоток")
                        gate_assert(not meta["continuity"]["black_intervals"],"Чёрные кадры")
                        tech=audit_video(path,prompt,caption,None,workdir=edit,used_hashes=excluded)
                    gate_assert(bool(meta.get("title_bbox_pct"))==bool(policy["required"]),
                                "Обязательная типографика не отрисована")
                    gate_assert(tech.passed,"Технический брак: "+"; ".join(tech.issues))
                    gate_assert(path.stat().st_size<=REEL_MAX_BYTES and exact_hash(path)==tech.artifact_sha256,
                                "Лимит Telegram или SHA файла не подтверждён")
                    if kind=="video":
                        try:
                            meta["art_signals"]=_art_signals(path,meta.get("cut_times",[]))
                        except (OSError,subprocess.SubprocessError,ValueError,TypeError):
                            meta["art_signals"]={"measured":False,"flags":[]}
                        meta["history_weights"]=_weights(history)
                    selected=list(choice)
                    break
                except (ReviewUnavailable, TokenBudgetExceeded):
                    raise
                except Exception as exc:
                    processing_failed = True
                    path.unlink(missing_ok=True)
                    failures.append(str(exc)[:180])
            if selected or review_enabled or attempts>=limit:break
        if kind == "video" and not selected:
            raise build_reel_blocker(
                uid, stop_reason="technical" if processing_failed else "search_limit",
                search_rounds=search_rounds, searches=searches, plan_attempts=len(reviews),
                render_attempts=attempts, title_required=policy["required"],
                reason=("Не удалось обработать видео или проверить готовый файл. Попробуйте ещё раз позже"
                        if processing_failed else "Не удалось найти подходящие видео для всех сцен. Уточните сюжет или попробуйте позже"),
            )
        gate_assert(selected is not None,"Не удалось собрать технически пригодный черновик: "+"; ".join(failures[-3:]))
        if kind == "video" and not rev:
            route.update(scenes=shots, stock_queries=[s["query"] for s in shots])
        technical={k:v for k,v in tech.checks.items() if k!="vision_qa"}
        receipt={"mode":"manual_visual_review","status":"pending_owner_review",
                 "delivery_status":"prepared","technical_passed":True,"visual_review":"not_performed",
                 "publication_authorized":False,"artifact_sha256":exact_hash(path),"update_id":uid,
                 "draft_id":draft_id,"kind":kind,"caption":caption,"technical_checks":technical,
                 "editorial_direction":route.get("_nature", ""),
                 "render_meta":meta,"searches":searches,"attempts":attempts,
                 "sources":[{"provider":c.provider,"page_url":c.page_url,"download_url":c.download_url,
                             "license_url":c.license_url,"license_name":c.license_name,"author":c.author,"sha256":c.sha256}
                            for c in selected]}
        receipt_path=REPORTS/f"task-{uid}-{draft_id}.manual-review.json"
        checkpoint(runner)
        dump(receipt_path,receipt)
        git_run("add","-f",str(receipt_path))
        git_run("-c","user.name=sanctuary-bot","-c","user.email=sanctuary-bot@users.noreply.github.com",
                "commit","-m",f"Prepare private manual review {draft_id} [skip ci]")
        git_run("pull","--rebase","--autostash","origin","main")
        git_run("push","origin","HEAD:main")
        return path,meta,selected,searches,receipt_path,git_run("rev-parse","HEAD"),technical
