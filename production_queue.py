"""Generator-independent editorial queue. No network or publication side effects."""
import sqlite3
import json
import hashlib
import time
import uuid
from pathlib import Path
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
            columns = {row[1] for row in db.execute("PRAGMA table_info(production_jobs)")}
            for name, kind in (("lease", "TEXT"), ("expires", "REAL"), ("quality_report", "TEXT")):
                if name not in columns:
                    db.execute(f"ALTER TABLE production_jobs ADD COLUMN {name} {kind}")

    def connect(self):
        return sqlite3.connect(self.path, timeout=30)

    def enqueue(self, brief):
        fmt = brief.get("format", "both")
        if fmt not in ("photo", "video", "both"):
            raise ValueError("Invalid format")
        prompts = ("photo_prompt", "video_prompt") if fmt == "both" else (fmt + "_prompt",)
        for key in ("concept", "copy_brief", "reference", "rights") + prompts:
            if not isinstance(brief.get(key), str) or not brief[key].strip():
                raise ValueError("Missing brief field: " + key)
        if set(brief.get("foundations", [])) != set(FOUNDATIONS):
            raise ValueError("Four foundations required")
        payload = json.dumps(brief, ensure_ascii=False, sort_keys=True)
        job_id = hashlib.sha256(payload.encode()).hexdigest()
        with closing(self.connect()) as db, db:
            db.execute("INSERT OR IGNORE INTO production_jobs(id,brief) VALUES (?,?)", (job_id,payload))
        return job_id

    def claim(self, lease_seconds=3600):
        if lease_seconds <= 0:
            raise ValueError('Invalid lease duration')
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("UPDATE production_jobs SET status='queued',lease=NULL,expires=NULL WHERE status='producing' AND expires IS NOT NULL AND expires<=?", (time.time(),))
            row = db.execute("SELECT id,brief FROM production_jobs WHERE status='queued' ORDER BY rowid LIMIT 1").fetchone()
            if row is None:
                return None
            lease = uuid.uuid4().hex
            db.execute("UPDATE production_jobs SET status='producing',lease=?,expires=? WHERE id=?", (lease,time.time()+lease_seconds,row[0]))
            return row[0], json.loads(row[1]), lease

    def submit(self, job_id, photo, video, copy, lease):
        with closing(self.connect()) as db:
            row = db.execute("SELECT brief FROM production_jobs WHERE id=?", (job_id,)).fetchone()
        if row is None:
            raise ValueError("Unknown job")
        fmt = json.loads(row[0]).get("format", "both")
        required = (photo, video) if fmt == "both" else (photo,) if fmt == "photo" else (video,)
        if not all(isinstance(x,str) and x.strip() for x in (*required,copy)) or (fmt == "photo" and video) or (fmt == "video" and photo):
            raise ValueError("Incorrect package for format")
        for value, suffixes in ((photo, {".jpg", ".jpeg", ".png"}), (video, {".mp4"})):
            if not value:
                continue
            path = Path(value)
            if not path.is_file() or path.stat().st_size == 0 or path.suffix.lower() not in suffixes:
                raise ValueError("Invalid local media")
        with closing(self.connect()) as db, db:
            result = db.execute("UPDATE production_jobs SET photo=?,video=?,copy=?,status='quality_pending',lease=NULL,expires=NULL WHERE id=? AND status='producing' AND lease=? AND expires>?", (photo,video,copy,job_id,lease,time.time()))
            if result.rowcount != 1:
                raise ValueError("Job not producing")

    def fail(self, job_id, lease):
        with closing(self.connect()) as db, db:
            result = db.execute("UPDATE production_jobs SET status='failed',lease=NULL,expires=NULL WHERE id=? AND status='producing' AND lease=? AND expires>?", (job_id,lease,time.time()))
            if result.rowcount != 1:
                raise ValueError("Job not producing")

    def review(self, job_id, artistic_review):
        from quality_gate_v2 import technical_check, review_gate
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT photo,video,copy FROM production_jobs WHERE id=? AND status='quality_pending'", (job_id,)).fetchone()
            if row is None:
                raise ValueError("Job not awaiting quality review")
            technical = technical_check(*row)
            passed = review_gate(technical, artistic_review)
            report = json.dumps({"technical": technical, "artistic": artistic_review}, ensure_ascii=False, allow_nan=False)
            db.execute("UPDATE production_jobs SET status=?,quality_report=? WHERE id=?", ("founder_pending" if passed else "quality_rejected",report,job_id))
            return passed
