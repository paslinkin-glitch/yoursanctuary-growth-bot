"""Manual requests enter briefing queue; no automatic paid generation."""
import sqlite3
from contextlib import closing
from datetime import datetime
from zoneinfo import ZoneInfo

def accept_request(queue, update, founder_id):
    message = update.get("message", {})
    chat = message.get("chat", {})
    sender = message.get("from", {})
    if chat.get("type") != "private" or str(sender.get("id")) != str(founder_id) or str(chat.get("id")) != str(founder_id):
        return None
    command, _, prompt = message.get("text", "").partition(" ")
    if command != "/create":
        return None
    prompt = prompt.strip()
    if not 1 <= len(prompt) <= 2000:
        raise ValueError("Укажи тему после /create (до 2000 символов)")
    update_id = update.get("update_id")
    if type(update_id) is not int:
        raise ValueError("Missing update ID")
    with closing(queue.connect()) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS manual_requests (
            update_id INTEGER PRIMARY KEY, prompt TEXT NOT NULL,
            production_date TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'brief_pending')""")
        db.execute("INSERT OR IGNORE INTO manual_requests(update_id,prompt,production_date) VALUES (?,?,?)",
                   (update_id,prompt,datetime.now(ZoneInfo("Europe/Moscow")).date().isoformat()))
    return update_id
