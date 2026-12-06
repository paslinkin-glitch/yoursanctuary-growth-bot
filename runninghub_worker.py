"""Manual video production worker; never publishes or retries paid submissions."""
import json
import os
import sqlite3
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
        raise RuntimeError("Submission not confirmed; reconcile manually before retry")
    with closing(queue.connect()) as db, db:
        db.execute("UPDATE runninghub_tasks SET task_id=?,state='submitted' WHERE job_id=?", (task_id,job_id))
    return task_id, "submitted"

def query(task_id):
    if not isinstance(task_id, str) or not task_id.isdigit():
        raise ValueError("Invalid task ID")
    return request("/query", {"taskId": task_id})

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
