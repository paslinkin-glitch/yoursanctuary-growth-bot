"""One-time private motion preview from pinned storyboard media, independent of PWA hosting."""
import hashlib,json,re,subprocess,time
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import requests
from playwright.sync_api import sync_playwright
from brand_overlay import load_approved_logo
from config import env
from telegram_client import TelegramAPI
from creative_studio.editorial_product import standard

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/"state"/"owner-light-pair"
BASE="https://s3.twcstorage.ru/digital-sanctuary/"
# Verified mapping from storyboardOrder in pinned commit b8f54330.
SOURCES=[
 (2,"5473790","story14/ys14-02-5473790.mp4"),
 (3,"31808047","story14/ys14-03-31808047.mp4"),
 (5,"36687354","pexels/px-15-36687354.mp4"),
 (8,"17701266","pexels/px-14-17701266.mp4"),
 (17,"40531225","story14/ys14-16-40531225.mp4"),
]
def run(*args,timeout=180):
    r=subprocess.run(args,capture_output=True,text=True,timeout=timeout)
    if r.returncode:raise RuntimeError(str(args[0])+": "+r.stderr[-1800:])
    return r.stdout
def probe(p):
    return json.loads(run("ffprobe","-v","error","-show_format","-show_streams","-of","json",str(p)))
def fetch(item):
    scene,vid,rel=item;dest=OUT/f"scene-{scene:02}.mp4"
    for tier in ("1080","720"):
        url=BASE+"mp4-"+tier+"-"+rel
        for attempt in range(2):
            try:
                with requests.get(url,timeout=(10,35),stream=True,allow_redirects=False) as r:
                    if r.status_code!=200:raise RuntimeError("HTTP "+str(r.status_code))
                    total=0
                    with dest.open("wb") as f:
                        for chunk in r.iter_content(65536):
                            total+=len(chunk)
                            if total>40_000_000:raise RuntimeError("Media limit")
                            f.write(chunk)
                p=probe(dest);v=next(s for s in p["streams"] if s["codec_type"]=="video")
                if v["height"]/v["width"]<1.5 or float(p["format"]["duration"])<3.2:raise RuntimeError("Invalid portrait source")
                print("SOURCE_OK",scene,tier,flush=True)
                return dest,{"scene":scene,"url":url,"source":"https://www.pexels.com/video/"+vid+"/","license":"Pexels License","sha256":hashlib.sha256(dest.read_bytes()).hexdigest()}
            except Exception as e:
                print("SOURCE_RETRY",scene,tier,attempt,type(e).__name__,str(e)[:150],flush=True)
                dest.unlink(missing_ok=True);time.sleep(1)
    raise RuntimeError(f"Scene {scene} unavailable in both approved tiers")
def overlays():
    import shutil
    logo,digest=load_approved_logo();logo.save(OUT/"logo.png")
    shutil.copyfile(ROOT/"assets/fonts/Manrope-Light.ttf",OUT/"sans.ttf")
    serif=ROOT/"assets/fonts/CormorantGaramond-Regular.ttf"
    shutil.copyfile(serif if serif.exists() else ROOT/"assets/fonts/Manrope-Light.ttf",OUT/"serif.ttf")
    (OUT/"titles.html").write_text("""<!doctype html><meta charset=utf-8><style>
@font-face{font-family:S;src:url(serif.ttf)}@font-face{font-family:M;src:url(sans.ttf)}
*{box-sizing:border-box}body{margin:0;width:1080px;height:1920px;background:transparent;color:#f3eee3;font-family:M}.layer{position:absolute;inset:0;display:none}.active{display:block}.opening{background:linear-gradient(180deg,#151a1780,transparent 42%,transparent 70%,#14191640)}.top{position:absolute;left:86px;top:155px;font-size:22px;letter-spacing:4px}.title{position:absolute;left:82px;top:285px;font:400 102px/1.04 S;letter-spacing:-2px;text-shadow:0 4px 24px #0008}.line{position:absolute;left:86px;top:250px;width:72px;height:2px;background:#f2ead8}.middle{background:linear-gradient(0deg,#10181394,transparent 44%)}.middle .title{top:auto;bottom:235px;font-size:80px}.finish{background:radial-gradient(ellipse at center,#111b1995,transparent 72%)}.lock{position:absolute;inset:0;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:20px;text-shadow:0 2px 18px #111}.lock img{width:64px;height:64px;object-fit:contain}.lock b{font:400 56px S;letter-spacing:3px}.lock small{font-size:26px;letter-spacing:2px}</style>
<div id=opening class="layer opening"><div class=top>YOURSANCTUARY</div><div class=line></div><div class=title>Тишина<br>между<br>деревьями</div></div>
<div id=middle class="layer middle"><div class=title>Свет<br>за туманом</div></div>
<div id=finish class="layer finish"><div class=lock><img src=logo.png><b>YOURSANCTUARY</b><small>yoursanctuary.ru</small></div></div>""",encoding="utf-8")
    with sync_playwright() as p:
        b=p.chromium.launch(headless=True,args=["--no-sandbox","--disable-dev-shm-usage"])
        try:
            page=b.new_page(viewport={"width":1080,"height":1920})
            page.goto((OUT/"titles.html").as_uri(),wait_until="load")
            page.evaluate("async()=>{await document.fonts.ready;await document.querySelector('img').decode()}")
            for name in ("opening","middle","finish"):
                page.evaluate("n=>{document.querySelectorAll('.layer').forEach(e=>e.classList.toggle('active',e.id===n))}",name)
                page.screenshot(path=str(OUT/(name+".png")),omit_background=True)
        finally:b.close()
    return digest
def render(clips):
    score=OUT/"score.wav"
    run("node","--input-type=module","-e","import {composeScore} from "+json.dumps((ROOT/"creative_studio/score.mjs").as_uri())+"; await composeScore(process.argv[1]);",str(score))
    # 5 moving shots, 2.4 s each, 0.5 s dissolves, precisely 10 s.
    graph=[]
    for i in range(5):
        graph.append(f"[{i}:v]trim=start=0.35:duration=2.4,setpts=PTS-STARTPTS,scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,setsar=1,fps=30,settb=AVTB,format=yuv444p[v{i}]")
    last="v0"
    for i in range(1,5):
        out=f"x{i}";graph.append(f"[{last}][v{i}]xfade=transition=fade:duration=0.5:offset={1.9*i:.1f}[{out}]");last=out
    # Transparent browser-rendered typography enters and leaves independently of footage.
    graph.extend(["[5:v]format=rgba,fade=t=in:st=0:d=0.4:alpha=1,fade=t=out:st=1.55:d=0.55:alpha=1[t0]",
                  "[6:v]format=rgba,fade=t=in:st=3.5:d=0.6:alpha=1,fade=t=out:st=5.5:d=0.55:alpha=1[t1]",
                  "[7:v]format=rgba,fade=t=in:st=8.05:d=0.65:alpha=1[t2]",
                  "[x4][t0]overlay=x=0:y='40*(1-min(t/0.7,1))':enable='lt(t,2.1)':shortest=1[c0]",
                  "[c0][t1]overlay=x=0:y='28*(1-min(max(t-3.5,0)/0.7,1))':enable='between(t,3.5,6.05)':shortest=1[c1]",
                  "[c1][t2]overlay=enable='gte(t,8.05)':shortest=1,format=yuv420p[out]"])
    args=["ffmpeg","-v","error","-y"]
    for clip in clips:args+=["-i",str(clip)]
    for name in ("opening","middle","finish"):args+=["-loop","1","-framerate","30","-i",str(OUT/(name+".png"))]
    args+=["-i",str(score),"-filter_complex_threads","1","-filter_complex",";".join(graph),"-map","[out]","-map","8:a:0","-t","10","-c:v","libx264","-preset","fast","-crf","19","-pix_fmt","yuv420p","-c:a","aac","-b:a","192k","-af","loudnorm=I=-17:TP=-1.5:LRA=8","-movflags","+faststart",str(OUT/"motion.mp4")]
    run(*args,timeout=240)
def qc():
    p=OUT/"motion.mp4";d=probe(p);v=next(x for x in d["streams"] if x["codec_type"]=="video");a=next(x for x in d["streams"] if x["codec_type"]=="audio")
    if (v["width"],v["height"],v["avg_frame_rate"])!=(1080,1920,"30/1") or abs(float(d["format"]["duration"])-10)>.08 or a["codec_name"]!="aac" or p.stat().st_size>=50_000_000:raise RuntimeError("Video QC")
    run("ffmpeg","-v","error","-xerror","-i",str(p),"-f","null","-")
    r=subprocess.run(["ffmpeg","-hide_banner","-i",str(p),"-vn","-af","volumedetect","-f","null","-"],capture_output=True,text=True,timeout=60,check=True)
    m=re.search(r"mean_volume: (-?[\d.]+) dB",r.stderr)
    if not m or float(m.group(1)) < -35:raise RuntimeError("Silent video")
    print("MOTION_QC_OK",hashlib.sha256(p.read_bytes()).hexdigest(),float(m.group(1)),flush=True)
    run("ffmpeg","-v","error","-y","-i",str(p),"-vf","fps=1/2,scale=270:480,tile=5x1","-frames:v","1",str(OUT/"contact.jpg"))
    return p

def photo_render(clip):
    from PIL import Image, ImageStat
    run("ffmpeg","-v","error","-y","-ss","2.2","-i",str(clip),"-frames:v","1","-vf","scale=1080:1350:force_original_aspect_ratio=increase,crop=1080:1350",str(OUT/"photo-source.jpg"))
    # Match the editable Figma title frame, using actual scene 05 rather than placeholder imagery.
    (OUT/"photo.html").write_text("""<!doctype html><meta charset=utf-8><style>
@font-face{font-family:S;src:url(serif.ttf)}@font-face{font-family:M;src:url(sans.ttf)}
*{box-sizing:border-box}body{margin:0;width:1080px;height:1350px;background:#192621 url(photo-source.jpg) center/cover no-repeat;color:#f3eee3;font-family:M}
.shade{position:absolute;inset:0;background:linear-gradient(180deg,rgba(15,24,19,.58),transparent 25%,transparent 40%,rgba(12,20,17,.72) 100%)}
.brand{position:absolute;left:88px;top:110px;font-size:27px;letter-spacing:4px;display:flex;gap:22px;align-items:center}.brand img{width:45px;height:45px;object-fit:contain}
.head{position:absolute;left:88px;bottom:230px;font:400 112px/.98 S;letter-spacing:-2px;text-shadow:0 2px 20px #14201988}
.foot{position:absolute;left:88px;bottom:97px;font-size:26px;letter-spacing:1px}.rule{position:absolute;left:88px;bottom:159px;width:66px;height:1px;background:#f3eee3}
</style><div class=shade></div><div class=brand><img src=logo.png>YOURSANCTUARY</div><div class=head>Свет<br>за туманом</div><div class=rule></div><div class=foot>yoursanctuary.ru</div>""",encoding="utf-8")
    with sync_playwright() as p:
        b=p.chromium.launch(headless=True,args=["--no-sandbox","--disable-dev-shm-usage"])
        try:
            page=b.new_page(viewport={"width":1080,"height":1350})
            page.goto((OUT/"photo.html").as_uri(),wait_until="load")
            page.evaluate("async()=>{await document.fonts.ready;await document.querySelector('img').decode()}")
            page.screenshot(path=str(OUT/"photo.jpg"),type="jpeg",quality=95)
        finally:b.close()
    with Image.open(OUT/"photo.jpg") as im:
        if im.size!=(1080,1350) or ImageStat.Stat(im.convert("L")).stddev[0]<8:raise RuntimeError("Photo QC failed")
    print("PHOTO_QC_OK",hashlib.sha256((OUT/"photo.jpg").read_bytes()).hexdigest(),flush=True)
    return OUT/"photo.jpg"

def main():
    if env("GITHUB_REF_NAME")!="main" or env("GITHUB_RUN_ATTEMPT")!="1" or env("YS_ACTIONS_ZERO_COST")!="true":raise RuntimeError("One-time zero-cost main required")
    OUT.mkdir(parents=True,exist_ok=True)
    revision=standard()
    journey=json.loads((ROOT/"creative_studio/PATH_20.json").read_text())
    if journey["pwa_commit"]!="b8f54330bc467cc4307bc8cb5bca22bf1f92a92e" or journey["scene_count"]!=20:raise RuntimeError("Storyboard changed")
    with ThreadPoolExecutor(max_workers=3) as pool: assets=list(pool.map(fetch,SOURCES))
    if len(set(x[1]["sha256"] for x in assets))!=5:raise RuntimeError("Duplicate media")
    brand=overlays();photo=photo_render(assets[2][0]);render([x[0] for x in assets]);p=qc()
    (OUT/"provenance.json").write_text(json.dumps({"sources":[x[1] for x in assets],"brand":brand,"standard":revision,"type":"cinematic motion preview without device or UI","artistic_review":"pending","music":"original studio score","figma":"https://www.figma.com/design/iMZYNI295bgqEbcZHwI8bv","canva_asset":"VAHcv1-YDkU","canva_use":"source preparation; not Canva final export"},ensure_ascii=False,indent=2))
    tg=TelegramAPI(env("TG_BOT_TOKEN"),"",env("TG_ADMIN_CHAT_ID"))
    admin=tg.admin_chat_id
    if not admin.isdecimal() or not tg.token:raise RuntimeError("Private administrator missing")
    chat=tg.get_chat(admin)
    if chat.get("type")!="private" or str(chat.get("id"))!=admin:raise RuntimeError("Private administrator required")
    # Atomic media group: one photo and one video in the authenticated private chat.
    media=[{"type":"photo","media":"attach://photo","caption":"YOURSANCTUARY — Свет за туманом. Личный визуальный предпросмотр."},{"type":"video","media":"attach://video","caption":"Тишина между деревьями · 10 секунд · 5 подлинных сцен. Оригинальный звук проморолика. Личный предпросмотр, не для публикации.","supports_streaming":True,"width":1080,"height":1920,"duration":10}]
    with photo.open("rb") as jpg,p.open("rb") as mp4:
        result=tg.api_call("sendMediaGroup",{"chat_id":admin,"media":json.dumps(media,ensure_ascii=False)},files={"photo":("YOURSANCTUARY_Light.jpg",jpg,"image/jpeg"),"video":("YOURSANCTUARY_Light_Motion.mp4",mp4,"video/mp4")},timeout=120)
    if not isinstance(result,list) or len(result)!=2 or not result[0].get("photo") or not result[1].get("video") or any(str(m.get("chat",{}).get("id"))!=admin or m["chat"].get("type")!="private" or not m.get("message_id") for m in result):
        raise RuntimeError("Delivery unconfirmed; do not retry automatically")
    print("PRIVATE_LIGHT_PAIR_DELIVERED",result[0]["message_id"],result[1]["message_id"],flush=True)
if __name__=="__main__":main()
