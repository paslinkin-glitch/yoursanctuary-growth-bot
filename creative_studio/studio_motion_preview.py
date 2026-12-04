"""Render-only motion integration; no Telegram or publication code."""
import base64
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from urllib.parse import urlsplit
import requests
from PIL import Image, ImageChops
from playwright.sync_api import sync_playwright
from brand_overlay import load_approved_logo
from config import env
from creative_studio.editorial_product import standard
from creative_studio.live_product_capture import ORIGIN,CHECK,PLAYING,snapshot,verify_story,JOURNEY
from creative_studio.studio_mockup import candidate,licensed_asset
from studio_compositor import _touch_swipe

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/"state"/"studio-motion-v4"
SOURCE="""() => {
 const videos=[...document.querySelectorAll('video')].filter(v=>v.currentSrc&&v.readyState>=2&&!v.paused&&v.videoHeight>v.videoWidth&&v.getBoundingClientRect().height>100&&Number(getComputedStyle(v).opacity)>.5);
 const v=videos.find(v=>v.classList.contains('is-current'))||videos.find(v=>v.id==='playerCurrent')||videos[0];
 if(!v)throw Error('No active video');
 const key=u=>{try{return new URL(u,location.href).pathname.split('/').pop()}catch{return ''}};
 const clips=window.VIDEOS_STORYBOARD||[];
 const clip=clips.find(s=>[s.url,s.url1080,s.url720].filter(Boolean).some(u=>key(u)===key(v.currentSrc)));
 if(!clip)throw Error('Active scene not in 20-scene storyboard'); return {playing:v.currentSrc,url:clip.url1080||v.currentSrc,license:clip.license||'',sourcePage:clip.sourcePage||'',scene:clip.order||Number(clip.id.replace('story-','')),time:v.currentTime};
}"""

def run(*args,timeout=200):
    r=subprocess.run(args,capture_output=True,text=True,timeout=timeout)
    if r.returncode:raise RuntimeError(f"{args[0]} failed: {r.stderr[-1400:]}")
    return r.stdout

def probe(path):
    return json.loads(run("ffprobe","-v","error","-show_streams","-show_format","-count_frames","-of","json",str(path)))

def check(page):
    state=page.evaluate(CHECK)
    if state["obsolete"] or state["locked"] or state["maintenance"]:
        print("LIVE_CAPTURE_BLOCKED",json.dumps(state),flush=True)
        raise RuntimeError("Current live UI failed the unmodified-screen gate")
    verify_story(page)

def open_context(browser,record):
    opts=dict(viewport={"width":440,"height":956},device_scale_factor=2,is_mobile=True,has_touch=True,locale="ru-RU",service_workers="block")
    if record:opts.update(record_video_dir=str(OUT/"recordings"),record_video_size={"width":880,"height":1912})
    c=browser.new_context(**opts);page=c.new_page()
    page.goto(ORIGIN,wait_until="domcontentloaded",timeout=60000)
    page.wait_for_timeout(1800)
    ru=page.locator("button[data-lang='ru']").first
    if ru.is_visible():ru.tap(timeout=5000)
    page.wait_for_timeout(500)
    page.evaluate("document.fonts.ready")
    check(page)
    return c,page

def enter(page):
    page.locator("#enterBtn").first.tap(timeout=10000)
    page.wait_for_function(PLAYING,timeout=35000)
    page.wait_for_timeout(650)
    check(page)

def capture_motion():
    with sync_playwright() as p:
        chromium_path=p.chromium.executable_path
        browser=p.chromium.launch(headless=True,args=["--no-sandbox","--disable-dev-shm-usage","--autoplay-policy=no-user-gesture-required"])
        try:
            c,page=open_context(browser,True)
            video=page.video
            entry=snapshot(page,OUT,"entry")
            enter(page)
            first=page.evaluate(SOURCE)
            player=snapshot(page,OUT,"player")
            # The pinned clean preview stops at the end of each clip. Retain
            # the start of playback and validate the extracted frames separately.
            page.wait_for_timeout(4050)
            check(page)
            c.close()
            recording=Path(video.path())
            dur=float(probe(recording)["format"]["duration"])
            if dur<4.4:raise RuntimeError("Live screen recording too short")
            run("ffmpeg","-v","error","-y","-ss",str(max(0,dur-4.12)),"-i",str(recording),"-t","4","-vf","fps=30","-an","-c:v","libx264","-pix_fmt","yuv420p",str(OUT/"screen.mp4"))
            c,page=open_context(browser,False);enter(page)
            second=None
            client=c.new_cdp_session(page)
            for _ in range(5):
                _touch_swipe(client,page,760,260,settle=1800)
                page.wait_for_function(PLAYING,timeout=20000);check(page)
                source=page.evaluate(SOURCE)
                if source["url"]!=first["url"] and source["playing"]!=first["playing"]:
                    second=source;break
            if not second:raise RuntimeError("Distinct second live scene unavailable")
            c.close()
        finally:browser.close()
    (OUT/"capture-provenance.json").write_text(json.dumps({"entry":entry,"player":player,"scenes":[first,second]},ensure_ascii=False,indent=2),encoding="utf-8")
    return first,second,chromium_path

def download(source,name):
    url=source["url"];p=urlsplit(url)
    if p.scheme!="https" or p.hostname!="s3.twcstorage.ru" or not p.path.startswith("/digital-sanctuary/"):
        raise RuntimeError("Unverified media origin")
    if not source["sourcePage"] or not any(s in source["license"].lower() for s in ("pixabay","pexels")):
        raise RuntimeError("Source-license provenance missing")
    dest=OUT/(name+".mp4")
    with requests.get(url,stream=True,timeout=(10,35),allow_redirects=False) as r:
        if r.status_code!=200:raise RuntimeError("Source HTTP "+str(r.status_code))
        total=0
        with dest.open("wb") as f:
            for chunk in r.iter_content(65536):
                total+=len(chunk)
                if total>40_000_000:raise RuntimeError("Source size limit")
                f.write(chunk)
    return dest

def frames(source,name,n,maxheight):
    dest=OUT/"frames"/name;dest.mkdir(parents=True,exist_ok=True)
    run("ffmpeg","-v","error","-y","-i",str(source),"-vf",f"fps=30,scale=-2:{maxheight}","-frames:v",str(n),"-start_number","0","-q:v","3",str(dest/"%04d.jpg"))
    files=sorted(dest.glob("*.jpg"))
    if len(files)!=n:raise RuntimeError("Incomplete frame sequence "+name)
    if hashlib.sha256(files[5].read_bytes()).digest()==hashlib.sha256(files[-5].read_bytes()).digest():raise RuntimeError("Frozen motion source "+name)
    return len(files)

def prepare_device(asset):
    frame,aperture,box,meta=asset
    bounds=ImageChops.lighter(frame.getchannel("A"),aperture).getbbox()
    if not bounds:raise RuntimeError("Empty device")
    frame=frame.crop(bounds);aperture=aperture.crop(bounds)
    size=(round(frame.width*1600/frame.height),1600)
    frame=frame.resize(size,Image.Resampling.LANCZOS)
    aperture=aperture.resize(size,Image.Resampling.NEAREST)
    aperture_rgba=Image.new("RGBA",size,(255,255,255,0));aperture_rgba.putalpha(aperture)
    frame.save(OUT/"device.png");aperture_rgba.save(OUT/"aperture.png")
    return {"aperture":aperture.getbbox(),"asset":meta}

def verify():
    p=OUT/"motion.mp4";data=probe(p)
    v=next(s for s in data["streams"] if s["codec_type"]=="video")
    a=next(s for s in data["streams"] if s["codec_type"]=="audio")
    if (v["width"],v["height"],v["avg_frame_rate"],v.get("nb_read_frames"))!=(1080,1920,"30/1","300") or a["codec_name"]!="aac" or abs(float(data["format"]["duration"])-10)>.07 or p.stat().st_size>=50_000_000:
        raise RuntimeError("Motion technical QC failed")
    run("ffmpeg","-v","error","-xerror","-i",str(p),"-f","null","-")
    audio=subprocess.run(["ffmpeg","-hide_banner","-i",str(p),"-vn","-af","volumedetect","-f","null","-"],capture_output=True,text=True,check=True,timeout=90)
    m=re.search(r"mean_volume: (-?[\d.]+) dB",audio.stderr)
    if not m or float(m.group(1)) < -35:raise RuntimeError("Silent or too-quiet audio")
    sheet=Image.new("RGB",(900,1068))
    for i,t in enumerate((.7,2.3,4.4,5.8,7.5,9.2)):
        target=OUT/f"beat-{i}.jpg"
        run("ffmpeg","-v","error","-y","-ss",str(t),"-i",str(p),"-frames:v","1","-vf","scale=300:534",str(target))
        with Image.open(target) as im:sheet.paste(im,(i%3*300,i//3*534))
    sheet.save(OUT/"contact.jpg",quality=88)
    print("MOTION_QC_OK",json.dumps({"duration":10,"frames":300,"audio_db":float(m.group(1)),"sha256":hashlib.sha256(p.read_bytes()).hexdigest(),"artistic_review":"pending","internal_only":True}),flush=True)
    buf=io.BytesIO();sheet.thumbnail((720,880));sheet.save(buf,format="JPEG",quality=78)
    data=base64.b64encode(buf.getvalue()).decode()
    for i in range(0,len(data),3000):print("QC_IMAGE contact.jpg",i//3000,data[i:i+3000],flush=True)

def main():
    if env("GITHUB_REF_NAME")!="main" or env("YS_ACTIONS_ZERO_COST")!="true":raise RuntimeError("Verified zero-cost main required")
    OUT.mkdir(parents=True,exist_ok=True)
    revision=standard()
    manifest=env("YS_STUDIO_DEVICE_MANIFEST")
    asset=licensed_asset(manifest) if manifest else candidate()
    metadata=prepare_device(asset)
    print("MOTION_DEVICE_QC",json.dumps(metadata,ensure_ascii=False),flush=True)
    first,second,chromium_path=capture_motion()
    a=download(first,"a");b=download(second,"b")
    if hashlib.sha256(a.read_bytes()).digest()==hashlib.sha256(b.read_bytes()).digest():raise RuntimeError("Repeated scene media")
    metadata["counts"]={"screen":frames(OUT/"screen.mp4","screen",120,1600),"a":frames(a,"a",90,1920),"b":frames(b,"b",110,1920)}
    metadata["standard_sha256"]=revision
    metadata["story_route"]="test-20"
    metadata["pwa_commit"]=JOURNEY["pwa_commit"]
    metadata["soundtrack"]="original promotional preview score, not Scott Buckley in-app score"
    logo,_=load_approved_logo();logo.save(OUT/"logo.png")
    for name,source in (("sans.ttf","Manrope-Light.ttf"),("serif.ttf","CormorantGaramond-Regular.ttf")):
        shutil.copyfile(ROOT/"assets/fonts"/source,OUT/name)
    (OUT/"meta.json").write_text(json.dumps(metadata,ensure_ascii=False),encoding="utf-8")
    e=dict(os.environ,CHROMIUM_PATH=chromium_path)
    subprocess.run(["node",str(ROOT/"creative_studio/studio_motion_render.mjs"),str(OUT)],env=e,timeout=480,check=True)
    verify()

if __name__=="__main__":main()
