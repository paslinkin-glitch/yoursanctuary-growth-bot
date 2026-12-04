"""High-resolution device integration. Internal preview only until asset rights and UI are verified."""
from pathlib import Path
import hashlib
import io
import json
import re
import shutil
import tempfile
from PIL import Image, ImageDraw, ImageOps
import requests

ROOT=Path(__file__).resolve().parents[1]
STUDIO=Path(__file__).resolve().parent
CANDIDATE_URL="https://raw.githubusercontent.com/weirdapps/mockups/master/src/mockups/frames/16%20Pro%20Max%20-%20Black%20Titanium.png"
CANDIDATE_BLOB="4a7eeb415322f2df06349e1466b6dac2ae6068b5"
CANDIDATE_SOURCE="https://github.com/weirdapps/mockups"
CANDIDATE_LICENSE="MIT project; underlying Apple product-image rights not independently confirmed"
SIZE=(1520,3068)

def inspect(raw):
    with Image.open(io.BytesIO(raw)) as source:
        if source.format!="PNG" or source.width<1200 or source.height<2500 or "A" not in source.getbands():
            raise ValueError("High-resolution transparent device PNG required")
        if source.width*source.height>25_000_000:
            raise ValueError("Unexpected device image size")
        frame=source.convert("RGBA")
    alpha=frame.getchannel("A")
    mask=alpha.point(lambda a:0 if a<50 else 255)
    center=(frame.width//2,frame.height//2)
    if mask.getpixel(center)!=0:raise ValueError("No transparent screen aperture")
    ImageDraw.floodfill(mask,center,128)
    aperture=mask.point(lambda a:255 if a==128 else 0)
    box=aperture.getbbox()
    if not box or min(box[:2])<=0 or box[2]>=frame.width or box[3]>=frame.height:
        raise ValueError("Screen aperture is not enclosed")
    w,h=box[2]-box[0],box[3]-box[1]
    if not (w>=frame.width*.75 and h>=frame.height*.75 and 2.05<=h/w<=2.28):
        raise ValueError("Unexpected iPhone screen geometry")
    return frame,aperture,box

def candidate():
    with requests.get(CANDIDATE_URL,timeout=(10,35),stream=True,allow_redirects=False) as r:
        if r.status_code!=200:raise RuntimeError("Candidate asset HTTP "+str(r.status_code))
        data=bytearray()
        for chunk in r.iter_content(65536):
            data.extend(chunk)
            if len(data)>8_000_000:raise ValueError("Candidate too large")
    raw=bytes(data)
    if hashlib.sha1(("blob "+str(len(raw))+"\0").encode()+raw).hexdigest()!=CANDIDATE_BLOB:
        raise RuntimeError("Candidate blob changed; review before using")
    asset=inspect(raw)
    if asset[0].size!=SIZE:raise RuntimeError("Candidate dimensions changed")
    return (*asset,{"sha256":hashlib.sha256(raw).hexdigest(),"source":CANDIDATE_SOURCE,
            "license":CANDIDATE_LICENSE,"model":"iPhone 16 Pro Max Black Titanium","internal_only":True})

def licensed_asset(manifest):
    """Only a separately rights-cleared local asset can enter production.
    Manifest binds source, license evidence, exact bytes and review.
    """
    m=json.loads(Path(manifest).read_text(encoding="utf-8"))
    if m.get("rights_verified") is not True or m.get("visual_inspected") is not True or m.get("model")!="iPhone 16 Pro Max Black Titanium":
        raise RuntimeError("Device rights/visual verification missing")
    for field in ("license_url","source_url","review_note","sha256","file"):
        if not isinstance(m.get(field),str) or not m[field].strip():raise ValueError("Missing asset manifest "+field)
    if not all(m[k].startswith("https://") for k in ("source_url","license_url")):
        raise ValueError("Source and license URLs required")
    path=(Path(manifest).resolve().parent/m["file"]).resolve()
    raw=path.read_bytes()
    if len(raw)>25_000_000 or hashlib.sha256(raw).hexdigest()!=m["sha256"]:
        raise ValueError("Asset hash mismatch")
    return (*inspect(raw),dict(m,internal_only=False))

def composite(asset,screenshot):
    frame,mask,box,_=asset
    with Image.open(screenshot) as im:
        im=im.convert("RGB")
        if im.width<800 or im.height<1600 or not 2.05<=im.height/im.width<=2.28:
            raise ValueError("Native high-resolution portrait screenshot required")
        w,h=box[2]-box[0],box[3]-box[1]
        fit=ImageOps.contain(im,(w,h),Image.Resampling.LANCZOS)
    screen=Image.new("RGB",frame.size,"#161715")
    screen.paste(fit,(box[0]+(w-fit.width)//2,box[1]+(h-fit.height)//2))
    layer=screen.convert("RGBA");layer.putalpha(mask);layer.alpha_composite(frame)
    bounds=layer.getbbox()
    if not bounds:raise ValueError("Empty device composite")
    return layer.crop(bounds)

def render(screens,output,headline,language,approved_logo,asset):
    """Only captures with matching provenance are accepted. Never retouch UI."""
    from playwright.sync_api import sync_playwright
    from creative_studio.editorial_product import standard
    from creative_studio.live_product_capture import ORIGIN, JOURNEY
    revision=standard()
    if len(screens)!=2 or [s.get("role") for s in screens]!=["entry","player"]:
        raise ValueError("Fresh entry and player captures required")
    for s in screens:
        p=Path(s["path"])
        if s.get("origin")!=ORIGIN or s.get("pwa_commit")!=JOURNEY["pwa_commit"] or s.get("route")!="test-20" or s.get("obsolete_counter") is not False or s.get("sha256")!=hashlib.sha256(p.read_bytes()).hexdigest():
            raise RuntimeError("Unverified or obsolete screen capture")
    if screens[0]["sha256"]==screens[1]["sha256"]:raise ValueError("Duplicate capture")
    output=Path(output).resolve();output.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory() as folder:
        temp=Path(folder)
        logo,digest=approved_logo;logo.save(temp/"logo.png")
        shutil.copyfile(ROOT/"assets/fonts/Manrope-Light.ttf",temp/"sans.ttf")
        shutil.copyfile(ROOT/"assets/fonts/CormorantGaramond-Regular.ttf",temp/"serif.ttf")
        shutil.copyfile(STUDIO/"studio_product.html",temp/"index.html")
        for s in screens:composite(asset,s["path"]).save(temp/(s["role"]+".png"))
        with sync_playwright() as p:
            browser=p.chromium.launch(headless=True,args=["--no-sandbox","--disable-dev-shm-usage"])
            try:
                page=browser.new_page(viewport={"width":1080,"height":1350},device_scale_factor=1)
                page.goto((temp/"index.html").as_uri(),wait_until="load")
                page.evaluate("t=>window.configure(t)",headline or ("Войти в тишину" if language=="ru" else "Enter the quiet"))
                page.screenshot(path=str(output),type="jpeg",quality=96)
            finally:browser.close()
    with Image.open(output) as im:
        if im.size!=(1080,1350):raise ValueError("Wrong output dimensions")
    return {"design":"warm-studio-product-v4","brand":{"sha256":digest,"source":"approved_png"},
            "standard_sha256":revision,"layout":{"align":"left","device":asset[3]["model"],
            "source_frames":[s["path"] for s in screens],"asset_sha256":asset[3]["sha256"]},
            "artistic_review":"pending","internal_only":True}
