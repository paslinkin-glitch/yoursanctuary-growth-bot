"""Manual video production worker; never publishes or retries paid submissions."""
import json
import os
import sqlite3
import subprocess
from pathlib import Path
from urllib.parse import urlparse
import urllib.request
from contextlib import closing
from production_queue import ProductionQueue
from director_inbox import import_brief

BASE = "https://www.runninghub.ai/openapi/v2"

def request(endpoint, payload):
    req = urllib.request.Request(BASE + endpoint, data=json.dumps(payload).encode(),
        headers={"Authorization": "Bearer " + os.environ["RUNNINGHUB_API_KEY"],
                 "Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=60) as response:
        return json.load(response)

def submit(queue, job_id):
    with closing(queue.connect()) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS runninghub_tasks (job_id TEXT PRIMARY KEY, task_id TEXT, state TEXT NOT NULL)")
        db.execute("BEGIN IMMEDIATE")
        existing = db.execute("SELECT task_id,state FROM runninghub_tasks WHERE job_id=?", (job_id,)).fetchone()
        if existing:
            return existing
        row = db.execute("SELECT brief FROM production_jobs WHERE id=? AND status='queued'", (job_id,)).fetchone()
        if not row:
            raise ValueError("No queued job")
        brief = json.loads(row[0])
        if brief.get("generator") != "runninghub" or brief.get("format") != "video":
            raise ValueError("Not a video job")
        db.execute("INSERT INTO runninghub_tasks VALUES (?,NULL,'submission_uncertain')", (job_id,))
        db.execute("UPDATE production_jobs SET status='provider_pending' WHERE id=?", (job_id,))
    result = request("/sand-ai/magi-2/text-to-video", {
        "prompt": brief["video_prompt"], "duration": 13, "aspectRatio": "9:16",
        "resolution": "1080p", "generateAudio": True})
    task_id = result.get("taskId")
    if not isinstance(task_id, str) or not task_id.isdigit():
        message = str(result.get("errorMessage", "")).lower()
        if any(x in message for x in ("balance", "insufficient", "credit", "余额")):
            with closing(queue.connect()) as db, db:
                db.execute("UPDATE runninghub_tasks SET state='balance_blocked' WHERE job_id=?", (job_id,))
                db.execute("UPDATE production_jobs SET status='balance_blocked' WHERE id=?", (job_id,))
            return None, "balance_blocked"
        raise RuntimeError("Submission not confirmed; reconcile manually before retry")
    with closing(queue.connect()) as db, db:
        db.execute("UPDATE runninghub_tasks SET task_id=?,state='submitted' WHERE job_id=?", (task_id,job_id))
    return task_id, "submitted"

def query(task_id):
    if not isinstance(task_id, str) or not task_id.isdigit():
        raise ValueError("Invalid task ID")
    return request("/query", {"taskId": task_id})


def collect(queue, job_id, task_id, root):
    result = query(task_id)
    status = str(result.get("status", "")).upper()
    if status in {"RUNNING", "QUEUED", "PENDING"}:
        return status
    if status != "SUCCESS":
        if status in {"FAILED", "CANCELED", "CANCELLED"}:
            with closing(queue.connect()) as db, db:
                db.execute("UPDATE runninghub_tasks SET state='failed' WHERE job_id=?", (job_id,))
                db.execute("UPDATE production_jobs SET status='failed' WHERE id=?", (job_id,))
        return status or "UNKNOWN"
    urls = [x.get("url") for x in result.get("results") or [] if isinstance(x, dict)]
    url = next((x for x in urls if isinstance(x, str) and urlparse(x).scheme == "https" and urlparse(x).path.lower().endswith(".mp4")), None)
    if not url:
        raise ValueError("Provider returned no MP4")
    with closing(queue.connect()) as db:
        row = db.execute("SELECT brief FROM production_jobs WHERE id=? AND status='provider_pending'", (job_id,)).fetchone()
    if not row:
        return "ALREADY_COLLECTED"
    brief = json.loads(row[0])
    folder = Path(root) / brief["date"] / job_id
    folder.mkdir(parents=True, exist_ok=True)
    raw = folder / (brief["date"] + "-source.mp4")
    video = folder / (brief["date"] + "-video.mp4")
    with urllib.request.urlopen(url, timeout=120) as response, raw.open("wb") as out:
        remaining = 150 * 1024 * 1024
        while True:
            chunk = response.read(65536)
            if not chunk:
                break
            remaining -= len(chunk)
            if remaining < 0:
                raise ValueError("Video exceeds download limit")
            out.write(chunk)
    subprocess.run(["ffmpeg", "-nostdin", "-y", "-i", str(raw), "-vf", "fps=30", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-movflags", "+faststart", str(video)], check=True, capture_output=True, timeout=180)
    from quality_gate_v2 import technical_check
    copy = brief.get("copy", "")
    report = technical_check(None, str(video), copy)
    (folder / (brief["date"] + "-copy.txt")).write_text(copy, encoding="utf-8")
    (folder / (brief["date"] + "-technical.json")).write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")
    with closing(queue.connect()) as db, db:
        db.execute("UPDATE production_jobs SET video=?,copy=?,status=? WHERE id=? AND status='provider_pending'", (str(video),copy,"quality_pending" if report["ok"] else "quality_rejected",job_id))
        db.execute("UPDATE runninghub_tasks SET state='collected' WHERE job_id=?", (job_id,))
    return "QUALITY_PENDING" if report["ok"] else "QUALITY_REJECTED"

def tick(queue, telegram, root):
    with closing(queue.connect()) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS runninghub_tasks (job_id TEXT PRIMARY KEY, task_id TEXT, state TEXT NOT NULL)")
        pending = db.execute("SELECT job_id,task_id FROM runninghub_tasks WHERE state='submitted'").fetchall()
        jobs = db.execute("SELECT id,brief FROM production_jobs WHERE status='queued'").fetchall()
    for job_id, task_id in pending:
        collect(queue, job_id, task_id, root)
    for job_id, payload in jobs:
        brief = json.loads(payload)
        if brief.get("format") != "video" or brief.get("generator") != "runninghub":
            continue
        task_id, state = submit(queue, job_id)
        if state == "balance_blocked":
            telegram.send_message(telegram.admin_chat_id, "RunningHub: баланс закончился. Генерация невозможна.")
            break
        if task_id:
            return task_id
    return None

if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", required=True)
    parser.add_argument("--brief", required=True)
    parser.add_argument("--submit", action="store_true")
    args = parser.parse_args()
    queue = ProductionQueue(args.db)
    job_id = import_brief(queue, args.brief)
    if args.submit:
        task_id, state = submit(queue, job_id)
        print("TASK_ID", task_id, "STATE", state)
    else:
        print("IMPORTED", job_id)
