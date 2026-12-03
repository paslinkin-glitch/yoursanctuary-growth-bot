"""One-time creation of additional named invite links, private administrator delivery.
No webhook modifications; no public posts; no raw links stored in repository."""
import json
import hashlib
import re
from pathlib import Path
from config import env
from telegram_client import TelegramAPI

STATE=Path("state/attribution-initial.json")
SOURCES=[("Instagram","YS Instagram"),("VK","YS VK"),("YouTube","YS YouTube"),("Pinterest","YS Pinterest"),("Алиса в стране кино","YS p alisatells"),("Между искусством и театром","YS p bolotyanpishet"),("Un Chat Andalou","YS p chat_andalou")]
def client():
    admin,channel=env("TG_ADMIN_CHAT_ID"),env("TG_CHANNEL_ID")
    t=TelegramAPI(env("TG_BOT_TOKEN"),channel,admin)
    if not admin or not channel or t.get_chat(admin).get("type")!="private":
        raise RuntimeError("Private administrator and channel required")
    if t.get_chat(channel).get("type")!="channel":
        raise RuntimeError("Target is not a channel")
    me=t.get_me()
    member=t.api_call("getChatMember",{"chat_id":channel,"user_id":me["id"]})
    if member.get("status")!="creator" and not (member.get("status")=="administrator" and member.get("can_invite_users") is True):
        raise RuntimeError("Bot lacks can_invite_users permission")
    return t

def claim():
    if STATE.exists():print("ATTRIBUTION_ALREADY_CLAIMED");return
    client()
    STATE.parent.mkdir(parents=True,exist_ok=True)
    STATE.write_text(json.dumps({"status":"claimed","names":[x[1] for x in SOURCES]},indent=2))
    print("ATTRIBUTION_CLAIMED")

def create():
    if not STATE.exists():raise RuntimeError("Missing durable claim")
    t=client()
    lines=["GROWTH ATTRIBUTION · ссылки для продвижения","Используй отдельную ссылку на каждой площадке. Не заменяют основную ссылку канала."]
    successes=[]
    for label,name in SOURCES:
        try:
            r=t.api_call("createChatInviteLink",{"chat_id":t.channel_id,"name":name,"creates_join_request":"false"})
            link=r.get("invite_link","")
            if not re.fullmatch(r"https://t\.me/(?:\+|joinchat/)[A-Za-z0-9_-]+",link) or r.get("name")!=name:
                raise RuntimeError("Unexpected response")
            successes.append({"name":name,"sha256":hashlib.sha256(link.encode()).hexdigest()})
            lines.append(label+":\n"+link)
            print("ATTRIBUTION_LINK_CREATED",name,flush=True)
        except Exception:
            lines.append(label+": создание не подтверждено. Проверить список приглашений в Telegram.")
            print("ATTRIBUTION_LINK_UNCONFIRMED",name,flush=True)
    lines.append("Подписки по источникам пока проверяются в списке пригласительных ссылок Telegram; автоматический учёт событий ещё не подключён.")
    result=t.send_message(t.admin_chat_id,"\n\n".join(lines))
    if not result.get("message_id"):raise RuntimeError("Delivery unconfirmed")
    STATE.write_text(json.dumps({"status":"delivered","links":successes,"message_id":result["message_id"]},indent=2))
    print("ATTRIBUTION_SENT",result["message_id"],"LINKS",len(successes))
if __name__=="__main__":
    import sys
    if sys.argv[-1]=="claim":claim()
    elif sys.argv[-1]=="create":create()
    else:raise SystemExit("claim/create")
