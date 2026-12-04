"""One owner-authorized private video preview. Never post to a channel."""
import json
from pathlib import Path
from config import env
from telegram_client import TelegramAPI
from creative_studio.studio_motion_preview import OUT,main as render,probe

def main():
    if env("GITHUB_REF_NAME")!="main" or env("GITHUB_RUN_ATTEMPT")!="1" or env("YS_ACTIONS_ZERO_COST")!="true":
        raise RuntimeError("One-time zero-cost owner preview required")
    render()
    path=OUT/"motion.mp4"
    meta=json.loads((OUT/"meta.json").read_text(encoding="utf-8"))
    provenance=json.loads((OUT/"capture-provenance.json").read_text(encoding="utf-8"))
    if meta.get("story_route")!="test-20" or any(provenance[k].get("obsolete_counter") is not False for k in ("entry","player")):
        raise RuntimeError("Unverified current storyboard")
    if not path.is_file() or not path.stat().st_size:raise RuntimeError("Missing rendered video")
    tg=TelegramAPI(env("TG_BOT_TOKEN"),"",env("TG_ADMIN_CHAT_ID"))
    admin=tg.admin_chat_id
    if not admin.isdecimal() or not tg.token:raise RuntimeError("Private admin not configured")
    chat=tg.get_chat(admin)
    if chat.get("type")!="private" or str(chat.get("id"))!=admin:raise RuntimeError("Private chat required")
    # Explicit owner request authorizes this private review copy only.
    # Technical QC is not artistic or commercial-rights approval.
    caption="YOURSANCTUARY • Motion Design V4\n\nОт сумрака к простору.\n10 секунд — предпросмотр тестового пути из 20 сцен.\n\nДля личной оценки. Не для публикации: художественная проверка и права на мокап не подтверждены. Звук — оригинальная тема проморолика."
    with path.open("rb") as f:
        result=tg.api_call("sendVideo",{"chat_id":admin,"caption":caption,"supports_streaming":"true","width":1080,"height":1920,"duration":10},files={"video":("YOURSANCTUARY_Motion_V4.mp4",f,"video/mp4")},timeout=100)
    if not isinstance(result,dict) or not result.get("message_id") or not result.get("video") or str(result.get("chat",{}).get("id"))!=admin or result["chat"].get("type")!="private":
        raise RuntimeError("Telegram delivery unconfirmed; do not retry automatically")
    print("PRIVATE_MOTION_V4_DELIVERED",result["message_id"],flush=True)

if __name__=="__main__":main()
