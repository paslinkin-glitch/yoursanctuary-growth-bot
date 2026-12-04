"""Capture the current live PWA, without altering DOM or application state beyond normal user actions."""
import hashlib
import json
import re
from pathlib import Path
from urllib.parse import urlsplit
from PIL import Image,ImageStat
from playwright.sync_api import sync_playwright

JOURNEY=json.loads(Path(__file__).with_name("PATH_20.json").read_text(encoding="utf-8"))
ORIGIN=JOURNEY["test_url"]
def verify_story(page):
    expected=urlsplit(ORIGIN)
    actual=urlsplit(page.url)
    if (actual.scheme,actual.netloc,actual.path,actual.query)!=(expected.scheme,expected.netloc,expected.path,expected.query):
        raise RuntimeError("Unexpected pinned test-route URL")
    page.wait_for_function("() => Array.isArray(window.VIDEOS_STORYBOARD) && window.VIDEOS_STORYBOARD.length === 20",timeout=20000)

CHECK="""() => {
 const visible=e=>{if(!e||e.hidden||!e.getClientRects().length)return false;for(let p=e;p;p=p.parentElement){const s=getComputedStyle(p);if(s.display==='none'||s.visibility==='hidden'||Number(s.opacity)<.05)return false}return true};
 const texts=[...document.querySelectorAll('body *')].filter(e=>visible(e)&&(!e.children.length||/counter/i.test(e.id+' '+e.className))).map(e=>e.innerText||e.textContent||'');
 return {obsolete:texts.some(t=>/\\/\\s*60\\b/.test(t)),locked:[...document.querySelectorAll('#entryLock,#entry-lock')].some(visible),maintenance:/технические работы|technical maintenance/i.test(document.body.innerText)};
}"""
PLAYING="""() => [...document.querySelectorAll('video')].some(v=>v.currentSrc&&v.readyState>=2&&!v.paused&&v.videoHeight>v.videoWidth&&v.getBoundingClientRect().height>100&&Number(getComputedStyle(v).opacity)>.5)"""
def snapshot(page,root,role):
    status=page.evaluate(CHECK)
    if status["locked"] or status["maintenance"]:raise RuntimeError("App unavailable for capture")
    verify_story(page)
    p=root/(role+".png");page.screenshot(path=str(p),full_page=False,animations="allow")
    with Image.open(p) as im:
        stat=ImageStat.Stat(im.convert("L"))
        if stat.mean[0]<8 or stat.stddev[0]<8:raise ValueError("Blank live capture")
    return {"role":role,"origin":ORIGIN,"path":str(p),"sha256":hashlib.sha256(p.read_bytes()).hexdigest(),"obsolete_counter":status["obsolete"],"route":"test-20","pwa_commit":JOURNEY["pwa_commit"]}

def capture(directory,language="ru"):
    root=Path(directory).resolve();root.mkdir(parents=True,exist_ok=True)
    if language not in ("ru","en"):raise ValueError("Unknown language")
    with sync_playwright() as p:
        b=p.chromium.launch(headless=True,args=["--no-sandbox","--disable-dev-shm-usage","--autoplay-policy=no-user-gesture-required"])
        try:
            c=b.new_context(viewport={"width":440,"height":956},device_scale_factor=3,is_mobile=True,has_touch=True,
                            locale="ru-RU" if language=="ru" else "en-US",service_workers="block")
            page=c.new_page()
            page.goto(ORIGIN,wait_until="domcontentloaded",timeout=60000)
            page.wait_for_timeout(1800)
            verify_story(page)
            switch=page.locator(f"button[data-lang='{language}']").first
            if switch.is_visible():switch.tap(timeout=5000)
            page.wait_for_timeout(500)
            page.evaluate("document.fonts.ready")
            entry=page.locator("#enterBtn").first
            if not entry.is_visible():raise RuntimeError("Current entry button unavailable")
            shots=[snapshot(page,root,"entry")]
            entry.tap(timeout=10000)
            page.wait_for_function(PLAYING,timeout=35000)
            page.wait_for_timeout(1100)
            shots.append(snapshot(page,root,"player"))
            c.close()
        finally:b.close()
    (root/"captures.json").write_text(json.dumps(shots,ensure_ascii=False,indent=2),encoding="utf-8")
    return shots
