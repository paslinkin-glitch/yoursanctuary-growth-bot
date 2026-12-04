"""Browser-rendered social product artwork and real-motion previews.
No fabricated device, no external network, no automatic publication.
"""
from pathlib import Path
import hashlib
import json
import shutil
import subprocess
import tempfile
from PIL import Image
from brand_overlay import load_approved_logo

ROOT = Path(__file__).resolve().parents[1]
STUDIO = Path(__file__).resolve().parent

def standard():
    raw=(STUDIO/"BRAND_V65.md").read_bytes()
    if not raw.strip(): raise RuntimeError("Canonical art direction missing")
    return hashlib.sha256(raw).hexdigest()

def prepare(directory,approved):
    logo,digest=approved
    logo.save(directory/"logo.png")
    shutil.copyfile(ROOT/"assets/fonts/Manrope-Light.ttf",directory/"manrope.ttf")
    return digest

def compose(screens,out_path,headline,language,approved_logo,composition=0):
    """Actual UI screenshot artwork; these are unframed screens, not phone mockups."""
    from playwright.sync_api import sync_playwright
    revision=standard()
    if approved_logo is None or not screens:
        raise ValueError("Real screenshots and approved logo required")
    sources=[Path(item["path"]) for item in screens[:2]]
    for source in sources:
        with Image.open(source) as im:
            im.verify()
        with Image.open(source) as im:
            if im.width<390 or im.height<800 or im.height/im.width<1.6:
                raise ValueError("Original portrait capture required")
    if len(sources)==2 and sources[0].read_bytes()==sources[1].read_bytes():
        sources=sources[:1]
    out_path=Path(out_path).resolve()
    out_path.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory() as folder:
        temp=Path(folder)
        digest=prepare(temp,approved_logo)
        shutil.copyfile(STUDIO/"browser_product.html",temp/"index.html")
        for name,source in zip(("hero.png","support.png"),sources if len(sources)==2 else sources*2):
            with Image.open(source) as im:
                im.convert("RGB").save(temp/name)
        with sync_playwright() as p:
            browser=p.chromium.launch(headless=True,args=["--no-sandbox","--disable-dev-shm-usage"])
            try:
                page=browser.new_page(viewport={"width":1080,"height":1350},device_scale_factor=1)
                page.goto((temp/"index.html").as_uri(),wait_until="load")
                boxes=page.evaluate("args => window.configure(args)",{"headline":headline or ("Войти в тишину" if language=="ru" else "Enter the quiet"),"composition":int(composition),"single":len(sources)==1})
                page.screenshot(path=str(out_path),type="jpeg",quality=96)
            finally:
                browser.close()
    with Image.open(out_path) as im:
        if im.size!=(1080,1350): raise RuntimeError("Unexpected photo format")
    return {"design":"browser-editorial-product-v2","brand":{"sha256":digest,"source":"approved_png"},
            "standard_sha256":revision,"layout":{"align":"left","composition":composition,"screen_boxes":boxes,
            "source_frames":[str(p) for p in sources],"device":"none — authentic unframed UI artwork"},
            "artistic_review":"pending"}

def run(*args):
    return subprocess.check_output(args,stderr=subprocess.STDOUT,text=True,timeout=240)

def probe(path):
    return json.loads(run("ffprobe","-v","error","-show_format","-show_streams","-of","json",str(path)))

def motion(source,output,headline,*,secondary=None,height=1920,rights_verified=False):
    """Preview only. First input is genuine screen recording, second real scene footage."""
    from playwright.sync_api import sync_playwright
    standard()
    if not rights_verified or secondary is None:
        raise ValueError("Two distinct rights-cleared sources required: live screen recording and scene footage")
    if height!=1920: raise ValueError("Motion v2 is vertical 9:16")
    source=Path(source).resolve(); secondary=Path(secondary).resolve(); output=Path(output).resolve()
    if source==secondary or output in (source,secondary) or output.suffix.lower()!=".mp4":
        raise ValueError("Distinct real sources and MP4 output required")
    if hashlib.sha256(source.read_bytes()).digest()==hashlib.sha256(secondary.read_bytes()).digest():
        raise ValueError("Repeated source")
    for clip in (source,secondary):
        p=probe(clip)
        v=next(x for x in p["streams"] if x["codec_type"]=="video")
        if v["height"]/v["width"]<1.5 or float(p["format"]["duration"])<3.2:
            raise ValueError("Each source must contain at least 3.2 seconds of portrait motion")
    output.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory() as folder:
        temp=Path(folder)
        prepare(temp,load_approved_logo())
        (temp/"motion.html").write_text("""<!doctype html><meta charset=utf-8><style>
@font-face{font-family:M;src:url(manrope.ttf)}*{box-sizing:border-box}body{margin:0;width:1080px;height:1920px;background:radial-gradient(ellipse at 65% 50%,#c7c9bd,#faf8f4 76%);font-family:M;color:#2a2c28}main{position:absolute;inset:0;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:38px}img{width:64px;height:64px;object-fit:contain;padding:8px;background:#161715;border-radius:12px}h1{font-size:74px;font-weight:400;text-align:center;max-width:900px;line-height:1.13;letter-spacing:-2px;margin:0}p{font-size:28px;margin:0}body.end h1{font-size:43px;letter-spacing:1px}body:not(.end) p{display:none}</style><main><img src=logo.png><h1></h1><p>yoursanctuary.ru</p></main>""",encoding="utf-8")
        with sync_playwright() as p:
            browser=p.chromium.launch(headless=True,args=["--no-sandbox"])
            try:
                page=browser.new_page(viewport={"width":1080,"height":1920})
                page.goto((temp/"motion.html").as_uri(),wait_until="load")
                page.evaluate("async t=>{document.querySelector('h1').textContent=t;await document.fonts.ready;await document.querySelector('img').decode()}",headline or "Войти в тишину")
                page.screenshot(path=str(temp/"intro.png"))
                page.evaluate("()=>{document.body.classList.add('end');document.querySelector('h1').textContent='YOURSANCTUARY'}")
                page.screenshot(path=str(temp/"end.png"))
            finally:
                browser.close()
        score=temp/"score.wav"
        run("node","--input-type=module","-e","import {composeScore} from "+json.dumps((STUDIO/"score.mjs").as_uri())+"; await composeScore(process.argv[1]);",str(score))
        base="fps=30,setsar=1,format=yuv420p"
        graph=(
          "[0:v]trim=duration=2,setpts=PTS-STARTPTS,"+base+",fade=t=in:st=0:d=0.35[intro];"
          "[1:v]trim=duration=3,setpts=PTS-STARTPTS,fps=30,scale=600:1280:force_original_aspect_ratio=decrease:force_divisible_by=2,pad=600:1280:(ow-iw)/2:(oh-ih)/2:color=0x161715,setsar=1[screen];"
          "color=c=0xF1EDE3:s=1080x1920:r=30:d=3[bg];"
          "[bg][screen]overlay=x='(W-w)/2':y='(H-h)/2+140*pow(max(0,1-t),3)':shortest=1,format=yuv420p[reveal];"
          "[2:v]trim=duration=3,setpts=PTS-STARTPTS,scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,"+base+",fade=t=in:st=0:d=0.25[scene];"
          "[3:v]trim=duration=2,setpts=PTS-STARTPTS,"+base+"[end];"
          "[intro][reveal][scene][end]concat=n=4:v=1:a=0[out]"
        )
        run("ffmpeg","-v","error","-y","-loop","1","-framerate","30","-i",str(temp/"intro.png"),
            "-i",str(source),"-i",str(secondary),"-loop","1","-framerate","30","-i",str(temp/"end.png"),"-i",str(score),
            "-filter_complex_threads","1","-filter_complex",graph,"-map","[out]","-map","4:a:0","-t","10",
            "-c:v","libx264","-preset","fast","-crf","20","-pix_fmt","yuv420p","-c:a","aac","-b:a","192k",
            "-af","loudnorm=I=-17:TP=-1.5:LRA=8","-movflags","+faststart",str(output))
    info=probe(output)
    v=next(s for s in info["streams"] if s["codec_type"]=="video")
    a=next(s for s in info["streams"] if s["codec_type"]=="audio")
    if (v["width"],v["height"],v["r_frame_rate"])!=(1080,1920,"30/1") or abs(float(info["format"]["duration"])-10)>.06 or a["codec_name"]!="aac":
        output.unlink(missing_ok=True);raise RuntimeError("Motion quality gate failed")
    run("ffmpeg","-v","error","-xerror","-i",str(output),"-f","null","-")
    print("INTERNAL_DRAFT_RENDERED; ARTISTIC_REVIEW_REQUIRED",output)

if __name__=="__main__":
    import argparse
    p=argparse.ArgumentParser()
    p.add_argument("source");p.add_argument("output");p.add_argument("--secondary",required=True)
    p.add_argument("--headline",default="Войти в тишину");p.add_argument("--rights-verified",action="store_true")
    a=p.parse_args();motion(a.source,a.output,a.headline,secondary=a.secondary,rights_verified=a.rights_verified)
