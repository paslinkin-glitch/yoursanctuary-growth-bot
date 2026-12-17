"""One owner-requested real qualification run. No public publishing or queue claims."""
import hashlib, json, logging, re, time
from datetime import datetime, timezone
from pathlib import Path
from config import BASE_DIR, env
from agent_execution import analytics_report, reel_signal_context, remember_postzen_reels
from media_production import checkpoint, dump, prepare_media, run_cli
from cloud_visual_qa import exact_hash

log=logging.getLogger("agent_qualification")
CASES=(
    ("reels","Подготовь атмосферный Reels 8 секунд: выразительное движение в начале, из повседневного утреннего света переход к естественному спокойному природному пространству. Только реальные лицензированные видеозаписи, без музыки, звука, интерфейса и без текста. Не публикуй."),
    ("photo","Подготовь рекламное изображение 4:5: вечерний свет и открытый горизонт, без людей. Обязательная редакционная типографика и название бренда. Не публикуй."),
    ("text","Напиши короткий авторский атмосферный пост для Telegram о смене повседневной обстановки на открытое природное пространство. Не публикуй."),
)

def run_qualification(runner,classify_prompt,directory):
    if env("GITHUB_ACTIONS")!="true" or env("GITHUB_REF_NAME")!="main" or env("GITHUB_EVENT_NAME") not in {"push","workflow_dispatch"}:
        raise RuntimeError("Квалификация только по подтверждённому событию main")
    if env("GITHUB_RUN_ATTEMPT","1")!="1":
        log.warning("QUALIFICATION_NO_REPEAT");return 2
    modules=["reels","analytics","photo","text"]
    request_id="run-"+env("GITHUB_RUN_ID","unknown")
    cap=None
    if env("GITHUB_EVENT_NAME")=="push":
        req=json.loads((BASE_DIR/"agent"/"qualification-request.json").read_text(encoding="utf-8"))
        request_id=str(req.get("request_id",""))
        modules=req.get("modules",modules)
        cap=req.get("max_test_tokens")
        if cap is not None and (type(cap) is not int or not 12000<=cap<=35000):
            raise RuntimeError("Некорректное ограничение тестового бюджета")
        if modules not in (["reels","analytics","photo","text"],["reels","analytics"],["reels"],["analytics"]):
            raise RuntimeError("Некорректный объём квалификации")
        expiry=datetime.fromisoformat(str(req.get("expires_at","")).replace("Z","+00:00"))
        if (not re.fullmatch(r"qualification-[0-9a-z-]{8,64}",request_id) or
                req.get("allow_private_delivery") is not True or req.get("allow_publication") is not False or
                expiry<=datetime.now(timezone.utc)):
            raise RuntimeError("Разовое разрешение на квалификацию отсутствует или истекло")
    # Dedicated temporary namespace; not a real Telegram task ID or catalog entry.
    directory=Path(directory)/("qualification-"+env("GITHUB_RUN_ID","unknown"))
    directory.mkdir(parents=True,exist_ok=True)
    summary=directory/"summary.json"
    persisted=BASE_DIR/"reports"/"qualification"/(request_id+".json")
    if persisted.exists():raise RuntimeError("Испытание уже зафиксировано; повтор внешних эффектов запрещён")
    budget=runner.router.tracker
    if cap is not None:
        budget.run_budget=min(budget.run_budget,cap,max(0,budget.remaining_daily_tokens()-30000))
    day=datetime.now(timezone.utc).date().isoformat()
    rows=[];entries=[];sent=[]
    def save():
        out={"mode":"actual_module_qualification","request_id":request_id,"run_id":env("GITHUB_RUN_ID"),
             "scope":modules,"results":rows,"tokens_used":budget.used_tokens,"token_budget":budget.run_budget,
             "daily_tokens_before":budget.daily_used_start,"publications":0,"queue_claims":0,
             "private_delivery":sent}
        dump(summary,out);dump(persisted,out)
    def begin():
        checkpoint(runner)
        # Retain a whole normal run in the daily pool; no diagnosis is a reason to exceed owner limits.
        if budget.remaining_daily_tokens()<30000:raise RuntimeError("Требуется сохранить суточный резерв для обычного поручения")
    def run_media(name,prompt,index):
        before=budget.used_tokens
        row={"module":name,"status":"blocked","phase":"route"}
        try:
            begin()
            if budget.remaining_run_tokens()<(12000 if name=="reels" else 10000):raise RuntimeError("Недостаточно остатка общего бюджета для полноценного медиамодуля")
            route=classify_prompt(prompt,runner.router)
            wanted="video" if name=="reels" else "photo"
            if route.get("kind")!=wanted:raise RuntimeError("Маршрутизация не соответствует проверяемому модулю")
            row.update(phase="caption")
            caption,qa=runner.prepare_caption(prompt,route)
            row.update(phase="stock_scenario_edit_typography_qa")
            uid=int(hashlib.sha256((env("GITHUB_RUN_ID")+":"+str(index)).encode()).hexdigest()[:11],16)
            outdir=directory/name
            result=prepare_media(runner,uid,f"q{uid}_{name}",prompt,route,caption,qa,outdir,validate_only=True,validation_catalog_entries=entries)
            path=Path(result["artifact_path"]);sha=exact_hash(path)
            if sha!=result["entry"]["artifact_sha256"]:raise RuntimeError("Точный файл изменился")
            dump(outdir/"quality.json",result["report"])
            (outdir/"caption.txt").write_text(caption,encoding="utf-8")
            entries.append(result["entry"])
            row.update(status="prepared_verified",phase="delivery",score=result["review"]["weighted_score"],
                       sha256=sha,sources=result["entry"]["source_refs"],stages=result["production_stages"],
                       artifact=str(path.relative_to(directory)),evidence=str((outdir/"quality.json").relative_to(directory)))
            # Single exact private delivery from the actual agent, only after all gates.
            if not runner.d1 or runner.d1.pause_state().get("paused")!=0:raise RuntimeError("Пауза владельца или состояние неизвестно")
            if not runner.telegram:raise RuntimeError("Нет доступа к проверенной приватной доставке")
            proof=runner.telegram.send_exact_private_document(path,sha,caption)
            sent.append({k:proof[k] for k in ("message_id","sha256","verified_bytes","private_chat_verified")})
            r=result["report"];r["delivery_status"]="verified";r["delivery_proof"]=sent[-1]
            dump(outdir/"quality.json",r)
            row.update(status="delivered_verified",phase="complete",message_id=proof["message_id"])
        except Exception as exc:
            row.update(reason=str(exc)[:500])
            if row["phase"]=="delivery":row["status"]="delivery_unconfirmed"
        finally:
            row["tokens_used"]=budget.used_tokens-before
            rows.append(row);save()
            log.info("QUALIFICATION_MODULE %s %s tokens=%s",name,row["status"],row["tokens_used"])
    save()
    try:
        # Reels first; analytics and publication readiness are separate,
        # zero-language-token checks even if media production has exhausted its budget.
        if "reels" in modules:run_media(*CASES[0],1)
        if "analytics" in modules:
            analytics={"module":"analytics","status":"blocked"}
            try:
                if not runner.d1 or runner.d1.pause_state().get("paused")!=0:raise RuntimeError("Пауза владельца или состояние неизвестно")
                actual=analytics_report("Покажи фактические показатели Reels PostZen" if modules==["analytics"] else "Проанализируй реальные Reels PostZen и Яндекс Метрику за 7 и 30 дней")
                dump(directory/"analytics.json",actual["reports"])
                analytics.update(status="verified" if actual["complete"] else "partial_verified" if actual["verified_sources"] else "blocked",
                                 verified_sources=actual["verified_sources"],summary=actual["text"])
                if "postzen" in actual["reports"]:
                    proof=remember_postzen_reels(actual["reports"]["postzen"])
                    analytics["ledger"]=proof
                    if proof["status"]!="verified":analytics["status"]="partial_verified" if actual["verified_sources"] else "blocked"
            except Exception as exc:analytics["reason"]=str(exc)[:500]
            rows.append(analytics);save()
        if "photo" in modules:
            run_media(*CASES[1],2)
            before=budget.used_tokens
            row={"module":"text","status":"blocked"}
            try:
                begin()
                if budget.remaining_run_tokens()<3500:raise RuntimeError("Недостаточно бюджета для автора и независимой проверки текста")
                route=classify_prompt(CASES[2][1],runner.router)
                if route.get("kind")!="text":raise RuntimeError("Маршрутизация текста не подтверждена")
                caption,qa=runner.prepare_caption(CASES[2][1],route)
                (directory/"text.txt").write_text(caption,encoding="utf-8")
                dump(directory/"text-quality.json",qa.checks)
                row["status"]="prepared_verified"
            except Exception as exc:row["reason"]=str(exc)[:500]
            row["tokens_used"]=budget.used_tokens-before
            rows.append(row)
        rows.append({"module":"publication","status":"not_executed","reason":"Без разрешения на конкретный материал ничего не публикуется; write-маршрут PostZen не подтверждён."})
        rows.append({"module":"external_trends","status":"unverified","signals":reel_signal_context(),
                     "reason":"Нет фактической авторизованной внешней ленты трендов; собственные наблюдения не подтверждают рыночный тренд."})
    finally:
        # Shared total for the full diagnostic, no artificial per-case reset.
        runner.db.add_daily_tokens(day,budget.used_tokens);runner.db.checkpoint();save()
    complete=all(r["status"] in {"delivered_verified","prepared_verified","verified"} for r in rows if len(modules)==4 or r["module"] in modules) and all(any(r["module"]==m for r in rows) for m in modules)
    log.info("QUALIFICATION_RESULT %s",json.dumps({"results":[(r["module"],r["status"]) for r in rows],"tokens":budget.used_tokens}))
    return 0 if complete else 2
