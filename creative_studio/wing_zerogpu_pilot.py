"""One-shot WING pilot through the official free ZeroGPU Space.
No Inference Providers, paid endpoints, retries, or quota circumvention.
"""
import json
from pathlib import Path
import tempfile
import requests
from config import env, db_path
from db import GrowthDB
from telegram_client import TelegramAPI
from creative_studio.prompt_review import date_today
from creative_studio.free_media import approved_today, claim, save, check_video

SPACE="Lightricks/LTX-2-3"
MODEL="LTX-2.3 Distilled / ZeroGPU"
EXPECTED="ys-prompt-eeefe00e00b595a2b7e3d6a9c6ab0055"

def main():
    if env("GITHUB_REF_NAME")!="main" or env("YS_ACTIONS_ZERO_COST")!="true":
        print("WING_BLOCKED: GitHub Actions zero-cost guard")
        return
    day=date_today()
    selected=approved_today(day)
    if not selected or selected[1]!=EXPECTED:
        print("WING_BLOCKED: approved WING brief not current")
        return
    brief,item=selected
    token=env("HF_TOKEN")
    if not token:
        print("WING_BLOCKED: HF_TOKEN missing")
        return
    # Only a personal free-tier account is permitted; PRO can use paid
    # compute credits beyond the daily free ZeroGPU quota.
    response=requests.get("https://huggingface.co/api/whoami-v2",headers={"Authorization":"Bearer "+token},timeout=20,allow_redirects=False)
    if response.status_code!=200:
        print("WING_BLOCKED: HF authorization HTTP",response.status_code)
        return
    profile=response.json()
    if profile.get("type")!="user" or profile.get("isPro") is not False:
        print("WING_BLOCKED: free personal Hugging Face account not verified")
        return
    from gradio_client import Client
    try:
        client=Client(SPACE,token=token,verbose=False,httpx_kwargs={"timeout":120.0})
        endpoints=client.view_api(return_format="dict",print_info=False)["named_endpoints"]
        endpoint=endpoints.get("/generate_video")
        if not endpoint or len(endpoint.get("parameters",[]))!=8:
            print("WING_BLOCKED: official Space API contract changed")
            return
        params=[p.get("parameter_name") for p in endpoint["parameters"]]
        if params!=["input_image","prompt","duration","enhance_prompt","seed","randomize_seed","height","width"]:
            print("WING_BLOCKED: official Space parameter contract changed",params)
            return
    except Exception as exc:
        print("WING_BLOCKED: official Space preflight",type(exc).__name__)
        return
    tg=TelegramAPI(env("TG_BOT_TOKEN"),"",env("TG_ADMIN_CHAT_ID"))
    admin=tg.admin_chat_id
    if not admin.isdecimal() or tg.get_chat(admin).get("type")!="private":
        raise RuntimeError("Private administrator required")
    db=GrowthDB(db_path());db.init()
    if date_today()!=day:
        return
    key,state,fresh=claim(db,day,"video",item)
    if not fresh:
        print("WING_BLOCKED: daily video attempt already claimed")
        return
    state.update(model=MODEL,status="claimed")
    save(db,key,state)
    prompt=brief["video_prompt_en"]+"\nAvoid: "+brief["negative_prompt_en"]+"\nSound: "+brief["sound_ru"]
    print("WING_SUBMIT_ONCE",MODEL,flush=True)
    try:
        result=client.predict(None,prompt,10.0,False,42,False,1344,768,api_name="/generate_video")
        value=result[0] if isinstance(result,(tuple,list)) else result
        if isinstance(value,dict):
            value=value.get("video")
        if isinstance(value,dict):
            value=value.get("path")
        if not isinstance(value,str):
            raise RuntimeError("No video returned")
        source=Path(value)
        if not source.is_file() or not 0<source.stat().st_size<100_000_000:
            raise RuntimeError("No valid downloaded video")
        output=Path("state/wing-pilot/WING-source-preview.mp4")
        output.parent.mkdir(parents=True,exist_ok=True)
        note=check_video(source,output)
        state.update(status="delivery_claimed")
        save(db,key,state)
        with output.open("rb") as f:
            result=tg.api_call("sendVideo",{"chat_id":admin,"caption":"КРЫЛО / WING · LTX-2.3\n"+note,"supports_streaming":"true"},
                files={"video":(output.name,f,"video/mp4")},timeout=90)
        if not result.get("video") or not result.get("message_id") or str(result.get("chat",{}).get("id"))!=admin:
            raise RuntimeError("Private delivery not confirmed")
        state.update(status="delivered",message_id=result["message_id"])
        save(db,key,state)
        print("WING_DELIVERED",result["message_id"],flush=True)
    except Exception as exc:
        print("WING_FAILED_OR_UNKNOWN",type(exc).__name__,flush=True)
        if state["status"]=="claimed":
            state["status"]="failed_or_unknown"
            save(db,key,state)
        raise SystemExit(2) from None

if __name__=="__main__":
    main()
