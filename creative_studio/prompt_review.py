"""ChatGPT creative briefs: private approval before any generation.
Use the existing webhook's metadata-only 'test' transport with a distinct ys-prompt prefix.
This is not a publication draft. Never activate or alter the live webhook.
"""
import hashlib
import json
import re
import subprocess
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
from config import env, db_path
from db import GrowthDB
from telegram_client import TelegramAPI
from webhook_bridge import WebhookBridge

INBOX=Path("creative_studio/prompt_inbox")
REQUESTS=Path("creative_studio/prompt_requests")
DECISIONS=Path("creative_studio/prompt_decisions")
TZ=ZoneInfo("Europe/Moscow")
BRAND_PATH=Path(__file__).resolve().with_name("BRAND_V65.md")
REQUIRED=("title","concept_ru","video_prompt_en","negative_prompt_en","shot_plan_ru","sound_ru","photo_prompt_en")
LIMITS={"title":100,"concept_ru":550,"video_prompt_en":1700,"negative_prompt_en":500,"shot_plan_ru":750,"sound_ru":400,"photo_prompt_en":1200}

def date_today():
    return datetime.now(TZ).date().isoformat()

def load_brief(path):
    raw=json.loads(path.read_text(encoding="utf-8"))
    if raw.get("director")!="ChatGPT" or raw.get("date")!=path.stem.split("-r")[0]:
        raise ValueError("Invalid brief date or director")
    if raw.get("duration_seconds")!=10 or raw.get("aspect_ratio")!="9:16":
        raise ValueError("Expected ten-second vertical video")
    for field in REQUIRED:
        v=raw.get(field)
        if not isinstance(v,str) or not v.strip() or len(v)>LIMITS[field]:
            raise ValueError("Invalid field: "+field)
    canonical=json.dumps(raw,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()
    return raw,"ys-prompt-"+hashlib.sha256(canonical).hexdigest()[:32]

def current_brand():
    """Read the canonical repository standard; never silently use a stale copy."""
    data=BRAND_PATH.read_bytes()
    if not data.strip():
        raise RuntimeError("Canonical art-direction standard is empty")
    journey=BRAND_PATH.with_name("PATH_20.json").read_bytes()
    spec=json.loads(journey)
    if spec.get("scene_count")!=20 or len(spec.get("episodes",[]))!=8:
        raise RuntimeError("Invalid canonical journey")
    return {"brand":"creative_studio/BRAND_V65.md",
            "brand_sha256":hashlib.sha256(data).hexdigest(),
            "journey":"creative_studio/PATH_20.json",
            "journey_sha256":hashlib.sha256(journey).hexdigest()}

def request():
    day=date_today()
    REQUESTS.mkdir(parents=True,exist_ok=True)
    path=REQUESTS/(day+".json")
    if path.exists():
        print("CREATIVE_REQUEST_EXISTS",day);return
    req={"date":day,"director":"ChatGPT","deliverables":{"photo":1,"video":1},
         "duration_seconds":10,"aspect_ratio":"9:16",**current_brand(),
         "requires_telegram_approval":True,"additional_spend_authorized":False,
         "instructions":"Read current main: creative_studio/BRAND_V65.md for all visual rules and approved references; MARKETING_CONCEPT.md for editorial positioning. Follow the queue contract. Do not generate or publish."}
    path.write_text(json.dumps(req,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print("CREATIVE_REQUESTED",day)

def review_message(brief):
    return ("РЕЖИССЁРСКОЕ ЗАДАНИЕ · "+brief["date"]+"\n"+brief["title"]+
            "\n\n"+brief["concept_ru"]+"\n\nVIDEO PROMPT (точный текст):\n"+brief["video_prompt_en"]+
            "\n\nNEGATIVE:\n"+brief["negative_prompt_en"]+
            "\n\nМонтаж:\n"+brief["shot_plan_ru"]+"\n\nЗвук:\n"+brief["sound_ru"]+
            "\n\nОдобрение разрешает использовать эту версию видеопромта, но не платные запросы или публикацию.")

def commit_queue_files(files):
    if not files:return
    names=[str(p) for p in files]
    subprocess.run(["git","add","-f","--",*names],check=True)
    if subprocess.run(["git","diff","--cached","--quiet","--",*names]).returncode==1:
        subprocess.run(["git","commit","-m","Record creative review decision and revision request","--",*names],check=True)
        subprocess.run(["git","pull","--rebase","origin","main"],check=True)
        subprocess.run(["git","push","origin","HEAD:main"],check=True)

def process_decisions(db,tg,admin):
    """Persist real webhook decisions, request one replacement, acknowledge privately."""
    days=[(datetime.now(TZ).date()-timedelta(days=i)).isoformat() for i in (0,1)]
    DECISIONS.mkdir(parents=True,exist_ok=True)
    REQUESTS.mkdir(parents=True,exist_ok=True)
    for day in days:
        paths=sorted(INBOX.glob(day+"-r*.json"))
        for path in paths:
            brief,item=load_brief(path)
            choice=db.get_meta("review_test:"+item)
            if choice not in ("yes","no"):continue
            if not db.get_meta("creative_prompt_message:"+item):continue
            receipt=DECISIONS/(path.stem+".json")
            changes=[]
            if not receipt.exists():
                receipt.write_text(json.dumps({"brief":path.name,"item":item,"decision":choice,
                    "recorded_at":datetime.now(TZ).isoformat()},ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
                changes.append(receipt)
            replacement=None
            if choice=="no" and path==paths[-1] and day==date_today():
                revision=int(path.stem.rsplit("-r",1)[1])+1
                replacement=REQUESTS/(day+"-r"+str(revision).zfill(2)+".json")
                if not replacement.exists():
                    replacement.write_text(json.dumps({"date":day,"director":"ChatGPT",
                        "revision":revision,"rejected_brief":path.name,"rejected_item":item,
                        "reason":"Founder rejected; reason not provided. Do not invent feedback.",
                        "deliverables":{"photo":1,"video":1},"duration_seconds":10,"aspect_ratio":"9:16",
                        **current_brand(),"requires_telegram_approval":True,"additional_spend_authorized":False},
                        ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
                    changes.append(replacement)
            commit_queue_files(changes)
            key="creative_prompt_ack:"+item
            if db.get_meta(key):continue
            # Claim before sending to avoid duplicate messages on ambiguous Telegram responses.
            db.set_meta(key,"claimed")
            db.persist_cloud_state("main")
            text=("Отклонение сохранено: "+brief["title"]+". Генерация этого промта запрещена."
                  if choice=="no" else "Утверждение сохранено: "+brief["title"]+". Промт разрешён к производству; видеогенератор пока не подключён.")
            if replacement:text+="\nНовый режиссёрский промт запрошен у ChatGPT."
            result=tg.send_message(admin,text)
            if not result.get("message_id"):raise RuntimeError("Decision acknowledgement unconfirmed")
            db.set_meta(key,"sent:"+str(result["message_id"]))
            db.persist_cloud_state("main")
            print("CREATIVE_DECISION_ACK",path.stem,choice,result["message_id"],flush=True)

def send():
    if env("GITHUB_REF_NAME")!="main":raise RuntimeError("main only")
    admin=env("TG_ADMIN_CHAT_ID");tg=TelegramAPI(env("TG_BOT_TOKEN"),"",admin)
    if not admin.isdecimal() or tg.get_chat(admin).get("type")!="private":raise RuntimeError("Private admin required")
    bridge=WebhookBridge.from_env()
    if not bridge or tg.get_webhook_info().get("url")!=bridge.url+"/telegram":
        raise RuntimeError("Existing approval webhook unavailable")
    db=GrowthDB(db_path());db.init()
    # Existing sync writes metadata and acknowledges durable decisions. No new endpoint needed.
    bridge.sync(db)
    process_decisions(db,tg,admin)
    paths=sorted(INBOX.glob(date_today()+"-r*.json"))
    for previous in paths[:-1]:
        _,previous_item=load_brief(previous)
        decision=db.get_meta("review_test:"+previous_item)
        print("PREVIOUS_PROMPT_DECISION",previous.stem,decision,flush=True)
        if decision != "no":
            raise RuntimeError("Previous reviewed prompt is not rejected; no replacement sent")
    for path in paths[-1:]:
        brief,item=load_brief(path)
        key="review_test:"+item
        if db.get_meta(key):
            print("PROMPT_ALREADY_CLAIMED",item,db.get_meta(key));continue
        message=review_message(brief)
        if len(message)>4096:raise ValueError("Telegram limit exceeded")
        db.set_meta(key,"pending")
        db.persist_cloud_state("main")
        bridge.register([("test",item)])
        result=tg.api_call("sendMessage",{"chat_id":admin,"text":message,
          "disable_web_page_preview":"true",
          "reply_markup":json.dumps({"inline_keyboard":[[
             {"text":"Утвердить промт","callback_data":"test:yes:"+item},
             {"text":"Отклонить промт","callback_data":"test:no:"+item}
          ]]},ensure_ascii=False)})
        if not result.get("message_id") or str(result.get("chat",{}).get("id"))!=admin:
            raise RuntimeError("Delivery unconfirmed; claim retained")
        db.set_meta("creative_prompt_message:"+item,str(result["message_id"]))
        db.persist_cloud_state("main")
        print("CREATIVE_PROMPT_SENT",result["message_id"],item,flush=True)

def approved(path):
    """The future video consumer must call this before any generation."""
    path=Path(path)
    brief,item=load_brief(path)
    latest=sorted(INBOX.glob(brief["date"]+"-r*.json"))
    if not latest or latest[-1].resolve()!=path.resolve():
        raise RuntimeError("Superseded prompt cannot be used")
    db=GrowthDB(db_path());db.init()
    if db.get_meta("review_test:"+item)!="yes":
        raise RuntimeError("Exact video prompt has not been approved")
    if not db.get_meta("creative_prompt_message:"+item):
        raise RuntimeError("Missing confirmed private review delivery")
    return brief

if __name__=="__main__":
    import sys
    if sys.argv[-1]=="request":request()
    elif sys.argv[-1]=="send":send()
    else:raise SystemExit("request/send")
