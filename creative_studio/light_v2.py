"""LIGHT v2 — reuse the exact original FLUX plate and ranking; no AI inference.
Technical QA and private review, not public release approval.
"""
import json
import shutil
import subprocess
from pathlib import Path
from PIL import Image
from brand_overlay import load_approved_logo
from config import env
from telegram_client import TelegramAPI
from creative_studio.light import verify_video, contact_sheet, write_json, run, deliver, STUDIO

SOURCE=Path("state/creative-studio/light-original")
OUT=Path("state/creative-studio/light-v2")
RUN_ID=47059166050

def render():
    old=json.loads((SOURCE/"report.json").read_text())
    candidate=old["selection"]
    if candidate["id"]!="waterline":
        raise RuntimeError("Expected exact waterline plate from delivered pilot")
    if not all(type(candidate.get(k)) in (int,float) and 0<=candidate[k]<=1 for k in ("light_x","light_y")):
        raise RuntimeError("Invalid source composition coordinates")
    OUT.mkdir(parents=True,exist_ok=True)
    logo,brand_hash=load_approved_logo()
    if brand_hash!=old["brand_sha256"]:
        raise RuntimeError("Approved logo differs from source pilot")
    with Image.open(SOURCE/"waterline.jpg") as im:
        if im.size!=(1080,1920):raise RuntimeError("Unexpected source plate")
    shutil.copyfile(SOURCE/"waterline.jpg",OUT/"plate.jpg")
    logo.save(OUT/"logo.png")
    write_json(OUT/"direction.json",candidate)
    subprocess.run(["node",str(STUDIO/"render.mjs"),str(OUT)],check=True,timeout=420)
    metrics=verify_video(OUT/"LIGHT.mp4")
    items=[]
    for i,t in enumerate((0.2,1.0,2.9,3.8,5.8,7.4,9.5)):
        frame=OUT/f"v2-qa-{i}.jpg"
        run("ffmpeg","-v","error","-y","-ss",str(t),"-i",str(OUT/"LIGHT.mp4"),
            "-vf","scale=432:768","-threads","1","-frames:v","1",str(frame))
        items.append((f"{t:.1f} s",frame))
    contact_sheet(items,OUT/"v2-frames.jpg")
    write_json(OUT/"report.json",{"source_run":RUN_ID,"source_selection":candidate,"video":metrics,"bytes":(OUT/"LIGHT.mp4").stat().st_size,
        "ai_inference_calls":0,"visual_review":"pending_private_review","public_release":False})
    print("LIGHT_V2_TECHNICAL_QA_OK",metrics,flush=True)

def send():
    report=json.loads((OUT/"report.json").read_text())
    if report.get("telegram_message_id") or verify_video(OUT/"LIGHT.mp4")!=report["video"]:
        raise RuntimeError("Delivery already recorded or technical validation changed")
    tg=TelegramAPI(env("TG_BOT_TOKEN"),"",env("TG_ADMIN_CHAT_ID"))
    # Deliver one review MP4, never publish. Use explicit revision label.
    admin=tg.admin_chat_id
    if not admin.isdecimal() or tg.get_chat(admin).get("type")!="private":
        raise RuntimeError("Private administrator required")
    with (OUT/"LIGHT.mp4").open("rb") as source:
        result=tg.api_call("sendVideo",{"chat_id":admin,"caption":"LIGHT 2.0 · YOURSANCTUARY\nНовый монтаж. Техническая проверка пройдена. Не опубликовано.",
             "supports_streaming":"true","width":1080,"height":1920,"duration":10},
             files={"video":("LIGHT-v2.mp4",source,"video/mp4")},timeout=100)
    if not result.get("message_id") or result.get("chat",{}).get("type")!="private" or str(result["chat"].get("id"))!=admin:
        raise RuntimeError("Telegram delivery unconfirmed")
    report["telegram_message_id"]=result["message_id"]
    write_json(OUT/"report.json",report)
    print("LIGHT_V2_SENT",result["message_id"],flush=True)

if __name__=="__main__":
    import sys
    if sys.argv[-1]=="render":render()
    elif sys.argv[-1]=="send":send()
    else:raise SystemExit("render/send")
