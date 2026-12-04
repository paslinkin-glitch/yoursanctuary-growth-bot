"""Deterministic Editorial Luxury Tech / Slow Luxury Tech, private preview.
Real capture/video inputs only. No AI, network, publishing or fabricated device.
"""
from pathlib import Path
import json
import subprocess
import tempfile
from PIL import Image, ImageDraw, ImageFont, ImageOps, ImageFilter
from brand_overlay import load_approved_logo

ROOT = Path(__file__).resolve().parents[1]
PAPER = "#FAF8F4"
INK = "#2A2C28"
OLIVE = "#595D46"
VOID = "#161715"

def font(size):
    path = ROOT / "assets/fonts/Manrope-Light.ttf"
    if not path.is_file():
        raise RuntimeError("Approved Manrope font missing")
    return ImageFont.truetype(str(path), size)

def text_fit(draw, text, xy, max_width, start=76, minimum=30, fill=INK):
    text = " ".join(str(text).split())
    if not text:
        raise ValueError("Empty headline")
    for size in range(start, minimum-1, -2):
        f = font(size)
        lines = [""]
        for word in text.split():
            candidate = (lines[-1]+" "+word).strip()
            if draw.textlength(candidate, font=f) <= max_width:
                lines[-1] = candidate
            else:
                lines.append(word)
        if len(lines) <= 2 and all(draw.textlength(s,font=f) <= max_width for s in lines):
            y = xy[1]
            for line in lines:
                draw.text((xy[0],y),line,font=f,fill=fill,anchor="lt")
                y += round(size*1.18)
            return y
    raise ValueError("Headline cannot fit two lines")

def brand(canvas, approved, y=64):
    logo, digest = approved
    logo = logo.copy().convert("RGBA")
    logo.thumbnail((44,44), Image.Resampling.LANCZOS)
    # Keep the original logo pixels. Dark field works with the light brand asset.
    d = ImageDraw.Draw(canvas)
    d.rounded_rectangle((64,y,124,y+60),radius=12,fill=VOID)
    canvas.paste(logo,(94-logo.width//2,y+30-logo.height//2),logo)
    d.text((142,y+30),"YOURSANCTUARY",font=font(26),fill=INK,anchor="lm")
    return digest

def screen(canvas, src, x, y, width, height):
    with Image.open(src) as image:
        image.load()
        if image.width < 390 or image.height < 800 or image.height/image.width < 1.6:
            raise ValueError("Original vertical screen required")
        # Preserve entire screen, never retouch or recreate the UI.
        image = ImageOps.contain(image.convert("RGB"),(width,height),Image.Resampling.LANCZOS)
    w,h=image.size
    mask=Image.new("L",(w,h),0)
    ImageDraw.Draw(mask).rounded_rectangle((0,0,w-1,h-1),radius=max(8,round(w*.055)),fill=255)
    shadow=Image.new("L",canvas.size,0)
    shadow.paste(mask,(x+6,y+14))
    shadow=shadow.filter(ImageFilter.GaussianBlur(16)).point(lambda p: p//5)
    canvas.paste(INK,(0,0,canvas.width,canvas.height),shadow)
    canvas.paste(image,(x,y),mask)
    return [x,y,x+w,y+h]

def compose(screens,out_path,headline,language,approved_logo,composition=0):
    if approved_logo is None or not screens:
        raise ValueError("Real screenshots and approved logo required")
    canvas=Image.new("RGB",(1080,1350),PAPER)
    d=ImageDraw.Draw(canvas)
    digest=brand(canvas,approved_logo)
    headline=headline or ("Войти в тишину" if language=="ru" else "Enter the quiet")
    end=text_fit(d,headline,(64,170),950,start=72,minimum=40)
    if end>360:
        raise ValueError("Headline exceeds safe space")
    # Asymmetric editorial composition, intentionally screen-only until an
    # authenticated iPhone 16 Pro Max mockup asset is supplied.
    d.rectangle((64,375,1016,1170),fill=OLIVE)
    sources=[Path(s["path"]) for s in screens]
    boxes=[]
    if len(sources)>1:
        boxes.append(screen(canvas,sources[1],598,415,370,700))
    boxes.append(screen(canvas,sources[0],112,400,460,745))
    d=ImageDraw.Draw(canvas)
    d.text((64,1256),"yoursanctuary.ru",font=font(30),fill=INK,anchor="lm")
    d.text((1016,1256),"DIGITAL EXPERIENCE",font=font(20),fill=INK,anchor="rm")
    out_path=Path(out_path)
    out_path.parent.mkdir(parents=True,exist_ok=True)
    canvas.save(out_path,"JPEG",quality=96,subsampling=0)
    return {"design":"editorial-luxury-tech-zero-ui","brand":{"sha256":digest,"source":"approved_png"},
            "layout":{"align":"left","composition":composition,"screen_boxes":boxes,
            "source_frames":[str(p) for p in sources[:2]],"device":"screen-only"}}

def run(*args):
    return subprocess.check_output(args,stderr=subprocess.STDOUT,text=True,timeout=240)

def probe(path):
    return json.loads(run("ffprobe","-v","error","-show_format","-show_streams","-of","json",str(path)))

def motion(source,output,headline,*,height=1920,rights_verified=False):
    """Local preview only, using a real, rights-cleared 8+ second vertical clip.
    2–5 s screen-only reveal, 5–8 s immersive footage. No invented device.
    Original sound if present; no replacement audio or generated lettering.
    """
    if not rights_verified:
        raise ValueError("Source and audio rights must be verified")
    if height not in (1350,1920):
        raise ValueError("Expected 4:5 or 9:16")
    source=Path(source).resolve()
    output=Path(output).resolve()
    if not source.is_file() or source==output or output.suffix.lower()!=".mp4":
        raise ValueError("Invalid source/output")
    info=probe(source)
    v=next(s for s in info["streams"] if s["codec_type"]=="video")
    if v["height"]/v["width"]<1.5 or float(info["format"]["duration"])<6:
        raise ValueError("At least six seconds of real portrait video required")
    audio=any(s["codec_type"]=="audio" for s in info["streams"])
    output.parent.mkdir(parents=True,exist_ok=True)
    approved=load_approved_logo()
    with tempfile.TemporaryDirectory() as folder:
        temp=Path(folder)
        intro=Image.new("RGB",(1080,height),PAPER)
        brand(intro,approved,y=round(height*.11))
        text_fit(ImageDraw.Draw(intro),headline,(86,round(height*.37)),900,start=92,minimum=48)
        intro.save(temp/"intro.png")
        end=Image.new("RGB",(1080,height),PAPER)
        brand(end,approved,y=height//2-80)
        ImageDraw.Draw(end).text((142,height//2+40),"yoursanctuary.ru",font=font(32),fill=INK)
        end.save(temp/"end.png")
        # Two-second typographic title, three-second moving screen reveal,
        # three-second full-bleed real footage, two-second brand end card.
        # Smooth entry is position-based; source pixels remain unmodified
        # apart from resizing/cropping for aspect ratio.
        reveal_w=480
        reveal_h=round(reveal_w*v["height"]/v["width"]/2)*2
        if reveal_h>height-150:
            reveal_h=height-150
            reveal_w=round(reveal_h*v["width"]/v["height"]/2)*2
        base=f"scale=1080:{height}:force_original_aspect_ratio=increase,crop=1080:{height},setsar=1,fps=30,format=yuv420p"
        graph=(
            "[0:v]fps=30,setsar=1,split=2[sv][fv];"
            f"[sv]trim=duration=3,setpts=PTS-STARTPTS,scale={reveal_w}:{reveal_h}[screen];"
            f"color=c=0xFAF8F4:s=1080x{height}:r=30:d=3[bg];"
            f"[bg][screen]overlay=x='(W-w)/2':y='(H-h)/2+160*pow(max(0,1-t),3)':shortest=1,format=yuv420p[reveal];"
            f"[fv]trim=start=3:end=6,setpts=PTS-STARTPTS,{base}[full];"
            "[1:v]fps=30,setsar=1,trim=duration=2,setpts=PTS-STARTPTS,format=yuv420p[intro];"
            "[2:v]fps=30,setsar=1,trim=duration=2,setpts=PTS-STARTPTS,format=yuv420p[end];"
            "[intro][reveal][full][end]concat=n=4:v=1:a=0[out]"
        )
        cmd=["ffmpeg","-hide_banner","-loglevel","error","-y","-i",str(source),
             "-loop","1","-framerate","30","-i",str(temp/"intro.png"),
             "-loop","1","-framerate","30","-i",str(temp/"end.png"),
             "-filter_complex_threads","1","-filter_complex",graph,"-map","[out]"]
        if audio:
            cmd+=["-map","0:a:0","-af","atrim=duration=6,asetpts=PTS-STARTPTS,adelay=2000:all=1,apad,afade=t=in:st=2:d=0.3,afade=t=out:st=7.5:d=0.5","-c:a","aac","-b:a","160k"]
        else:
            cmd+=["-an"]
        cmd+=["-t","10","-r","30","-c:v","libx264","-preset","fast","-crf","19","-pix_fmt","yuv420p","-movflags","+faststart",str(output)]
        run(*cmd)
    check=probe(output)
    stream=next(s for s in check["streams"] if s["codec_type"]=="video")
    if (stream["width"],stream["height"])!=(1080,height) or stream["r_frame_rate"]!="30/1" or abs(float(check["format"]["duration"])-10)>.05:
        output.unlink(missing_ok=True)
        raise RuntimeError("Motion quality gate failed")
    run("ffmpeg","-v","error","-xerror","-i",str(output),"-f","null","-")
    print("PRIVATE_PREVIEW_RENDERED",output)

if __name__=="__main__":
    import argparse
    p=argparse.ArgumentParser()
    p.add_argument("source")
    p.add_argument("output")
    p.add_argument("--headline",default="Войти в тишину")
    p.add_argument("--height",type=int,choices=[1350,1920],default=1920)
    p.add_argument("--rights-verified",action="store_true")
    a=p.parse_args()
    motion(a.source,a.output,a.headline,height=a.height,rights_verified=a.rights_verified)
