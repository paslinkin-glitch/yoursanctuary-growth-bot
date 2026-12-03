"""Every-other-day private editorial queue; no public sends."""
from datetime import date, datetime
from zoneinfo import ZoneInfo
from config import env, db_path
from db import GrowthDB
from telegram_client import TelegramAPI
from telegram_editorial import DRAFTS, render

ANCHOR = date(2026, 12, 3)
# Seven distinct editorial slots; video remains an explicit gated format.
QUEUE = (("text", 0), ("image", 2), ("video", 1), ("text", 4),
         ("image", 3), ("text", 5), ("text", 6))

def prepare_image(db, draft):
    from ai_client import DeepSeekClient
    from dribbble_scout import DribbbleScout
    from media_generator import MediaGenerator
    reference = DribbbleScout(db, DeepSeekClient(api_key="")).find_reference()
    media = MediaGenerator().generate(
        reference, "photo", db=db,
        slide_text={"ru_headline": draft.title, "ru_subhead": draft.category,
                    "en_headline": "YOURSANCTUARY", "en_subhead": ""},
    )
    # Never substitute an empty image for the agreed typographic layout.
    if media.layout.get("mode") not in {"editorial", "headline_only"}:
        raise RuntimeError("Image does not meet approved layout")
    return media.image_path

def prepare_video():
    # Do not repeat the unapproved pilot or bypass the storage access policy.
    # A later, explicitly approved episode can replace this gate.
    raise RuntimeError("Video source access and editorial approval pending")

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
    kind, index = QUEUE[slot]
    draft = DRAFTS[index]
    caption = render(draft)
    media = None
    if kind in {"image", "video"}:
        try:
            media = prepare_image(db, draft) if kind == "image" else prepare_video()
        except Exception as exc:
            print("MEDIA_FALLBACK", kind, type(exc).__name__, flush=True)
            kind = "text"
    # Persist claim before any send. No retry after ambiguous Telegram result.
    db.set_meta(key, "claimed")
    db.persist_cloud_state("main")
    if kind == "image":
        result = tg.send_media_to(admin, media, caption=caption, parse_mode="HTML")
    else:
        result = tg.send_message(admin, caption, parse_mode="HTML")
    if not result.get("message_id"):
        raise RuntimeError("Telegram delivery unconfirmed; claim retained")
    db.set_meta(key, "sent:" + str(result["message_id"]))
    db.persist_cloud_state("main")
    print("EDITORIAL_REVIEW_SENT", result["message_id"])

if __name__ == "__main__":
    main()
