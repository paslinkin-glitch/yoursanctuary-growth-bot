"""Private, expiring checkpoints. Only the explicit owner command may load one."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time

from cloud_visual_qa import DESIGN_HASH, MODEL, exact_hash
from config import BASE_DIR
from operator_contract import load_contract
from stock_media import StockCandidate, download_stock_file
from licensed_media import select_license, HOSTS

ROOT=BASE_DIR/"state"/"reel-review"
REPORTS=BASE_DIR/"reports"/"agent"


def requested(prompt):
    match=re.fullmatch(r"\s*продолжи проверку (?:рилс|reels)\s*№?\s*([1-9][0-9]{5,14})[.!]?\s*",prompt,re.I)
    return int(match[1]) if match else None


def write(path,data):
    path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data,ensure_ascii=False),encoding="utf8")
    tmp.replace(path)


def policy():
    return [load_contract().sha256,DESIGN_HASH,MODEL,exact_hash(BASE_DIR/"cloud_visual_qa.py"),
            exact_hash(BASE_DIR/"reel_backup.py"),exact_hash(BASE_DIR/"media_production.py"),
            exact_hash(BASE_DIR/"media_pipeline.py")]


def begin(uid,path,reviewer,context):
    root=ROOT/str(uid)
    root.mkdir(parents=True,exist_ok=True)
    shutil.copyfile(path,root/"review.mp4")
    run=os.environ["GITHUB_RUN_ID"]
    state=dict(context,uid=uid,run=run,sha=exact_hash(path),policy=policy(),created=time.time())
    reviewer.temporal_journal=state.setdefault("journal",{})
    def save():
        manifest=root/"checkpoint.json"
        write(manifest,state)
        write(REPORTS/f"resume-{uid}.json",{"run":run,"digest":exact_hash(manifest),"sha":state["sha"]})
    reviewer.save_progress=save
    save()


def discard(uid):
    shutil.rmtree(ROOT/str(uid),ignore_errors=True)
    (REPORTS/f"resume-{uid}.json").unlink(missing_ok=True)


def restore(old,uid,folder,runner):
    index=REPORTS/f"resume-{old}.json"
    if not index.is_file() or old>=uid or not os.getenv("YS_PRIVATE_REVIEW")=="1":
        raise RuntimeError("Нет доступной контрольной точки для этого номера")
    info=json.loads(index.read_text())
    if info.get("rejected"):raise RuntimeError("В проверенной версии обнаружен дефект. Повторный допуск исключён")
    run=info["run"]
    if not re.fullmatch("[0-9]+",run):raise RuntimeError("Неизвестный запуск")
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(["gh","run","download",run,"-n","reel-review-"+run,"-D",tmp],
                       check=True,capture_output=True,timeout=90)
        root=Path(tmp)/str(old)
        manifest=root/"checkpoint.json"
        if exact_hash(manifest)!=info["digest"]:raise RuntimeError("Изменён журнал проверки")
        state=json.loads(manifest.read_text())
        if (state.get("route",{}).get("kind")!="video" or state["uid"]!=old or state["run"]!=run or state["policy"]!=policy() or
            not 0<=time.time()-state["created"]<3*86400 or
            exact_hash(root/"review.mp4")!=state["sha"] or state["sha"]!=info["sha"]):
            raise RuntimeError("Изменился экспорт, регламент или истёк срок хранения")
        if any(x["artifact_sha256"]==state["sha"] for x in json.loads((BASE_DIR/"agent/material-catalog.json").read_text())["entries"]):
            raise RuntimeError("Этот файл уже принят. Повтор исключён")
        folder.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(root/"review.mp4",folder/"review.mp4")
    state["restored"]=str(folder/"review.mp4")
    return state


def revalidate(state,runner,work,excluded,checkpoint):
    clips=[StockCandidate(**row) for row in state["candidates"]]
    for i in state["selected"]:
        checkpoint(runner)
        c=clips[i]
        if (c.kind!="video" or c.origin_verified is not True or c.sha256 in excluded or
            c.license_url!=select_license(c,runner.stock.session)):
            raise RuntimeError("Не подтверждены права или уникальность клипа")
        p,sha,_=download_stock_file(c.download_url,"video",work,"check-"+str(i),
            session=runner.stock.session,allowed_hosts=HOSTS[c.provider])
        if sha!=c.sha256 or exact_hash(p)!=sha:raise RuntimeError("Изменился исходный клип")
        c.local_path=str(p)
    return clips
