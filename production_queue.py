"""Generator-independent editorial queue. No network or publication side effects."""
import sqlite3
import json
import hashlib
from contextlib import closing

FOUNDATIONS = ("jung", "dante", "reels", "mass_market")

class ProductionQueue:
    def __init__(self, path):
        self.path = str(path)
        with closing(self.connect()) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS production_jobs (
                id TEXT PRIMARY KEY, brief TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'queued',
                photo TEXT, video TEXT, copy TEXT,
                UNIQUE(brief))""")

    def connect(self):
        return sqlite3.connect(self.path, timeout=30)

    def enqueue(self, brief):
        for key in ("concept", "photo_prompt", "video_prompt", "copy_brief", "reference", "rights"):
            if not isinstance(brief.get(key), str) or not brief[key].strip():
                raise ValueError("Missing brief field: " + key)
        if set(brief.get("foundations", [])) != set(FOUNDATIONS):
            raise ValueError("Four foundations required")
        payload = json.dumps(brief, ensure_ascii=False, sort_keys=True)
        job_id = hashlib.sha256(payload.encode()).hexdigest()
        with closing(self.connect()) as db, db:
            db.execute("INSERT OR IGNORE INTO production_jobs(id,brief) VALUES (?,?)", (job_id,payload))
        return job_id

    def claim(self):
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT id,brief FROM production_jobs WHERE status='queued' ORDER BY rowid LIMIT 1").fetchone()
            if row is None:
                return None
            db.execute("UPDATE production_jobs SET status='producing' WHERE id=?", (row[0],))
            return row[0], json.loads(row[1])

    def submit(self, job_id, photo, video, copy):
        if not all(isinstance(x,str) and x.strip() for x in (photo,video,copy)):
            raise ValueError("Complete package required")
        with closing(self.connect()) as db, db:
            result = db.execute("UPDATE production_jobs SET photo=?,video=?,copy=?,status='quality_pending' WHERE id=? AND status='producing'", (photo,video,copy,job_id))
            if result.rowcount != 1:
                raise ValueError("Job not producing")

    def fail(self, job_id):
        with closing(self.connect()) as db, db:
            result = db.execute("UPDATE production_jobs SET status='failed' WHERE id=? AND status='producing'", (job_id,))
            if result.rowcount != 1:
                raise ValueError("Job not producing")
