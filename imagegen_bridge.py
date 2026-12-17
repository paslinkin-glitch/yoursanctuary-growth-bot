"""Private, event-triggered ChatGPT ImageGen handoff. No external generator API.
The active job waits only for its own immutable request, not for the task queue.
"""
from __future__ import annotations
import hashlib, json, os, re, subprocess, time, tempfile
from pathlib import Path
from PIL import Image
from config import BASE_DIR
from stock_media import StockCandidate

REPO = "paslinkin-glitch/yoursanctuary-growth-bot"
ROOT = "agent/imagegen"
def _cmd(*args, cwd=BASE_DIR, timeout=60):
    p=subprocess.run(args,cwd=cwd,text=True,capture_output=True,timeout=timeout)
    if p.returncode: raise RuntimeError("ImageGen handoff command failed: "+args[0]+" "+str(args[1])[:60])
    return p.stdout.strip()
def _git(*args,**kw):return _cmd("git",*args,**kw)
def _gh(*args):return _cmd("gh",*args,"--repo",REPO)
def _sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def validate_and_materialize(result,request_blob_sha,request,work,head):
    """Do not trust file paths supplied by the outside producer; use two fixed paths."""
    if result.get("schema")!=1 or result.get("task_ref")!=request["task_ref"] or result.get("draft_id")!=request["draft_id"] or result.get("request_blob_sha")!=request_blob_sha or result.get("generator")!="chatgpt_imagegen":
        raise RuntimeError("ImageGen: ответ не соответствует точному поручению")
    images=result.get("images")
    if not isinstance(images,list) or len(images)!=2:raise RuntimeError("ImageGen: требуется два разных исходника")
    candidates=[]
    for i,row in enumerate(images,1):
        name=f"source-{i}.bin"
        if row.get("path")!=name or not re.fullmatch(r"[0-9a-f]{40}",str(row.get("blob_sha"))):raise RuntimeError("ImageGen: неверное описание файла")
        # Git show is binary-safe; no arbitrary path or shell interpretation.
        dst=Path(work)/name
        with dst.open("wb") as out:
            subprocess.run(["git","show",f"{head}:{ROOT}/{name}"],cwd=BASE_DIR,stdout=out,stderr=subprocess.PIPE,check=True,timeout=60)
        if not 0<dst.stat().st_size<=18_000_000:raise RuntimeError("ImageGen: неверный размер исходника")
        raw=dst.read_bytes()
        blob=hashlib.sha1(b"blob "+str(len(raw)).encode()+b"\0"+raw).hexdigest()
        if blob!=row["blob_sha"]:raise RuntimeError("ImageGen: SHA Git исходника не совпал")
        original_sha256=_sha(dst)
        with Image.open(dst) as im:
            im.load()
            if im.format not in {"PNG","JPEG","WEBP"} or min(im.size)<700:raise RuntimeError("ImageGen: оригинал не является полноразмерным изображением")
            w,h=im.size
        src=f"https://github.com/{REPO}/blob/{head}/{ROOT}/{name}"
        candidates.append(StockCandidate("chatgpt_imagegen","photo",f"ImageGen original {i}",src,src,"generated original","ChatGPT ImageGen",width=w,height=h,local_path=str(dst),sha256=original_sha256,bytes_size=dst.stat().st_size,origin_verified=True))
    if len({c.sha256 for c in candidates})!=2:raise RuntimeError("ImageGen: одинаковые исходники")
    return candidates

def request_imagegen(uid,draft_id,brief,aspect,authorization,work,checkpoint):
    if os.getenv("YS_IMAGEGEN_BRIDGE_ENABLED")!="1" or os.getenv("GITHUB_ACTIONS")!="true" or os.getenv("GITHUB_REF_NAME")!="main" or os.getenv("GITHUB_REPOSITORY")!=REPO:
        raise RuntimeError("ChatGPT ImageGen: подтверждённый маршрут пока не активирован")
    if not re.fullmatch(r"\d+",str(uid)) or not re.fullmatch(r"d\d+_[0-9a-f]{8}",draft_id) or not draft_id.startswith(f"d{uid}_"):
        raise RuntimeError("ImageGen: неверный идентификатор поручения")
    checkpoint()
    branch=f"ys-imagegen/{draft_id}"
    req={"schema":1,"task_ref":str(uid),"draft_id":draft_id,"workflow_run_id":os.environ["GITHUB_RUN_ID"],"brief":brief,"aspect":aspect,"authorization":authorization,"candidate_count":2}
    # A dedicated temporary worktree never modifies the checkout used by the main delivery pipeline.
    pr=None
    with tempfile.TemporaryDirectory(prefix="ys-imagegen-request-") as td:
        wt=Path(td)/"branch"
        _git("worktree","add","-b",branch,str(wt),"HEAD")
        try:
            folder=wt/ROOT
            folder.mkdir(parents=True,exist_ok=True)
            f=folder/"request.json";f.write_text(json.dumps(req,ensure_ascii=False,sort_keys=True,indent=2)+"\n",encoding="utf-8")
            _git("add","--force",str(f),cwd=wt)
            _git("-c","user.name=sanctuary-bot","-c","user.email=sanctuary-bot@users.noreply.github.com","commit","-m",f"ImageGen request {draft_id}",cwd=wt)
            orig=_git("rev-parse","HEAD",cwd=wt)
            request_blob_sha=_git("rev-parse",f"{orig}:{ROOT}/request.json",cwd=wt)
            _git("push","origin",f"HEAD:refs/heads/{branch}",cwd=wt)
            pr_url=_gh("pr","create","--base","main","--head",branch,"--title",f"YS-IMAGEGEN REQUEST {uid}","--body","Automatic private image-source request. Never merge; no publication.")
            pr=pr_url.rsplit("/",1)[-1]
            if not re.fullmatch(r"\d+",pr):raise RuntimeError("ImageGen: не подтверждён номер внутреннего запроса")
            # Bounded wait for this one already running task, not periodic monitoring.
            deadline=time.monotonic()+720
            while time.monotonic()<deadline:
                checkpoint()
                state=json.loads(_gh("pr","view",pr,"--json","state,headRefOid,headRefName"))
                if state.get("state")!="OPEN" or state.get("headRefName")!=branch:raise RuntimeError("ImageGen: запрос закрыт или ветка изменилась")
                head=state.get("headRefOid","")
                if head!=orig and re.fullmatch(r"[0-9a-f]{40}",head):
                    _git("fetch","--no-tags","origin",f"refs/heads/{branch}")
                    if _git("rev-parse","FETCH_HEAD")!=head:raise RuntimeError("ImageGen: изменился ответ")
                    if _git("rev-parse",f"{head}:{ROOT}/request.json")!=_git("rev-parse",f"{orig}:{ROOT}/request.json"):raise RuntimeError("ImageGen: изменился запрос")
                    if _git("merge-base",orig,head)!=orig:raise RuntimeError("ImageGen: ответ не наследует запрос")
                    modified=_git("diff","--name-only",orig,head).splitlines()
                    allowed={f"{ROOT}/claim.json",f"{ROOT}/result.json",f"{ROOT}/source-1.bin",f"{ROOT}/source-2.bin"}
                    if not set(modified)<=allowed:raise RuntimeError("ImageGen: ответ содержит посторонние изменения")
                    if f"{ROOT}/result.json" in modified:
                        result=json.loads(_git("show",f"{head}:{ROOT}/result.json"))
                        if result.get("status")=="blocked":raise RuntimeError("ImageGen: исполнитель не смог передать оригиналы")
                        if set(modified)!=allowed or result.get("status")!="ok":raise RuntimeError("ImageGen: отсутствуют точные файлы ответа")
                        claim=json.loads(_git("show",f"{head}:{ROOT}/claim.json"))
                        if claim!={"schema":1,"request_blob_sha":request_blob_sha,"executor":"chatgpt_imagegen"}:raise RuntimeError("ImageGen: отсутствует подтверждение однократного принятия")
                        checkpoint()
                        return validate_and_materialize(result,request_blob_sha,req,work,head)
                time.sleep(10)
            raise RuntimeError("ChatGPT ImageGen: ответ не поступил за 12 минут")
        finally:
            if pr:
                try:_gh("pr","close",pr)
                except Exception:pass  # Never merge or publish a request.
            try:_git("worktree","remove","--force",str(wt))
            except Exception:pass
