"""Three distinct 10-second private motion drafts. No public posting."""
from pathlib import Path
import argparse
import json
import re
from video_story import download_scene, probe, run
from config import env
from telegram_client import TelegramAPI

ROOT = Path("state/motion-review")
SCORES = "https://s3.twcstorage.ru/digital-sanctuary/audio-score-v1/"
SCENES = json.loads(r'''[[{"id":"sc-05","url":"https://s3.twcstorage.ru/digital-sanctuary/mp4-1080-new/sc-05.mp4","title":"Dusk Between the Tall Pines","license":"Pixabay Content License","source":"https://pixabay.com/videos/id-228930/"},{"id":"sc-02","url":"https://s3.twcstorage.ru/digital-sanctuary/mp4-1080-new/sc-02.mp4","title":"Low Fog Under Dark Pines","license":"Pixabay Content License","source":"https://pixabay.com/videos/id-383187/"},{"id":"sc-16","url":"https://s3.twcstorage.ru/digital-sanctuary/mp4-1080-new/sc-16.mp4","title":"Light Cuts Through the Dark Canopy","license":"Pixabay Content License","source":"https://pixabay.com/videos/id-272770/"}],[{"id":"sc-03","url":"https://s3.twcstorage.ru/digital-sanctuary/mp4-1080-new/sc-03.mp4","title":"Rain Falling Through Black Spruce","license":"Pixabay Content License","source":"https://pixabay.com/videos/id-171443/"},{"id":"px-05-5873218","url":"https://s3.twcstorage.ru/digital-sanctuary/mp4-1080-pexels/px-05-5873218.mp4","title":"A rocky river in a forest","license":"Pexels License","source":"https://www.pexels.com/video/5873218/"},{"id":"sc-24","url":"https://s3.twcstorage.ru/digital-sanctuary/mp4-1080-new/sc-24.mp4","title":"Still Water Accepts the Grey Sky","license":"Pixabay Content License","source":"https://pixabay.com/videos/id-347483/"}],[{"id":"sc-27","url":"https://s3.twcstorage.ru/digital-sanctuary/mp4-1080-new/sc-27.mp4","title":"A Mountain Valley Opens Into Cloud","license":"Pixabay Content License","source":"https://pixabay.com/videos/id-254787/"},{"id":"sc-30","url":"https://s3.twcstorage.ru/digital-sanctuary/mp4-1080-new/sc-30.mp4","title":"Sunrise Fills the Wide Valley","license":"Pixabay Content License","source":"https://pixabay.com/videos/id-146303/"},{"id":"px-23-32995163","url":"https://s3.twcstorage.ru/digital-sanctuary/mp4-1080-pexels/px-23-32995163.mp4","title":"Aerial view of serene ocean and beach coastline","license":"Pexels License","source":"https://www.pexels.com/video/32995163/"}]]''')
REFS = [
    "https://dribbble.com/shots/27719802-Cinematic-Documentary-Intro-Motion-Title-Sequence",
    "https://dribbble.com/shots/27014446-WORDS-IN-MOTION-Kinetic-Typography-Showreel-2026",
    "https://dribbble.com/shots/25505702-Cinematic-Cues-Social",
]
STORIES = (
    dict(name="01-cinematic-editorial", title="Между мирами", length=3.8, fade=.7,
         score="part1-entry", words=[("Между мирами",.8,4.4,88, "serif", 1500, False),("Там, где меняется свет",6.2,9.5,58,"serif",1500,False)],
         caption="Лес меняет очертания. Свет проходит сквозь ветви."),
    dict(name="02-kinetic-typography", title="Время течёт иначе", length=3.6, fade=.4,
         score="part4-emergence", words=[("Время",.5,3.3,116,"serif",1460,True),("течёт",3.6,6.3,116,"serif",1460,True),("иначе",6.6,9.5,116,"serif",1460,True)],
         caption="У воды нет часов. У тумана нет расписания."),
    dict(name="03-cinematic-branding", title="Другая реальность", length=3.7, fade=.55,
         score="part5-return", words=[("Другая реальность",.5,3.6,76,"serif",1500,False)],
         caption="YOURSANCTUARY. Природа, кино и пространство."),
)
FONT = Path("assets/fonts/CormorantGaramond-Regular.ttf").resolve()
SANS = Path("assets/fonts/Manrope-Light.ttf").resolve()
WIDTH, HEIGHT, FPS = 1080, 1920, 30

def make(index):
    from PIL import Image, ImageDraw, ImageFont
    spec, scenes = STORIES[index], SCENES[index]
    directory = ROOT / spec["name"]
    directory.mkdir(parents=True, exist_ok=True)
    total = 10
    cmd = ["ffmpeg","-hide_banner","-nostdin","-y","-loglevel","error","-filter_complex_threads","2"]
    for i,scene in enumerate(scenes):
        path = directory / f"scene-{i}.mp4"
        download_scene(scene["url"],path)
        if float(probe(path)["format"]["duration"]) < spec["length"]:
            raise RuntimeError("Source too short")
        cmd += ["-threads","2","-i",str(path)]
    score = directory / "score.m4a"
    download_scene(SCORES+spec["score"]+".m4a",score)
    if not any(s["codec_type"]=="audio" for s in probe(score)["streams"]):
        raise RuntimeError("No score audio")
    cmd += ["-stream_loop","-1","-i",str(score)]
    filters = []
    for i in range(len(scenes)):
        filters.append(f"[{i}:v]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,setsar=1,fps=30,format=yuv420p,settb=1/30,setpts=PTS-STARTPTS,trim=duration={spec['length']}[v{i}]")
    last = "v0"
    for i in range(1,len(scenes)):
        offset = i*(spec["length"]-spec["fade"])
        label = f"x{i}"
        filters.append(f"[{last}][v{i}]xfade=transition=fade:duration={spec['fade']}:offset={offset:.3f}[{label}]")
        last = label
    # Small lower-edge gradient; preserve the natural focal center.
    # Render typography using original approved fonts; overlay alpha is animated.
    for j,(word,start,end,size,font_kind,y,move) in enumerate(spec["words"]):
        img = Image.new("RGBA",(1000,180),(0,0,0,0))
        font = ImageFont.truetype(str(FONT if font_kind=="serif" else SANS),size)
        d = ImageDraw.Draw(img)
        bounds = d.textbbox((0,0),word,font=font)
        if bounds[2]-bounds[0]>900:
            raise RuntimeError("Title exceeds safe width")
        d.text((4-bounds[0],16-bounds[1]),word,font=font,fill=(226,222,210,255),stroke_width=1,stroke_fill=(38,39,36,160))
        asset=directory/f"title-{j}.png"
        img.save(asset)
        inp=4+j
        cmd += ["-loop","1","-framerate","30","-i",str(asset)]
        label=f"t{j}"
        filters.append(f"[{inp}:v]format=rgba,fade=t=in:st={start}:d=0.45:alpha=1,fade=t=out:st={end-.45}:d=0.45:alpha=1[{label}]")
        out=f"o{j}"
        ypos = f"'{y}+24*max(0,1-(t-{start})/0.8)'" if move else str(y)
        filters.append(f"[{last}][{label}]overlay=x=76:y={ypos}:enable='between(t,{start},{end})':shortest=1[{out}]")
        last=out
    if index==2:
        from brand_overlay import load_approved_logo
        logo,digest=load_approved_logo()
        logo.thumbnail((94,94),Image.Resampling.LANCZOS)
        mark=Image.new("RGBA",(950,155),(0,0,0,0))
        mark.alpha_composite(logo,(0,12))
        font=ImageFont.truetype(str(SANS),48)
        ImageDraw.Draw(mark).text((logo.width+22,30),"YOURSANCTUARY",font=font,fill=(226,222,210,255),stroke_width=1,stroke_fill=(38,39,36,160))
        asset=directory/"brand.png"
        mark.save(asset)
        inp=4+len(spec["words"])
        cmd += ["-loop","1","-framerate","30","-i",str(asset)]
        filters.append(f"[{inp}:v]format=rgba,fade=t=in:st=6.4:d=0.65:alpha=1,fade=t=out:st=9.5:d=0.5:alpha=1[bmark]")
        filters.append(f"[{last}][bmark]overlay=x=76:y=1470:enable='between(t,6.4,10)':shortest=1[branded]")
        last="branded"
    filters.append(f"[{last}]format=yuv420p[vout]")
    filters.append("[3:a]atrim=duration=10,asetpts=PTS-STARTPTS,highpass=f=32,lowpass=f=9000,loudnorm=I=-18:TP=-1.5:LRA=11,aresample=48000,afade=t=in:st=0:d=0.5,afade=t=out:st=9:d=1[aout]")
    output=directory/(spec["name"]+".mp4")
    cmd += ["-filter_complex",";".join(filters),"-map","[vout]","-map","[aout]","-t","10","-c:v","libx264","-threads","2","-preset","fast","-crf","20","-pix_fmt","yuv420p","-c:a","aac","-b:a","192k","-ar","48000","-ac","2","-movflags","+faststart",str(output)]
    run(cmd,480)
    info=probe(output)
    video=next(s for s in info["streams"] if s["codec_type"]=="video")
    assert (video["width"],video["height"])==(WIDTH,HEIGHT)
    assert abs(float(info["format"]["duration"])-total)<.2
    assert output.stat().st_size<45_000_000
    check=run(["ffmpeg","-hide_banner","-nostdin","-v","info","-xerror","-i",str(output),"-af","volumedetect,silencedetect=noise=-50dB:d=2.5","-vf","blackdetect=d=0.6:pix_th=0.10:pic_th=0.98,freezedetect=n=-60dB:d=1.5","-f","null","-"],90)
    peak=re.search(r"max_volume:\s*(-?[\d.]+) dB",check.stderr)
    if not peak or float(peak.group(1)) < -35 or any(x in check.stderr for x in ("silence_start:","black_start:","freeze_start:")):
        raise RuntimeError("Audio/video quality gate failed")
    (directory/"report.json").write_text(json.dumps({"reference":REFS[index],"duration":10,"scenes":scenes,"score":spec["score"],"audio_peak_db":float(peak.group(1)),"rights":"private review only; public rights verification pending"},ensure_ascii=False,indent=2))
    return output

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--index",type=int,choices=[0,1,2],required=True)
    args=parser.parse_args()
    i=args.index
    admin=env("TG_ADMIN_CHAT_ID")
    tg=TelegramAPI(env("TG_BOT_TOKEN"),"",admin)
    if not admin or tg.get_chat(admin).get("type")!="private":
        raise RuntimeError("Private admin required")
    output=make(i)
    spec=STORIES[i]
    with output.open("rb") as f:
        result=tg.api_call("sendVideo",{"chat_id":admin,"caption":f"Тест {i+1}/3 · {spec['title']}\n\n{spec['caption']}\n\nНа согласование. Не опубликовано.","supports_streaming":"true","duration":10,"width":WIDTH,"height":HEIGHT},files={"video":(output.name,f,"video/mp4")},timeout=120)
    if not result or not result.get("message_id"):
        raise RuntimeError("Unconfirmed Telegram delivery")
    print("MOTION_PREVIEW_SENT",i+1,result["message_id"],flush=True)

if __name__=="__main__":
    main()
