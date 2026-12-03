"""Five independent v65 editorial treatments. Existing FLUX plates + actual footage.
One bounded private batch, no AI calls, no public release or assumed media rights.
"""
import argparse
import json
import math
import re
import subprocess
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont, ImageOps, ImageEnhance
from brand_overlay import load_approved_logo
from config import env
from telegram_client import TelegramAPI
from video_story import download_scene
from creative_studio.light import verify_video

ROOT=Path("state/creative-studio/batch-v65")
ARCHIVE=Path("state/creative-studio/light-original")
W,H,FPS=1080,1920,30
VOID="#161715"
SILK="#F1EDE3"
GOLD="#B9B7AE"
FONTS=Path("assets/fonts")
BASE="https://s3.twcstorage.ru/digital-sanctuary/"
EPISODES=[
 {"id":"01-threshold","title":"ПОРОГ","phase":"Purgatorio","kind":"aperture","plate":"threshold.jpg","score":"part1-entry"},
 {"id":"02-shadow","title":"ТЕНЬ","phase":"Inferno","kind":"diptych","plate":"woodland.jpg","score":"part2-descent"},
 {"id":"03-reflection","title":"ОТРАЖЕНИЕ","phase":"Purgatorio","kind":"reflection","plate":"waterline.jpg","score":"part1-entry"},
 {"id":"04-light","title":"ПРОСВЕТ","phase":"Purgatorio","kind":"matchcut","clips":["sc-05","sc-16"],"score":"part4-emergence"},
 {"id":"05-horizon","title":"ГОРИЗОНТ","phase":"Paradiso","kind":"continuous","clips":["sc-21"],"score":"part5-return"},
]
FONT_FILES={"Inferno":"CormorantGaramond-Medium.ttf","Purgatorio":"CormorantGaramond-Regular.ttf","Paradiso":"Manrope-Light.ttf"}

def run(args,timeout=180):
    p=subprocess.run(args,capture_output=True,text=True,timeout=timeout)
    if p.returncode:raise RuntimeError(f"{args[0]} failed: {p.stderr[-1100:]}")
    return p

def fit(im,size,center=(.5,.5)):
    return ImageOps.fit(im.convert("RGB"),size,Image.Resampling.LANCZOS,centering=center)

def text_asset(ep,path):
    # Large but not UI-sized: adapt the v65 phase typography to video dimensions.
    im=Image.new("RGBA",(W,270));d=ImageDraw.Draw(im)
    for y in range(270):
        alpha=round(145*math.sin(math.pi*y/269)**0.65)
        d.line((0,y,W,y),fill=(22,23,21,alpha))
    for size in range(124,55,-2):
        f=ImageFont.truetype(str(FONTS/FONT_FILES[ep["phase"]]),size)
        if d.textlength(ep["title"],font=f)<=850:break
    d.text((98,80),ep["title"],font=f,fill=SILK,anchor="lt")
    d.line((100,228,208,228),fill=GOLD,width=2)
    im.save(path)

def brand_asset(path):
    logo,digest=load_approved_logo()
    im=Image.new("RGBA",(W,260));d=ImageDraw.Draw(im)
    logo.thumbnail((100,100),Image.Resampling.LANCZOS)
    f=ImageFont.truetype(str(FONTS/"CormorantGaramond-Medium.ttf"),48)
    text="YOURSANCTUARY";length=int(d.textlength(text,font=f))
    x=(W-logo.width-24-length)//2
    im.alpha_composite(logo,(x,76+(100-logo.height)//2))
    d.text((x+logo.width+24,126),text,font=f,fill=SILK,anchor="lm")
    im.save(path)
    return digest

def panels(ep,folder):
    with Image.open(ARCHIVE/ep["plate"]) as source: im=source.convert("RGB")
    bg=ImageEnhance.Brightness(fit(im,(W,H))).enhance(.44)
    bg.save(folder/"background.jpg",quality=92)
    ImageEnhance.Brightness(fit(im,(W,H))).enhance(.77).save(folder/"final.jpg",quality=93)
    kind=ep["kind"]
    if kind=="aperture":
        # An aperture-like tall image surrounded by the dark exterior.
        p=fit(im,(840,1270),(.5,.38))
        p.save(folder/"panel-a.png")
        return [(folder/"panel-a.png", "120", "110+110*(1-min(t/2.1,1))", "0.15","0.8")]
    if kind=="diptych":
        a=fit(im.crop((0,0,int(im.width*.68),im.height)),(506,1180),(.35,.44))
        b=fit(im.crop((int(im.width*.34),0,im.width,im.height)),(300,1010),(.65,.47))
        a.save(folder/"panel-a.png");b.save(folder/"panel-b.png")
        return [(folder/"panel-a.png","90-180*(1-min(t/1.3,1))","145","0","0.55"),
                (folder/"panel-b.png","640+240*(1-min(t/1.7,1))","258","0.15","0.6")]
    # Symmetry is explicit graphic treatment, not simulated water movement.
    upper=fit(im.crop((0,0,im.width,int(im.height*.6))),(860,680),(.5,.45))
    lower=ImageEnhance.Brightness(ImageOps.flip(upper)).enhance(.82)
    upper.save(folder/"panel-a.png");lower.save(folder/"panel-b.png")
    return [(folder/"panel-a.png","110","120+120*(1-min(t/1.5,1))","0","0.65"),
            (folder/"panel-b.png","110","806+200*(1-min(t/2.4,1))","0.45","0.75")]

def source(key,target):
    if not target.exists():
        tmp=target.with_name(target.stem+".part"+target.suffix)
        try:
            download_scene(BASE+key,tmp)
            tmp.replace(target)
        finally:
            tmp.unlink(missing_ok=True)
    return target

def natural_inputs(ep,folder):
    paths=[source("mp4-1080-new/"+clip+".mp4",ROOT/(clip+".mp4")) for clip in ep["clips"]]
    parts=[]
    for i,path in enumerate(paths):
        data=json.loads(run(["ffprobe","-v","error","-show_format","-of","json",str(path)]).stdout)
        duration=float(data["format"]["duration"])
        if duration<4:raise RuntimeError("Footage too short")
        length=5 if len(paths)==2 else 10
        # Slow single scene instead of looping. Match two compatible actual shots with a hard cut.
        speed=min(1,duration/(length+.2))
        parts.append(f"[{i}:v]setpts=(PTS-STARTPTS)/{speed:.8f},fps=30,scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,setsar=1,format=yuv420p,trim=duration={length},setpts=PTS-STARTPTS[v{i}]")
    if len(parts)==2:parts.append("[v0][v1]concat=n=2:v=1:a=0[scene]")
    else:parts.append("[v0]null[scene]")
    return paths,parts,"scene"

def render(ep):
    folder=ROOT/ep["id"];folder.mkdir(parents=True,exist_ok=True)
    title=folder/"title.png";brand=folder/"brand.png"
    text_asset(ep,title);brand_hash=brand_asset(brand)
    cmd=["ffmpeg","-hide_banner","-nostdin","-y","-loglevel","error","-filter_complex_threads","2"]
    inputs=[];filters=[]
    def still(path):
        i=len(inputs);inputs.append(path)
        cmd.extend(["-loop","1","-framerate","30","-i",str(path)])
        return i
    if "plate" in ep:
        layers=panels(ep,folder)
        still(folder/"background.jpg")
        filters.append("[0:v]zoompan=z=\'1.03+0.005*on/30\':x=\'iw/2-iw/zoom/2\':y=\'ih/2-ih/zoom/2\':d=1:s=1080x1920:fps=30,setsar=1,format=yuv420p[base]")
        last="base"
        for n,(path,x,y,start,duration) in enumerate(layers):
            i=still(path);label=f"layer{n}";out=f"p{n}"
            pw,ph=Image.open(path).size
            filters.append(f"[{i}:v]zoompan=z=\'1.015+0.0035*on/30\':x=\'iw/2-iw/zoom/2\':y=\'ih/2-ih/zoom/2\':d=1:s={pw}x{ph}:fps=30,format=rgba,fade=t=in:st={start}:d={duration}:alpha=1,fade=t=out:st=7.1:d=0.9:alpha=1[{label}]")
            filters.append(f"[{last}][{label}]overlay=x='{x}':y='{y}':eval=frame:shortest=1[{out}]")
            last=out
        # Remain in the natural image, not a black slide, after the editorial panels.
        full=still(folder/"final.jpg")
        filters.append(f"[{full}:v]zoompan=z=\'1.04+0.007*on/30\':x=\'iw/2-iw/zoom/2\':y=\'ih/2-ih/zoom/2\':d=1:s=1080x1920:fps=30,format=rgba,fade=t=in:st=7.0:d=1.1:alpha=1[finalphoto]")
        filters.append(f"[{last}][finalphoto]overlay=shortest=1[scene]")
        last="scene"
    else:
        paths,parts,last=natural_inputs(ep,folder)
        for p in paths:
            inputs.append(p);cmd.extend(["-i",str(p)])
        filters.extend(parts)
    # Reserve the lower area for the title; never cover the primary light source.
    filters.append(f"[{last}]null[matte]")
    i=still(title)
    filters.append(f"[{i}:v]format=rgba,fade=t=in:st=1.3:d=0.65:alpha=1,fade=t=out:st=6.0:d=0.8:alpha=1[title]")
    filters.append("[matte][title]overlay=x='-95*(1-min(max((t-1.3)/0.9,0),1))':y=1330:shortest=1[titled]")
    matte=folder/"end-matte.png"
    Image.new("RGBA",(W,H),(22,23,21,115)).save(matte)
    k=still(matte)
    filters.append(f"[{k}:v]format=rgba,fade=t=in:st=7.8:d=0.75:alpha=1[veil]")
    filters.append("[titled][veil]overlay=shortest=1[dark]")
    j=still(brand)
    filters.append(f"[{j}:v]format=rgba,fade=t=in:st=8:d=0.75:alpha=1[brand]")
    filters.append("[dark][brand]overlay=x=0:y=1120:shortest=1,setsar=1,fps=30,format=yuv420p[vout]")
    music=source("audio-score-v1/"+ep["score"]+".m4a",ROOT/(ep["score"]+".m4a"))
    a=len(inputs)
    cmd.extend(["-stream_loop","-1","-i",str(music)])
    filters.append(f"[{a}:a]atrim=duration=10,asetpts=PTS-STARTPTS,afade=t=in:st=0:d=0.45,afade=t=out:st=9.1:d=0.9,loudnorm=I=-17:TP=-1.8:LRA=8,aresample=48000[aout]")
    out=folder/(ep["id"]+".mp4")
    cmd+=["-filter_complex",";".join(filters),"-map","[vout]","-map","[aout]","-t","10","-c:v","libx264","-threads","2","-preset","fast","-crf","21","-maxrate","7M","-bufsize","14M","-pix_fmt","yuv420p","-c:a","aac","-b:a","192k","-ar","48000","-ac","2","-movflags","+faststart",str(out)]
    run(cmd,160)
    metrics=verify_video(out)
    report={"episode":ep,"video":metrics,"source_type":"FLUX still / editorial animation" if "plate" in ep else "existing motion footage","brand_sha256":brand_hash,"bytes":out.stat().st_size,"public_rights":"not verified","artistic_review":"pending","ai_requests":0}
    (folder/"report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2))
    print("BATCH_QA_OK",ep["id"],out.stat().st_size,flush=True)
    return report

def batch():
    ROOT.mkdir(parents=True,exist_ok=True)
    reports=[]
    for ep in EPISODES:
        try:reports.append(render(ep))
        except Exception as e:
            # No repeated attempts; retain actual errors in private CI.
            print("BATCH_REJECT",ep["id"],str(e)[:500],flush=True)
            reports.append({"episode":ep,"error":type(e).__name__})
    (ROOT/"batch.json").write_text(json.dumps(reports,ensure_ascii=False,indent=2))
    if not any("video" in r for r in reports):raise RuntimeError("No video passed technical QA")

def deliver():
    reports=json.loads((ROOT/"batch.json").read_text())
    admin=env("TG_ADMIN_CHAT_ID");tg=TelegramAPI(env("TG_BOT_TOKEN"),"",admin)
    if not admin.isdecimal() or tg.get_chat(admin).get("type")!="private":raise RuntimeError("Private admin required")
    successful=[r for r in reports if "video" in r]
    for r in successful:
        ep=r["episode"];path=ROOT/ep["id"]/(ep["id"]+".mp4")
        if verify_video(path)!=r["video"]:raise RuntimeError("Video changed after QA")
        with path.open("rb") as f:
            result=tg.api_call("sendVideo",{"chat_id":admin,"caption":f"SERIES v65 · {ep['id']}\n{ep['title']} / {ep['phase']}\n{r['source_type']}\nЛичный просмотр; права на публичное использование требуют проверки.",
                        "width":1080,"height":1920,"duration":10,"supports_streaming":"true"},files={"video":(path.name,f,"video/mp4")},timeout=100)
        if (not result.get("message_id") or result.get("chat",{}).get("type")!="private"
                or str(result["chat"].get("id"))!=admin or not result.get("video",{}).get("file_id")):
            raise RuntimeError("Delivery unconfirmed")
        r["message_id"]=result["message_id"]
        (ROOT/"batch.json").write_text(json.dumps(reports,ensure_ascii=False,indent=2))
        print("BATCH_SENT",ep["id"],result["message_id"],flush=True)
    msg=tg.send_message(admin,f"Creative Studio · серия v65\nТехнически прошли проверку: {len(successful)}/5. Отправлены только прошедшие проверку. Новых AI-запросов: 0. Не опубликовано.")
    if not msg.get("message_id"):raise RuntimeError("Summary unconfirmed")

if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("action",choices=("render","deliver"));a=p.parse_args()
    batch() if a.action=="render" else deliver()
