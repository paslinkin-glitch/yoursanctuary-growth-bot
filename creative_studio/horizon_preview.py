"""Horizon editorial: render-only, no delivery until actual visual review."""
import base64, hashlib, json, re, subprocess
from pathlib import Path
from urllib.parse import urlsplit
import requests
from PIL import Image
from playwright.sync_api import sync_playwright
from brand_overlay import load_approved_logo
from config import env
from creative_studio.editorial_product import standard

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/"state"/"horizon-preview"
URLS=[
"https://s3.twcstorage.ru/digital-sanctuary/mp4-1080-pexels/px-22-40384693.mp4",
"https://s3.twcstorage.ru/digital-sanctuary/mp4-1080-pexels/px-26-40346192.mp4",
"https://s3.twcstorage.ru/digital-sanctuary/mp4-1080-pexels/px-27-30830800.mp4"]
REFS=[
"https://dribbble.com/shots/27809069-Peptide-Therapy-Wellness-Mobile-App",
"https://dribbble.com/shots/26808268-Mobile-App-Design-ECG-Heart-Rate-Monitoring-UI",
"https://dribbble.com/shots/27608208-Hers-Healthcare-Mobile-App-UX",
"https://dribbble.com/shots/27507813-Hims-UI-Healthcare-Mobile-App-UX",
"https://dribbble.com/shots/27611035-Health-Analytics-Mobile-App"]
def run(*args):
    r=subprocess.run(args,capture_output=True,text=True,timeout=180)
    if r.returncode: raise RuntimeError(r.stderr[-1600:])
    return r.stdout
def download(url,path,limit=30_000_000):
    with requests.get(url,timeout=(10,35),stream=True,allow_redirects=False) as r:
        if r.status_code!=200: raise RuntimeError("Download HTTP "+str(r.status_code))
        size=0
        with path.open("wb") as f:
            for chunk in r.iter_content(65536):
                size+=len(chunk)
                if size>limit: raise RuntimeError("Source exceeds limit")
                f.write(chunk)
def refs():
    from html.parser import HTMLParser
    class Meta(HTMLParser):
        def __init__(self): super().__init__();self.url=None
        def handle_starttag(self,tag,attrs):
            a=dict(attrs)
            if tag=="meta" and a.get("property")=="og:image": self.url=a.get("content")
    for i,url in enumerate(REFS):
        try:
            r=requests.get(url,timeout=(8,15),headers={"User-Agent":"Mozilla/5.0"},allow_redirects=False)
            if r.status_code!=200: raise RuntimeError("HTTP "+str(r.status_code))
            p=Meta();p.feed(r.text)
            if not p.url or urlsplit(p.url).hostname not in {"cdn.dribbble.com","images.dribbble.com"}:raise RuntimeError("Original shot metadata unavailable")
            target=OUT/f"reference-{i}.img";download(p.url,target,12_000_000)
            with Image.open(target) as im:
                if im.width<500:raise RuntimeError("Reference too small")
                im.thumbnail((900,900));im.convert("RGB").save(OUT/f"reference-{i}.jpg",quality=83)
            print("REFERENCE_OK",i,flush=True)
        except Exception as e: print("REFERENCE_BLOCKED",i,type(e).__name__,str(e)[:120],flush=True)
def main():
    if env("GITHUB_REF_NAME")!="main" or env("YS_ACTIONS_ZERO_COST")!="true":raise RuntimeError("Zero-cost main required")
    revision=standard();OUT.mkdir(parents=True,exist_ok=True)
    refs()
    logo,digest=load_approved_logo();logo.save(OUT/"logo.png")
    import shutil
    shutil.copyfile(ROOT/"assets/fonts/Manrope-Light.ttf",OUT/"manrope.ttf")
    for i,url in enumerate(URLS):
        f=OUT/f"clip{i}.mp4";download(url,f)
        p=json.loads(run("ffprobe","-v","error","-show_format","-show_streams","-of","json",str(f)))
        v=next(s for s in p["streams"] if s["codec_type"]=="video")
        if v["height"]<v["width"]*1.5 or float(p["format"]["duration"])<4:raise RuntimeError("Invalid portrait source")
    run("ffmpeg","-v","error","-y","-ss","2.2","-i",str(OUT/"clip2.mp4"),"-frames:v","1",str(OUT/"scene.jpg"))
    (OUT/"layout.html").write_text("""<!doctype html><meta charset=utf-8><style>
@font-face{font-family:M;src:url(manrope.ttf)}*{box-sizing:border-box}body{margin:0;width:1080px;height:1350px;background:#171c1c;font-family:M;color:#f1ede3;overflow:hidden} .scene{position:absolute;inset:0;width:100%;height:100%;object-fit:cover;object-position:50% 44%}.shade{position:absolute;inset:0;background:linear-gradient(180deg,#10181b55 0%,transparent 22%,transparent 54%,#10181b15 67%,#10181bb8 100%)}.brand{position:absolute;left:67px;top:66px;display:flex;gap:14px;align-items:center;font-size:20px;letter-spacing:2px}.brand img{width:36px;height:36px;object-fit:contain}h1{position:absolute;left:68px;bottom:143px;font-size:56px;line-height:1.1;font-weight:400;letter-spacing:-1.8px;margin:0}footer{position:absolute;left:70px;bottom:66px;font-size:23px;letter-spacing:.3px}.end{display:none}body.motion{height:1920px;background:transparent}body.motion .scene,body.motion .shade,body.motion .brand,body.motion footer,body.motion h1{display:none}body.motion .end{display:flex;position:absolute;inset:0;align-items:center;justify-content:center;flex-direction:column;gap:20px;color:#f1ede3;background:linear-gradient(0deg,#10181b99,#10181b44);font-size:34px;letter-spacing:2px}.end img{width:58px;height:58px;object-fit:contain}.end small{font-size:25px;letter-spacing:.5px}</style><img class=scene src=scene.jpg><div class=shade></div><div class=brand><img src=logo.png>YOURSANCTUARY</div><h1>Там, где<br>заканчивается берег.</h1><footer>yoursanctuary.ru</footer><div class=end><img src=logo.png><span>YOURSANCTUARY</span><small>yoursanctuary.ru</small></div>""",encoding="utf-8")
    with sync_playwright() as p:
        b=p.chromium.launch(headless=True,args=["--no-sandbox"])
        try:
            page=b.new_page(viewport={"width":1080,"height":1350})
            page.goto((OUT/"layout.html").as_uri(),wait_until="load")
            page.evaluate("async()=>{await document.fonts.ready;await Promise.all([...document.images].map(i=>i.decode()))}")
            page.screenshot(path=str(OUT/"photo.jpg"),quality=96)
            page.set_viewport_size({"width":1080,"height":1920})
            page.evaluate("()=>document.body.classList.add('motion')")
            page.screenshot(path=str(OUT/"end.png"),omit_background=True)
        finally:b.close()
    run("node","--input-type=module","-e","import {composeScore} from "+json.dumps((ROOT/"creative_studio/score.mjs").as_uri())+"; await composeScore(process.argv[1]);",str(OUT/"score.wav"))
    base="scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,fps=30,setsar=1,format=yuv420p"
    graph=(f"[0:v]trim=start=0.5:duration=3.5,setpts=PTS-STARTPTS,{base}[a];"
           f"[1:v]trim=start=1:duration=3.5,setpts=PTS-STARTPTS,{base}[b];"
           f"[2:v]trim=start=0.5:duration=4,setpts=PTS-STARTPTS,{base}[c];"
           "[a][b]xfade=transition=fade:duration=0.5:offset=3[ab];"
           "[ab][c]xfade=transition=fade:duration=0.5:offset=6[abc];"
           "[3:v]format=rgba,fade=t=in:st=8.2:d=0.6:alpha=1[mark];"
           "[abc][mark]overlay=enable='gte(t,8.2)':shortest=1,format=yuv420p[out]")
    run("ffmpeg","-v","error","-y","-i",str(OUT/"clip0.mp4"),"-i",str(OUT/"clip1.mp4"),"-i",str(OUT/"clip2.mp4"),"-loop","1","-framerate","30","-i",str(OUT/"end.png"),"-i",str(OUT/"score.wav"),"-filter_complex_threads","1","-filter_complex",graph,"-map","[out]","-map","4:a:0","-t","10","-c:v","libx264","-preset","fast","-crf","19","-pix_fmt","yuv420p","-c:a","aac","-b:a","192k","-af","loudnorm=I=-17:TP=-1.5:LRA=8","-movflags","+faststart",str(OUT/"video.mp4"))
    p=json.loads(run("ffprobe","-v","error","-show_format","-show_streams","-of","json",str(OUT/"video.mp4")))
    v=next(s for s in p["streams"] if s["codec_type"]=="video");a=next(s for s in p["streams"] if s["codec_type"]=="audio")
    if (v["width"],v["height"],v["r_frame_rate"])!=(1080,1920,"30/1") or abs(float(p["format"]["duration"])-10)>.06 or a["codec_name"]!="aac":raise RuntimeError("Video QC failed")
    run("ffmpeg","-v","error","-xerror","-i",str(OUT/"video.mp4"),"-f","null","-")
    for i,t in enumerate((.4,2.6,4.7,6.7,8.5,9.6)):
        run("ffmpeg","-v","error","-y","-ss",str(t),"-i",str(OUT/"video.mp4"),"-frames:v","1","-vf","scale=300:534",str(OUT/f"beat-{i}.jpg"))
    sheet=Image.new("RGB",(900,1068))
    for i in range(6):
        with Image.open(OUT/f"beat-{i}.jpg") as im:sheet.paste(im,(i%3*300,i//3*534))
    sheet.save(OUT/"contact.jpg",quality=85)
    for name in ("photo.jpg","video.mp4","contact.jpg"):
        print("ASSET_SHA256",name,hashlib.sha256((OUT/name).read_bytes()).hexdigest(),flush=True)
    print("RENDER_ONLY_COMPLETE",revision,digest,flush=True)
    for file in [OUT/"photo.jpg",OUT/"contact.jpg"]+sorted(OUT.glob("reference-*.jpg")):
        with Image.open(file) as im:
            import io
            im.thumbnail((720,880));buf=io.BytesIO();im.convert("RGB").save(buf,format="JPEG",quality=75)
            data=base64.b64encode(buf.getvalue()).decode()
            for i in range(0,len(data),3000):print("QC_IMAGE",file.name,i//3000,data[i:i+3000],flush=True)
if __name__=="__main__":main()
