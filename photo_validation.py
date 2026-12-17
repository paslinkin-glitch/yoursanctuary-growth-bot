"""Owner-triggered production qualification, no queue claims or Telegram sends.

Real models, actual official stocks and the same exact production gates. Reports
are diagnostic artifacts only; a prepared test file is NOT a delivered draft.
"""
from __future__ import annotations
import hashlib,json,logging,time,uuid
from datetime import datetime,timezone
from pathlib import Path
from ai_client import TokenBudgetTracker
from config import BASE_DIR,RUN_LIMITS,env
from media_production import checkpoint,dump,prepare_media,run_cli

log=logging.getLogger("photo_validation")
CASES=(
 ("ad-window","Подготовь рекламное изображение согласно манифесту. Утренний свет у окна, фотография без людей, формат 4:5."),
 ("organic-frost","Подготовь атмосферное изображение согласно манифесту. Иней на ветке, холодный зимний свет, макрофотография."),
 ("ad-woods","Подготовь рекламное изображение согласно манифесту. Лесная тропа и рассеянный свет, без людей."),
 ("organic-coast","Подготовь атмосферное изображение согласно манифесту. Тихое побережье, натуральная вода, без людей."),
 ("ad-home","Подготовь рекламное изображение согласно манифесту. Чашка на столе и мягкий дневной свет, без людей."),
 ("organic-rain","Подготовь атмосферное изображение согласно манифесту. Капли дождя на стекле, без людей."),
 ("ad-road","Подготовь рекламное изображение согласно манифесту. Пустая дорога и далёкий горизонт, формат 9:16."),
 ("organic-mountains","Подготовь атмосферное изображение согласно манифесту. Горный пейзаж в тумане, без людей."),
 ("ad-night","Подготовь рекламное изображение согласно манифесту. Тихий вечерний интерьер с естественным светом лампы."),
 ("organic-river","Подготовь атмосферное изображение согласно манифесту. Река и мягкие отражения, без текста и людей."),
)

def run_photo_series(runner,classify_prompt,directory):
    if env("GITHUB_ACTIONS")!="true" or env("GITHUB_EVENT_NAME")!="workflow_dispatch" or env("GITHUB_REF_NAME")!="main":
        raise RuntimeError("Квалификация только по ручному диагностическому запуску main")
    directory=Path(directory)/("qualification-"+env("GITHUB_RUN_ID","local"))
    directory.mkdir(parents=True,exist_ok=True)
    # A campaign resumes only on the exact same production implementation.
    # An implementation change automatically starts a new qualification series.
    paths=("agent/OPERATOR.md","agent_runner.py","media_production.py","media_pipeline.py","cloud_visual_qa.py","licensed_media.py","stock_media.py","photo_validation.py","agent/quality-gate.mjs","agent/delivery-gate.mjs")
    digest=hashlib.sha256()
    for p in paths:digest.update(p.encode()+b"\0"+(BASE_DIR/p).read_bytes())
    campaign=digest.hexdigest()[:20]
    ledger_dir=BASE_DIR/"reports"/"qualification"/campaign;ledger_dir.mkdir(parents=True,exist_ok=True)
    ledger=ledger_dir/"summary.json"
    prior=json.loads(ledger.read_text(encoding="utf-8")) if ledger.is_file() else {}
    original_tracker=runner.router.tracker
    # Reserve one complete standard production run for actual owner work, do not
    # override the daily limit or exhaust it for diagnosis.
    max_run=min(original_tracker.run_budget,RUN_LIMITS["token_budget"])
    daily_limit=min(original_tracker.daily_budget,RUN_LIMITS["max_daily_tokens"])
    daily_reserve=max_run
    day=datetime.now(timezone.utc).date().isoformat()
    entries=list(prior.get("accepted_entries",[]));results=list(prior.get("results",[]));stop_reason=""
    accepted={r["case"] for r in results if r.get("status")=="prepared_verified"}
    # Resume only from complete, internally consistent real receipts from this
    # exact campaign, not from a remembered number or a mock test.
    if len(entries)!=len(accepted):raise RuntimeError("Неполный журнал квалификации")
    for name in accepted:
        row=next(x for x in reversed(results) if x.get("case")==name and x.get("status")=="prepared_verified")
        evidence=ledger_dir/(name+".quality.json")
        proof=json.loads(evidence.read_text(encoding="utf-8"))
        media=next(x for x in proof["results"] if x["id"]=="media")
        if media.get("artifact_sha256")!=row.get("sha256") or not any(x.get("artifact_sha256")==row.get("sha256") for x in entries):raise RuntimeError("Несовпадение SHA в журнале квалификации")
        run_cli(["agent/quality-gate.mjs",evidence])
    attempted_this_run=0
    summary=directory/"summary.json"
    started=time.monotonic()
    def save():
        payload={"mode":"read_only_production_qualification","campaign":campaign,"target":len(CASES),"passed":len(accepted),"attempted_this_run":attempted_this_run,"results":results,"accepted_entries":entries,"remaining":[x[0] for x in CASES if x[0] not in accepted],"stop_reason":stop_reason,"publications":0,"telegram_sends":0,"delivery_status":"not_tested_in_series","daily_tokens_used":runner.db.get_daily_tokens(day),"reserved_for_real_work":daily_reserve}
        dump(summary,payload);dump(ledger,payload)
    try:
        for index,(name,prompt) in enumerate(CASES,1):
            if name in accepted:continue
            used=runner.db.get_daily_tokens(day)
            available=daily_limit-used-daily_reserve
            if available<12000:
                stop_reason="Недостаточный свободный дневной бюджет для следующего реального теста";break
            if time.monotonic()-started>25*60:
                stop_reason="Ограничение длительности диагностического запуска";break
            if not runner.d1 or runner.d1.fetch_pending_tasks().get("paused")!=0:
                stop_reason="Пауза владельца или недоступно состояние очереди";break
            runner.router.tracker=TokenBudgetTracker(run_budget=min(max_run,available),daily_budget=daily_limit-daily_reserve,daily_used_start=used)
            # No D1 task exists for these diagnostic identifiers; only prepared
            # receipts and actual PNGs in a private workflow artifact.
            ident=int(hashlib.sha256(f"{env('GITHUB_RUN_ID')}:{index}".encode()).hexdigest()[:11],16)
            draft_id=f"d{ident}_{uuid.uuid4().hex[:8]}"
            row={"case":name,"prompt":prompt,"status":"blocked"}
            phase="route"
            try:
                checkpoint(runner)
                route=classify_prompt(prompt,runner.router)
                if route.get("kind")!="photo":raise RuntimeError("Маршрутизация фотографии не подтверждена")
                phase="caption"
                caption,qa=runner.prepare_caption(prompt,route)
                phase="stock_design_qa_prepared_delivery"
                out=directory/name
                result=prepare_media(runner,ident,draft_id,prompt,route,caption,qa,out,validate_only=True,validation_catalog_entries=entries)
                dump(out/"quality.json",result["report"]);(out/"caption.txt").write_text(caption,encoding="utf-8")
                evidence=ledger_dir/(name+".quality.json");dump(evidence,result["report"])
                row.update(status="prepared_verified",score=result["review"]["weighted_score"],sha256=result["entry"]["artifact_sha256"],sources=result["entry"]["source_refs"],stages=result["production_stages"],artifact=Path(result["artifact_path"]).name,run_id=env("GITHUB_RUN_ID"),evidence=str(evidence.relative_to(BASE_DIR)))
                entries.append(result["entry"])
                accepted.add(name)
            except Exception as exc:
                row.update(phase=phase,reason=str(exc)[:500])
                log.warning("QUALIFICATION_BLOCKED case=%s phase=%s reason=%s",name,phase,row["reason"])
            finally:
                row["tokens_used"]=runner.router.tracker.used_tokens
                runner.db.add_daily_tokens(day,row["tokens_used"]);runner.db.checkpoint()
                results.append(row);attempted_this_run+=1;save()
            log.info("QUALIFICATION_CASE case=%s status=%s tokens=%s score=%s",name,row["status"],row["tokens_used"],row.get("score"))
            if row["status"]=="blocked" and any(s in row.get("reason","").lower() for s in ("пауза","недоступна после двух","не ответила после двух","лимит токенов","суточный лимит")):
                stop_reason="Недоступность обязательного сервиса, пауза или исчерпание лимита";break
    finally:
        runner.router.tracker=original_tracker;save()
    passed=len(accepted)
    log.info("QUALIFICATION_RESULT passed=%s attempted=%s target=%s reason=%s",passed,attempted_this_run,len(CASES),stop_reason)
    return 0 if passed==len(CASES) else 2
