"""Owner-authorized technical-only private drafts. No visual verdict or publication."""
from __future__ import annotations

import itertools
import json
import re
import subprocess
import tempfile
from pathlib import Path

from config import BASE_DIR, env
from ai_client import TokenBudgetExceeded
from licensed_media import acquire_verified, SourceExhausted
from media_pipeline import build_video_reel, render_editorial_photo, probe_video
from media_production import (CAT, REPORTS, checkpoint, dump, gate_assert, git_run,
    run_cli, forbidden_capture_request, resolve_photo_typography, resolve_video_typography,
    source_view, retry_stock_queries)
from cloud_visual_qa import exact_hash
from operator_contract import text_gate_passed
from qa_gate import audit_photo, audit_video
from reel_control import shot_count
from stock_media import OWNER_REJECTED_SHA256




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

def _rank_reels(candidates, count, queries, seconds, work, prompt, history=(), *, reviews=None, curator=None):
    """Bounded ranking using stock labels and existing 9:16 samples, never a visual verdict."""
    if len(candidates) < count:
        return
    from PIL import Image, ImageStat
    def words(value):
        return set(re.findall(r"[a-zа-яё]{3,}", str(value).lower())) - {
            "the","and","with","slow","motion","video","beautiful","calm","quiet","atmosphere"}
    weights = _weights(history)
    topics = [words(q) for q in queries]
    # A failed sequence is not a per-clip verdict. Prefer alternatives to
    # recurring clips without blacklisting any shot on a group decision.
    from licensed_media import scene_matches
    from stock_media import stock_group_keys
    anchor = next((c for c in candidates if curator and c.sha256==curator.anchor_sha),None)
    anchor_keys = stock_group_keys(anchor) if anchor else set()
    from collections import Counter
    repeats = Counter(sha for r in (reviews or ()) if r["stage"]=="sources" and not r["pass"]
                      for sha in r["sha256"])
    chroma = []
    contrasts = []
    mist = reviews is not None and re.search(r"(?i)туман|дымк|\b(?:fog|mist)(?:gy|y)?\b",prompt)
    nature = words("sea ocean forest mountain mountains hills lake sunrise sunset field meadow sky beach landscape coast valley horizon woodland waterfall path river")
    detail = words("hand hands curtain curtains window coffee book cup closeup macro droplets detail ripples")
    portrait = words("portrait face selfie woman man girl boy model people iphone smartphone")
    requested_person = bool(re.search(r"человек|женщин|мужчин|портрет|лицо|люди|телефон|смартфон|person|portrait", prompt, re.I))
    rows = []
    for c in candidates:
        tags = words(f"{c.title} {c.tags} {c.page_url.split('/')[-1]}")
        levels = []
        pixels = []
        colors = []
        contrast = []
        haze_scores = []
        for index in (1, 2, 3):
            frame = work / f"source-{c.sha256[:10]}-{index}.jpg"
            if frame.is_file():
                with Image.open(frame) as im:
                    sample = im.convert("L").resize((36,64))
                    if reviews is not None:
                        stats = ImageStat.Stat(im.resize((36,64)).convert("YCbCr"))
                        colors.append(stats.mean[1:])
                        contrast.append(stats.stddev[0])
                        if mist:
                            # Diffuse light and muted colors are useful hints for mist.
                            # Never treat these measurements as a visual approval.
                            saturation = sum(abs(v-128)+sd for v,sd in zip(stats.mean[1:],stats.stddev[1:]))
                            haze_scores.append(max(-15,min(10,(40-stats.stddev[0])*.24+(14-saturation)*.65)))
                    pixels.append(sample.tobytes())
                    levels.append(ImageStat.Stat(sample).mean[0])
        chroma.append(colors)
        contrasts.append(contrast)
        match = [min(3,len(tags & q)) for q in topics]
        base = 3 * max(match,default=0) - 4 * repeats[c.sha256]
        if reviews is not None:
            base += 2 * scene_matches(c,queries[:5])
        if anchor and c is not anchor:
            # Metadata is only a preference AFTER Astra compatibility passes.
            keys=anchor_keys & stock_group_keys(c)
            base += 6 if any(k[1]=="collection" for k in keys) else (3 if keys else 0)
            scores=curator.scores(c.sha256)
            if scores:
                base+=3*(scores["score"]-7)+2*(min(scores[k] for k in ("temperature","brightness_contrast","saturation","style"))-7)
        if mist:
            if haze_scores:
                base += sum(haze_scores)/len(haze_scores)
            original = words(f"{c.title} {c.page_url}")
            fog_words = {"mist","misty","fog","foggy","haze","hazy"}
            if original & fog_words:
                base += 12
            if re.search(r"(?i)озер|озёр|\blake\b", prompt):
                # Prefer real provider descriptions containing both scene anchors.
                if original & {"lake","lakeside","lakeshore","water","pond","reflections","reflection"}:
                    base += 18 if original & fog_words else 7
                else:
                    base -= 24
                if original & {"waterfall","waves","surf","ocean","sea","tropical","turquoise"}:
                    base -= 15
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
                if j in seq:
                    continue
                if anchor and pos==count-1 and not any(candidates[k] is anchor for k in seq) and candidates[j] is not anchor:
                    continue
                value = score + base
                if match:
                    value += 2 * match[round(pos*(len(match)-1)/(count-1))]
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
                    if chroma[seq[-1]] and chroma[j]:
                        # Average chrominance near the cut, independent of luma.
                        delta = sum(abs(a-b) for a,b in zip(chroma[seq[-1]][-1],chroma[j][0]))
                        value -= min(24, delta * .65)
                        value -= min(15,abs(contrasts[seq[-1]][-1]-contrasts[j][0])*.4)
                    value += min(3, len(tags & previous))
                    if light and levels:
                        value -= abs(light[-1]-levels[0])/30 * (1 + .4*weights["light_jump"])
                pool.append((value,seq+(j,)))
        beam = sorted(pool,key=lambda item:-item[0])[:64]
    # Preserve a duration-feasible fallback if the top sequences are too short.
    longest = tuple(sorted(range(len(candidates)),key=lambda j:(candidates[j] is not anchor,-candidates[j].duration))[:count])
    if not any(set(seq)==set(longest) for _,seq in beam):
        beam.append((None,longest))
    for score, seq in beam:
        clips = tuple(candidates[j] for j in seq)
        if (not curator or curator.approves(clips)) and sum(max(0,c.duration-.12) for c in clips) >= seconds:
            yield clips, round(score,2) if score is not None else None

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
    hybrid=kind=="video" and env("YS_ASTRA_REELS")=="1"
    curate=hybrid and not rev
    from reel_edits import choose,plan,restore
    gate_assert(kind in {"photo","video"},"Недопустимый тип медиа")
    if kind=="video":
        gate_assert(not re.search(r"(?i)(добавь музыку|с музыкой|озвучь|добавь звук)",prompt),
                    "Добавленное аудио запрещено")
        m=re.search(r"(?i)(\d+)\s*(?:секунд|сек\b|с\b)",prompt)
        seconds=int(m[1]) if m else 10
        count=shot_count(prompt) or 2
        gate_assert(8<=seconds<=18 and 2<=count<=8,"Допустимо 8–18 секунд и 2–8 планов")
        if rev:
            parent=rev["parent"]
            previous=parent["render_meta"]
            seconds=previous["duration"]
            count=len(parent["sources"])
            title,subtitle=rev["title"],rev["subtitle"]
            policy={"required":bool(title or subtitle or rev["brand"])}
            card={"id":rev["template"],"style":rev["style"]}
        else:
            card=route.get("_card") or choose(prompt,route,REPORTS)
            if not m:seconds=12
            if not shot_count(prompt):count=max(3 if curate else 2,min(4 if curate else 8,len(card.get("beats",[]))))
            if curate:
                gate_assert(3<=count<=4,"Кураторский режим новых Reels: 3–4 плана")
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
    selected=None
    art_reviews=[]
    selection_attempts=0
    used_queries=[]
    with tempfile.TemporaryDirectory(prefix="ys-manual-preview-") as tmp:
        work=Path(tmp)
        if curate:
            from astra_reels import CollectionCurator, CURATION_TARGET, CURATION_LIMIT
            curator=CollectionCurator(runner.router,work,prompt,card,lambda:checkpoint(runner))
        else:
            curator=None
        for round_no in range(1 if rev else 3):
            checkpoint(runner)
            batch=work/f"batch-{round_no}"
            if rev:
                try:
                    fresh,logs=restore(runner,rev,work,checkpoint),[]
                except Exception as error:
                    raise RuntimeError("Не удалось подтвердить исходные клипы. Новый ролик не создавался.") from None
            else:
                if curate and len(candidates)>=CURATION_LIMIT:
                    break
                if hybrid:
                    from astra_reels import stock_round
                    queries=stock_round(runner.router,prompt,route,round_no,used_queries)
                    if not queries and not curate:
                        break
                    used_queries.extend(queries)
                else:
                    queries=retry_stock_queries(route["stock_queries"],round_no)
                try:
                    options={"search_round":round_no,"video_limit":min(8,max(5,count))}
                    if curate:
                        target=CURATION_TARGET if not round_no else CURATION_LIMIT
                        options.update(video_limit=min(CURATION_LIMIT-len(candidates),max(1,target-len(candidates))),
                                       curate=True, preferred_sources=candidates)
                    fresh,logs=(acquire_verified(runner.stock,queries,
                        kind,batch,lambda:checkpoint(runner),attempted_hashes,attempted_refs,**options) if queries else ([],[]))
                except SourceExhausted as exc:
                    fresh,logs=exc.candidates,exc.searches
            searches.extend(logs)
            completed.update(r["provider"] for r in logs if r.get("completed"))
            start=len(candidates)
            for c in fresh:
                attempted_hashes.add(c.sha256)
                attempted_refs.extend([c.page_url,c.download_url])
                try:
                    gate_assert(c.license_url and c.author and exact_hash(c.local_path)==c.sha256,
                                "Не подтверждены права или точный исходник")
                    if kind=="video":
                        gate_assert(c.origin_verified is True and not c.ai_generated,"Камерное происхождение не подтверждено")
                    source_view(c,work)  # only real decoding/metrics; no inference
                    if hybrid and not rev:
                        from stock_media import portrait_clip
                        gate_assert(portrait_clip(c.width,c.height,c.duration),"Нужен вертикальный клип от 3 секунд")
                    if not curate or (len(candidates)<CURATION_LIMIT and not any(old.sha256==c.sha256 for old in candidates)):
                        candidates.append(c)
                except Exception as exc:
                    failures.append(str(exc)[:180])
            if kind=="photo" and len(completed)<2:
                continue
            topics=route["stock_queries"]
            new_hashes=set()
            if hybrid and not rev:
                new_hashes={c.sha256 for c in candidates[start:]}
                print("STOCK_STAGE",round_no+1,queries,"verified",len(new_hashes),flush=True)
                if not new_hashes and (not curate or round_no<2 or curator.anchor_sha):
                    continue
                topics=used_queries
            eligible=candidates
            previously_curated=bool(curator and curator.anchor_sha)
            if curator:
                if len(candidates)<CURATION_TARGET and round_no<2:
                    continue
                eligible=curator.curate(candidates,count)
                print("CURATION_STAGE",round_no+1,"candidates",len(candidates),"anchor",curator.anchor_sha,
                      "individual_approved",sum(r["pass"] for r in curator.individual.values()),
                      "compatible",len(eligible),
                      "scores",[(r["sha256"][:12],r["score"],r["pass"]) for r in curator.evidence()["comparisons"]],flush=True)
                if len(eligible)<count:
                    failures.append(f"Astra: индивидуально пригодно {sum(r['pass'] for r in curator.individual.values())}, совместимо с эталоном {len(eligible)} из {len(candidates)}; требуется {count}")
                    continue
            choices = (_rank_reels(eligible,count,topics,seconds,work,prompt,history,reviews=art_reviews if hybrid else None,curator=curator)
                       if kind=="video" else ((pair,None) for pair in itertools.combinations(candidates,count)))
            if rev:
                gate_assert([c.sha256 for c in candidates]==[v["sha256"] for v in parent["sources"]],"Не удалось восстановить исходники")
                choices=[(tuple(candidates),None)]
            elif not curate and kind=="video" and round_no==2 and not shot_count(prompt) and 2<=len(candidates)<count:
                count=len(candidates)
                choices=_rank_reels(candidates,count,topics,seconds,work,prompt,history,reviews=art_reviews if hybrid else None)
            round_reviews=0
            for choice,rank_score in choices:
                key=tuple(sorted(c.sha256 for c in choice))
                if key in tried or (not curate and new_hashes and new_hashes.isdisjoint(key)):continue
                if curator and not curator.approves(choice):continue
                if previously_curated and new_hashes.intersection(c.sha256 for c in eligible) and new_hashes.isdisjoint(key):continue
                if kind=="video" and sum(max(0,c.duration-.12) for c in choice)<seconds:
                    continue
                if attempts>=limit:break
                tried.add(key)
                checkpoint(runner)
                if hybrid:
                    if selection_attempts>=4 or round_reviews>=2: break
                    from astra_reels import sources
                    selection_attempts+=1; round_reviews+=1
                    source_review=sources(runner.router,choice,work,prompt,card)
                    art_reviews.append({"stage":"sources","attempt":selection_attempts,"sha256":[c.sha256 for c in choice],**source_review})
                    if curate:
                        print("CURATION_GROUP",selection_attempts,[c.sha256[:12] for c in choice],source_review["pass"],source_review["observation"][:300],flush=True)
                    if not source_review["pass"]:
                        failures.append("Astra отклонила план: "+source_review["observation"])
                        continue
                attempts+=1
                try:
                    if kind=="photo":
                        size=(1080,1920) if route.get("aspect")=="9:16" else (1080,1350)
                        meta=render_editorial_photo(choice[0].local_path,path,size=size,title=title,
                                                   subtitle=subtitle,brand_line=brand)
                        tech=audit_photo(path,prompt,caption,None,expected_size=size,used_hashes=excluded)
                    else:
                        edit=work/f"edit-{attempts}"
                        style=card.get("style") or {}
                        profile=style.get("profile") if rev else style.get("profile") or ("literary" if len(title)<=20 else "diary")
                        portrait=any(re.search(r"(?i)\b(portrait|face|woman|man|selfie)\b",f"{c.title} {c.tags}") for c in choice)
                        meta=build_video_reel([c.local_path for c in choice],path,edit,
                            title=title,subtitle=subtitle,brand_line=brand,total_seconds=seconds,
                            title_profile=profile,color_look=style.get("grade"),
                            text_position=style.get("y") if rev or not portrait or "y" in card.get("learned",{}) else 62,text_ink=style.get("ink"),
                            edit_plan=None if rev else plan(card,count),
                            locked_timeline=previous["editorial_timeline"] if rev else None,
                            size_factor=style.get("size_factor",1),exposure=style.get("exposure",0),
                            match_exposure=previous.get("style_recipe",{}).get("match_exposure",True) if rev else not curate)
                        if rev:
                            gate_assert(meta["cut_times"]==previous["cut_times"],"Изменились точки монтажа")
                            meta["parent_draft"]=parent["draft_id"]
                            meta["parent_sha256"]=parent["artifact_sha256"]
                            meta["template_feedback"]=rev["feedback"]
                        meta["template_preferences"]=card.get("learned",{})
                        meta["selection"]={"method":"locked_revision" if rev else ("astra_collection_curator" if curate else "template_and_sample_luma"),"score":rank_score,
                            "candidate_count":len(candidates),"template":card.get("id"),"title":title,"subtitle":subtitle,"brand":brand,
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
                    gate_assert(path.stat().st_size<=19_000_000 and exact_hash(path)==tech.artifact_sha256,
                                "Лимит Telegram или SHA файла не подтверждён")
                    if kind=="video":
                        try:
                            meta["art_signals"]=_art_signals(path,meta.get("cut_times",[]))
                        except (OSError,subprocess.SubprocessError,ValueError,TypeError):
                            meta["art_signals"]={"measured":False,"flags":[]}
                        meta["history_weights"]=_weights(history)
                        if curate:
                            gate_assert(meta["art_signals"]["measured"] and "light_jump" not in meta["art_signals"]["flags"],
                                        "Резкий перепад яркости на стыке: коллекция не прошла контроль")
                    if hybrid:
                        checkpoint(runner)
                        from astra_reels import final
                        final_review=final(runner.router,path,work,prompt,meta)
                        art_reviews.append({"stage":"final","attempt":attempts,"sha256":exact_hash(path),**final_review})
                        gate_assert(final_review["pass"],"Astra отклонила экспорт: "+final_review["observation"])
                    selected=list(choice)
                    break
                except TokenBudgetExceeded:
                    path.unlink(missing_ok=True)
                    raise
                except Exception as exc:
                    path.unlink(missing_ok=True)
                    failures.append(str(exc)[:180])
            if selected or attempts>=limit or (hybrid and selection_attempts>=4):break
        gate_assert(selected is not None,"Не удалось собрать технически пригодный черновик: "+"; ".join(failures[-3:]))
        technical={k:v for k,v in tech.checks.items() if k!="vision_qa"}
        receipt={"mode":"manual_visual_review","status":"pending_owner_review",
                 "delivery_status":"prepared","technical_passed":True,"visual_review":"astra_sampled_frames_passed" if hybrid else "not_performed",
                 "astra_reviews":art_reviews,"api_cost":runner.router.tracker.summary(),
                 **({"curation":curator.evidence()} if curator else {}),
                 "publication_authorized":False,"artifact_sha256":exact_hash(path),"update_id":uid,
                 "draft_id":draft_id,"kind":kind,"caption":caption,"technical_checks":technical,
                 "editorial_direction":route.get("_nature", ""),
                 "render_meta":meta,"searches":searches,"attempts":attempts,
                 "sources":[{"provider":c.provider,"page_url":c.page_url,"download_url":c.download_url,
                             "license_url":c.license_url,"license_name":c.license_name,"author":c.author,"sha256":c.sha256,
                             **({"author_id":getattr(c,"author_id",""),"collection_id":getattr(c,"collection_id","")} if curate else {})}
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

