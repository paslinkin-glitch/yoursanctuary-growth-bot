"""Deterministic editorial rotation, independent of manual requests."""
from datetime import date, datetime
from zoneinfo import ZoneInfo

ROTATION = (
    "mass_market", "viral_reels", "cinematic", "mass_market",
    "viral_reels", "symbolism", "mass_market", "atmosphere",
    "viral_reels", "mass_market", "cinematic", "viral_reels",
    "mass_market", "symbolism", "atmosphere", "mass_market",
    "viral_reels", "cinematic", "mass_market", "product",
)

def planned_slot(anchor, today=None):
    """Anchor is the explicitly configured first production date."""
    start = date.fromisoformat(anchor)
    day = date.fromisoformat(today) if today else datetime.now(ZoneInfo("Europe/Moscow")).date()
    elapsed = (day - start).days
    if elapsed < 0:
        return None
    index = elapsed
    return {"slot": day.isoformat(), "theme": ROTATION[index % len(ROTATION)],
            "format": "video" if index % 3 == 2 else "photo",
            "generator": "runninghub" if index % 3 == 2 else "chatgpt_image",
            "copy_generator": "gpt",
            "foundations": ["jung", "dante", "reels", "mass_market"],
            "duration_seconds": 13, "fps": 30,
            "photo_size": [1080,1350], "video_size": [1080,1920],
            "beats_seconds": [0,2,7,11,13]}

def enqueue_due(queue, anchor, today=None):
    import json
    from contextlib import closing
    slot = planned_slot(anchor, today)
    if slot is None:
        return False
    with closing(queue.connect()) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS planned_requests (slot TEXT PRIMARY KEY, payload TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'brief_pending')")
        result = db.execute("INSERT OR IGNORE INTO planned_requests(slot,payload) VALUES (?,?)", (slot["slot"],json.dumps(slot)))
        return result.rowcount == 1
