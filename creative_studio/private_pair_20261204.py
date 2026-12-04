"""One owner-authorized private preview: one photo + one real-motion video.
No paid API, public publication, or generated UI. A single media-group call.
"""
import json
import subprocess
from pathlib import Path
from urllib.parse import urlsplit
import requests
from PIL import Image, ImageDraw, ImageOps, ImageFont
from playwright.sync_api import sync_playwright
from brand_overlay import load_approved_logo
from config import env
from telegram_client import TelegramAPI
from studio_compositor import CAPTURE_INIT_SCRIPT, _touch_swipe

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/"state"/"private-pair-20261204"
PAPER="#FAF8F4"
INK="#2A2C28"
OLIVE="#595D46"
VOID="#161715"

def run(*args):
    return subprocess.check_output(args,stderr=subprocess.STDOUT,text=True,timeout=100)

def font(size):
    return ImageFont.truetype(str(ROOT/"assets/fonts/Manrope-Light.ttf"),size)

def brand(im, logo, xy):
    x,y=xy
    mark=logo.copy().convert("RGBA")
    mark.thumbnail((42,42),Image.Resampling.LANCZOS)
    d=ImageDraw.Draw(im)
    d.rounded_rectangle((x,y,x+60,y+60),radius=10,fill=VOID)
    im.paste(mark,(x+30-mark.width//2,y+30-mark.height//2),mark)
    d.text((x+78,y+30),"YOURSANCTUARY",font=font(26),fill=INK,anchor="lm")

def source_from_live():
    with sync_playwright() as p:
        b=p.chromium.launch(headless=True,args=["--no-sandbox","--autoplay-policy=no-user-gesture-required"])
        try:
            c=b.new_context(viewport={"width":430,"height":932},device_scale_factor=2,is_mobile=True,has_touch=True,locale="ru-RU")
            c.add_init_script(CAPTURE_INIT_SCRIPT)
            page=c.new_page()
            page.goto("https://yoursanctuary.ru/",wait_until="domcontentloaded",timeout=60000)
            page.wait_for_timeout(1800)
            ru=page.locator("button[data-lang='ru']").first
            if ru.is_visible(): ru.click(timeout=5000)
            enter=page.locator("#enterBtn").first
            if enter.is_visible(): enter.click(timeout=8000)
            else: _touch_swipe(c.new_cdp_session(page),page,720,240,settle=2200)
            page.wait_for_function("""() => [...document.querySelectorAll('video')].some(v=>v.currentSrc && v.readyState>=2 && !v.paused && v.videoHeight>v.videoWidth)""",timeout=35000)
            record=page.evaluate("""() => {
                const list=[...document.querySelectorAll('video')].filter(v=>v.currentSrc && v.readyState>=2 && !v.paused && v.videoHeight>v.videoWidth);
                const v=list.find(v=>v.classList.contains('is-current')||v.id==='playerCurrent')||list[0];
                const key=u=>{try{return new URL(u,location.href).pathname}catch(e){return ''}};
                const clips=[...(window.VIDEOS_DATA||[]),...(window.VIDEOS_PEXELS||[]),...(window.VIDEOS_PEXELS_DATA||[])];
                const clip=clips.find(s=>[s.url,s.url1080,s.url720].filter(Boolean).some(u=>key(u)===key(v.currentSrc)));
                return {url:clip?.url1080||v.currentSrc,license:clip?.license||'',source:clip?.source||'',sourcePage:clip?.sourcePage||''};
            }""")
            return record
        finally:
            b.close()

def download(record):
    url=record["url"]
    parsed=urlsplit(url)
    if parsed.scheme!="https" or parsed.hostname!="s3.twcstorage.ru" or not parsed.path.startswith("/digital-sanctuary/"):
        raise RuntimeError("Unverified live media origin")
    # Private editorial preview of the owner's live app. Public use requires
    # separate verification of the original clip and soundtrack rights.
    with requests.get(url,stream=True,timeout=(10,35),allow_redirects=False) as r:
        r.raise_for_status()
        total=0
        with (OUT/"source.mp4").open("wb") as f:
            for chunk in r.iter_content(65536):
                total+=len(chunk)
                if total>35_000_000: raise RuntimeError("Source too large")
                f.write(chunk)
    return OUT/"source.mp4"

def make_pair(src, logo):
    info=json.loads(run("ffprobe","-v","error","-show_streams","-show_format","-of","json",str(src)))
    v=next(s for s in info["streams"] if s["codec_type"]=="video")
    if v["height"]/v["width"]<1.5 or float(info["format"]["duration"])<6:
        raise RuntimeError("Need real vertical moving footage of at least six seconds")
    run("ffmpeg","-v","error","-y","-ss","2","-i",str(src),"-frames:v","1",str(OUT/"frame.png"))
    with Image.open(OUT/"frame.png") as f:
        frame=f.convert("RGB")
    # Independent cinematic editorial, not a fabricated app mockup.
    photo=Image.new("RGB",(1080,1350),PAPER)
    d=ImageDraw.Draw(photo)
    brand(photo,logo,(68,64))
    d.text((68,185),"Свет между",font=font(74),fill=INK)
    d.text((68,273),"кадрами.",font=font(74),fill=INK)
    d.rectangle((68,407,1012,1168),fill=OLIVE)
    # A real scene is the hero; crop only for the photograph, not UI.
    image=ImageOps.fit(frame,(710,761),Image.Resampling.LANCZOS,centering=(.5,.48))
    photo.paste(image,(68,407))
    d.text((803,450),"01",font=font(47),fill=PAPER)
    d.text((803,523),"ВЗГЛЯД",font=font(19),fill=PAPER)
    d.line((803,563,971,563),fill=PAPER,width=1)
    d.text((68,1255),"yoursanctuary.ru",font=font(29),fill=INK,anchor="lm")
    d.text((1012,1255),"VISUAL EDITORIAL",font=font(20),fill=INK,anchor="rm")
    photo.save(OUT/"photo.jpg",quality=96,subsampling=0)
    # Moving original clip with an independently typeset caption, then logo.
    overlay=Image.new("RGBA",(1080,1920),(0,0,0,0))
    draw=ImageDraw.Draw(overlay)
    draw.rounded_rectangle((62,1200,1018,1500),radius=3,fill=(22,23,21,162))
    draw.text((96,1244),"Пространство",font=font(66),fill=PAPER)
    draw.text((96,1328),"вне шума.",font=font(66),fill=PAPER)
    overlay.save(OUT/"type.png")
    end=Image.new("RGB",(1080,1920),PAPER)
    brand(end,logo,(68,817))
    ImageDraw.Draw(end).text((146,935),"yoursanctuary.ru",font=font(35),fill=INK)
    end.save(OUT/"end.png")
    graph=("[0:v]trim=duration=6,setpts=PTS-STARTPTS,fps=30,scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,setsar=1,format=yuv420p[real];"
           "[1:v]format=rgba,fade=t=in:st=0.3:d=0.8:alpha=1,fade=t=out:st=4.8:d=0.8:alpha=1[title];"
           "[real][title]overlay=shortest=1,format=yuv420p[first];"
           "[2:v]trim=duration=4,setpts=PTS-STARTPTS,fps=30,setsar=1,format=yuv420p[last];"
           "[first][last]xfade=transition=fade:duration=0.7:offset=5.3,tpad=stop_mode=clone:stop_duration=0.7,trim=duration=10,format=yuv420p[out]")
    run("ffmpeg","-v","error","-y","-i",str(src),"-loop","1","-framerate","30","-i",str(OUT/"type.png"),
        "-loop","1","-framerate","30","-i",str(OUT/"end.png"),"-filter_complex_threads","1","-filter_complex",graph,
        "-map","[out]","-an","-t","10","-r","30","-c:v","libx264","-preset","fast","-crf","19","-movflags","+faststart",str(OUT/"video.mp4"))
    check=json.loads(run("ffprobe","-v","error","-show_streams","-show_format","-of","json",str(OUT/"video.mp4")))
    s=next(s for s in check["streams"] if s["codec_type"]=="video")
    if (s["width"],s["height"],s["r_frame_rate"])!=(1080,1920,"30/1") or abs(float(check["format"]["duration"])-10)>.06:
        raise RuntimeError("Video format validation failed")
    run("ffmpeg","-v","error","-xerror","-i",str(OUT/"video.mp4"),"-f","null","-")
    if Image.open(OUT/"photo.jpg").size!=(1080,1350): raise RuntimeError("Photo format validation failed")

def main():
    raise RuntimeError("Owner rejected this pair: delivery and publication prohibited")
    if env("GITHUB_REF_NAME")!="main" or env("GITHUB_RUN_ATTEMPT")!="1" or env("YS_ACTIONS_ZERO_COST")!="true":
        raise RuntimeError("One-time main run and zero-cost verification required")
    standard=(ROOT/"creative_studio/BRAND_V65.md").read_text(encoding="utf-8")
    if not standard.strip(): raise RuntimeError("Art direction missing")
    OUT.mkdir(parents=True,exist_ok=True)
    tg=TelegramAPI(env("TG_BOT_TOKEN"),"",env("TG_ADMIN_CHAT_ID"))
    admin=tg.admin_chat_id
    if not admin.isdecimal(): raise RuntimeError("Private admin required")
    chat=tg.get_chat(admin)
    if chat.get("type")!="private" or str(chat.get("id"))!=admin: raise RuntimeError("Private admin required")
    logo,digest=load_approved_logo()
    record=source_from_live()
    make_pair(download(record),logo)
    media=[
      {"type":"photo","media":"attach://photo","caption":"Свет между кадрами.\n\nПрирода в цифровом пространстве. В YOURSANCTUARY внимание остаётся на изображении.\n\nhttps://yoursanctuary.ru/"},
      {"type":"video","media":"attach://video","caption":"Пространство вне шума.\n\nОдин кадр сменяет другой. Свет и движение становятся частью истории.\n\nhttps://yoursanctuary.ru/","supports_streaming":True}
    ]
    # One atomic delivery attempt; never retry ambiguous Telegram writes.
    with (OUT/"photo.jpg").open("rb") as a,(OUT/"video.mp4").open("rb") as b:
        result=tg.api_call("sendMediaGroup",{"chat_id":admin,"media":json.dumps(media,ensure_ascii=False)},
                           files={"photo":("photo.jpg",a,"image/jpeg"),"video":("video.mp4",b,"video/mp4")},timeout=100)
    if not isinstance(result,list) or len(result)!=2 or any(not x.get("message_id") or str(x.get("chat",{}).get("id"))!=admin or x["chat"].get("type")!="private" for x in result) or not result[0].get("photo") or not result[1].get("video"):
        raise RuntimeError("Delivery unconfirmed")
    print("PRIVATE_PAIR_DELIVERED",result[0]["message_id"],result[1]["message_id"],flush=True)

if __name__=="__main__": main()
