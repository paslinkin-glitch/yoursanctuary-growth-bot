"""Owner-requested replacement preview, using the browser product renderer.
One private Telegram media group; no publication or paid inference.
"""
import json
import hashlib
from pathlib import Path
from urllib.parse import urlsplit
import requests
from PIL import Image, ImageStat
from playwright.sync_api import sync_playwright
from brand_overlay import load_approved_logo
from config import env
from telegram_client import TelegramAPI
from studio_compositor import CAPTURE_INIT_SCRIPT, _touch_swipe, quality_gate
from creative_studio.editorial_product import compose, motion, probe, run, standard

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/"state"/"private-pair-v2-20261204"

READY="""() => [...document.querySelectorAll('video')].some(v=>v.currentSrc && v.readyState>=2 && !v.paused && v.videoHeight>v.videoWidth && v.getBoundingClientRect().height>100)"""
RECORD="""() => {
 const videos=[...document.querySelectorAll('video')].filter(v=>v.currentSrc&&v.readyState>=2&&!v.paused&&v.videoHeight>v.videoWidth&&v.getBoundingClientRect().height>100);
 const v=videos.find(v=>v.classList.contains('is-current'))||videos.find(v=>v.id==='playerCurrent')||videos[0];
 if(!v)throw Error('No playing portrait scene');
 const key=u=>{try{return new URL(u,location.href).pathname}catch(e){return ''}};
 const clips=[...(window.VIDEOS_DATA||[]),...(window.VIDEOS_PEXELS||[]),...(window.VIDEOS_PEXELS_DATA||[])];
 const clip=clips.find(s=>[s.url,s.url1080,s.url720].filter(Boolean).some(u=>key(u)===key(v.currentSrc)));
 return {url:clip?.url1080||v.currentSrc,playing:v.currentSrc,license:clip?.license||'',source:clip?.source||'',sourcePage:clip?.sourcePage||''};
}"""

def enter(browser,record=False):
    opts=dict(viewport={"width":430,"height":932},device_scale_factor=2,is_mobile=True,has_touch=True,locale="ru-RU")
    if record: opts.update(record_video_dir=str(OUT/"recordings"),record_video_size={"width":430,"height":932})
    c=browser.new_context(**opts)
    c.add_init_script(CAPTURE_INIT_SCRIPT)
    page=c.new_page()
    page.goto("https://yoursanctuary.ru/",wait_until="domcontentloaded",timeout=60000)
    page.wait_for_timeout(1800)
    ru=page.locator("button[data-lang='ru']").first
    if ru.is_visible(): ru.click(timeout=5000)
    entry=page.locator("#enterBtn").first
    if entry.is_visible(): entry.click(timeout=8000)
    else: _touch_swipe(c.new_cdp_session(page),page,720,240,settle=2200)
    page.wait_for_function(READY,timeout=35000)
    return c,page

def capture():
    with sync_playwright() as p:
        browser=p.chromium.launch(headless=True,args=["--no-sandbox","--disable-dev-shm-usage","--autoplay-policy=no-user-gesture-required"])
        try:
            c,page=enter(browser,record=True)
            video=page.video
            first=page.evaluate(RECORD)
            page.wait_for_timeout(600)
            page.screenshot(path=str(OUT/"hero.png"))
            page.wait_for_timeout(4400)
            c.close()
            recording=Path(video.path())
            d=float(probe(recording)["format"]["duration"])
            if d<4.2: raise RuntimeError("Screen recording too short")
            run("ffmpeg","-v","error","-y","-ss",str(max(0,d-4.0)),"-i",str(recording),"-t","3.6","-an","-vf","fps=30","-c:v","libx264","-pix_fmt","yuv420p",str(OUT/"screen.mp4"))
            c,page=enter(browser)
            client=c.new_cdp_session(page)
            other=None
            for _ in range(5):
                _touch_swipe(client,page,720,240,settle=1800)
                page.wait_for_function(READY,timeout=20000)
                candidate=page.evaluate(RECORD)
                if candidate["playing"]!=first["playing"] and candidate["url"]!=first["url"]:
                    other=candidate
                    page.screenshot(path=str(OUT/"support.png"))
                    break
            c.close()
            if not other: raise RuntimeError("Distinct second live scene not available")
        finally:
            browser.close()
    return other

def download(record):
    url=record["url"]; parsed=urlsplit(url)
    if parsed.scheme!="https" or parsed.hostname!="s3.twcstorage.ru" or not parsed.path.startswith("/digital-sanctuary/"):
        raise RuntimeError("Unverified live media origin")
    # Source provenance from the live registry, private preview only.
    # No claim of clearance for public redistribution.
    if not record["sourcePage"] or not any(x in record["license"].lower() for x in ("pexels","pixabay")):
        raise RuntimeError("Scene license provenance missing")
    target=OUT/"scene.mp4"
    with requests.get(url,stream=True,timeout=(10,40),allow_redirects=False) as r:
        r.raise_for_status()
        if r.status_code!=200: raise RuntimeError("Unexpected source response")
        total=0
        with target.open("wb") as f:
            for chunk in r.iter_content(65536):
                total+=len(chunk)
                if total>35_000_000: raise RuntimeError("Source exceeds size limit")
                f.write(chunk)
    return target

def technical_review():
    for file in ("hero.png","support.png"):
        with Image.open(OUT/file) as im:
            st=ImageStat.Stat(im.convert("L"))
            if st.mean[0]<8 or st.stddev[0]<8: raise RuntimeError("Blank source screenshot")
    report=quality_gate(OUT/"photo.jpg")
    if not report["ok"]: raise RuntimeError("Photo QC: "+str(report["problems"]))
    # Require moving content in both three-second real footage sections.
    for sec in (2.5,4.5,5.5,7.5,8.8):
        run("ffmpeg","-v","error","-y","-ss",str(sec),"-i",str(OUT/"video.mp4"),"-frames:v","1",str(OUT/f"qc-{sec}.jpg"))
    for a,b in ((2.5,4.5),(5.5,7.5)):
        if (OUT/f"qc-{a}.jpg").read_bytes()==(OUT/f"qc-{b}.jpg").read_bytes():
            raise RuntimeError("Frozen footage")
    audio=subprocess_audio()
    print("TECHNICAL_QC_OK",json.dumps({"photo":report,"audio":audio},ensure_ascii=False),flush=True)

def subprocess_audio():
    import subprocess,re
    p=subprocess.run(["ffmpeg","-hide_banner","-i",str(OUT/"video.mp4"),"-vn","-af","volumedetect","-f","null","-"],capture_output=True,text=True,timeout=90,check=True)
    m=re.search(r"mean_volume: (-?[\d.]+) dB",p.stderr)
    if not m or float(m.group(1)) < -40: raise RuntimeError("Audio too quiet")
    return float(m.group(1))

def main():
    raise RuntimeError("Owner rejected this pair: delivery and publication prohibited")
    if env("GITHUB_REF_NAME")!="main" or env("GITHUB_RUN_ATTEMPT")!="1" or env("YS_ACTIONS_ZERO_COST")!="true":
        raise RuntimeError("One-time main run and verified zero cost required")
    standard()
    OUT.mkdir(parents=True,exist_ok=True)
    logo=load_approved_logo()
    record=capture()
    scene=download(record)
    compose([{"path":str(OUT/"hero.png")},{"path":str(OUT/"support.png")}],OUT/"photo.jpg","Вне привычного ритма","ru",logo,composition=1)
    motion(OUT/"screen.mp4",OUT/"video.mp4","Другой взгляд",secondary=scene,rights_verified=True)
    technical_review()
    # Owner specifically requested the new private pair without prior approval.
    # This is a preview, not an artistic approval or authorization to publish.
    tg=TelegramAPI(env("TG_BOT_TOKEN"),"",env("TG_ADMIN_CHAT_ID"))
    admin=tg.admin_chat_id
    if not admin.isdecimal() or not tg.token: raise RuntimeError("Private administrator required")
    chat=tg.get_chat(admin)
    if chat.get("type")!="private" or str(chat.get("id"))!=admin: raise RuntimeError("Private administrator required")
    media=[
      {"type":"photo","media":"attach://photo","caption":"Вне привычного ритма.\n\nYOURSANCTUARY — пространство визуальных историй. Природа, свет и движение.\n\nhttps://yoursanctuary.ru/"},
      {"type":"video","media":"attach://video","caption":"Другой взгляд.\n\nОт первого кадра к следующему. У каждого пространства свой ритм.\n\nhttps://yoursanctuary.ru/","supports_streaming":True}
    ]
    with (OUT/"photo.jpg").open("rb") as a,(OUT/"video.mp4").open("rb") as b:
        result=tg.api_call("sendMediaGroup",{"chat_id":admin,"media":json.dumps(media,ensure_ascii=False)},files={"photo":("photo.jpg",a,"image/jpeg"),"video":("video.mp4",b,"video/mp4")},timeout=100)
    if not isinstance(result,list) or len(result)!=2 or any(not x.get("message_id") or str(x.get("chat",{}).get("id"))!=admin or x["chat"].get("type")!="private" for x in result) or not result[0].get("photo") or not result[1].get("video"):
        raise RuntimeError("Delivery unconfirmed")
    print("PRIVATE_PAIR_V2_DELIVERED",result[0]["message_id"],result[1]["message_id"],flush=True)

if __name__=="__main__": main()
