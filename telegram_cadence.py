"""Every-other-day private editorial queue; no public sends."""
from datetime import date, datetime
from zoneinfo import ZoneInfo
from config import env, db_path
from db import GrowthDB
from telegram_client import TelegramAPI
from telegram_editorial import DRAFTS, render

ANCHOR = date(2026, 12, 3)
# Finite queue: never recycle old drafts automatically.
QUEUE = (0, 2, 1, 4, 3, 5, 6)

def slot_for(day):
    delta = (day - ANCHOR).days
    return delta // 2 if delta >= 0 and delta % 2 == 0 else None

def main():
    now = datetime.now(ZoneInfo("Europe/Moscow"))
    slot = slot_for(now.date())
    if slot is None or not (13 <= now.hour < 16):
        print("Outside scheduled Moscow review window")
        return
    db = GrowthDB(db_path())
    db.init()
    admin = env("TG_ADMIN_CHAT_ID")
    tg = TelegramAPI(env("TG_BOT_TOKEN"), "", admin)
    if not admin or tg.get_chat(admin).get("type") != "private":
        raise RuntimeError("Private administrator chat required")
    key = "editorial_review_slot:" + now.date().isoformat()
    if db.get_meta(key):
        print("Already claimed", key)
        return
    if slot >= len(QUEUE):
        print("Queue exhausted; new drafts required")
        return
    draft = DRAFTS[QUEUE[slot]]
    # Persist the claim before sending, preventing duplicate sends on reruns.
    db.set_meta(key, "claimed")
    db.persist_cloud_state("main")
    result = tg.send_message(admin, "<b>На согласование · 13:00 МСК</b>\n\n" +
                             render(draft), parse_mode="HTML")
    if not result.get("message_id"):
        raise RuntimeError("Telegram delivery unconfirmed; claim retained")
    db.set_meta(key, "sent:" + str(result["message_id"]))
    db.persist_cloud_state("main")
    print("EDITORIAL_REVIEW_SENT", result["message_id"])

if __name__ == "__main__":
    main()
