"""Private Reels edit. All imagery comes from the judge's locked time ranges."""
import json
import re
import subprocess
from pathlib import Path
from PIL import Image, ImageFont, ImageStat
from media_pipeline import verify_video_continuity, probe_video

FONTS = ("Manrope_400Regular.ttf", "CormorantGaramond_400Regular_Italic.ttf")
EDITOR = """Ты режиссёр миниатюр YOURSANCTUARY. Перед тобой выбранные планы в порядке монтажа.
Напиши очень короткую естественную историю по-русски, которую хочется переслать близкому.
Первая реплика цепляет сразу. Через бытовую мелочь в финале меняется смысл начала.
Покажи отношения через поступок или живую речь. Не описывай пейзаж. Без афоризмов,
назидания, пафоса, штампов, хештегов. Учитывай реальный ритм изображения.
На каждый план одна фраза до 36 знаков. Вторая часть появляется позже,
на ней смысловой акцент. До 8 слов суммарно на план. Не разбивай слова.
Зритель не читал бриф. Если указано, кому звонят или пишут, дай понять кому
через короткое обращение или подпись в первой реплике. Не придумывай родство.
Реплики разных людей начинай с тире. Не повторяй одно и то же в соседних планах.
Выполняй сюжет и точные реплики из задания."""

def fit_caption(row):
    """Wrap only at word boundaries. Never silently truncate a requested quote."""
    if isinstance(row,str):
        row = [row]
    if not isinstance(row,list) or not all(isinstance(v,str) for v in row):
        raise ValueError("caption type")
    row = [" ".join(v.split()) for v in row]
    words = " ".join(row).split()
    fonts = [ImageFont.truetype(f,size) for f,size in zip(FONTS,(41,56))]
    options = []
    for i in range(1,len(words)):
        pair = [" ".join(words[:i])," ".join(words[i:])]
        if any(v in ("—","-","–") or not v.isprintable() for v in pair):
            continue
        widths = [f.getlength(v) for f,v in zip(fonts,pair)]
        if max(widths)<890:
            cost = abs(widths[0]-widths[1]) - 500*pair[0].endswith((".","?","!","…"))
            options.append((cost,pair))
    if not options:
        raise ValueError("caption width")
    return min(options)[1]


# Explicit recipients of a call. Only act on named addressees in the story.
RECIPIENTS = {
    "маме": ("Мам",r"мам\w*"), "папе": ("Пап",r"пап\w*"),
    "бабушке": ("Бабушка",r"бабуш\w*"), "дедушке": ("Дедушка",r"дед\w*"),
    "сыну": ("Сынок",r"сын\w*"), "дочери": ("Дочка",r"доч\w*")
}


def address_dialogue(prompt, rows):
    from reel_brief_review import split_brief
    story_text = split_brief(prompt)["story"]
    found = re.search(r"\b(?:видео)?(?:звонок|звоню|позвонил[аи]?|звони[тм])\s+(\w+)",story_text,re.I)
    if not found or found[1].lower() not in RECIPIENTS or len(rows)<2:
        return rows
    address, pattern = RECIPIENTS[found[1].lower()]
    text = " ".join(" ".join(row) for row in rows)
    if re.search(r"\b"+pattern+r"\b",text,re.I):
        return rows
    first = " ".join(rows[0]).lstrip("—–- ")
    if first and first not in story_text and not re.search(r"без обращения|дословно|без изменений",prompt,re.I):
        rows[0] = fit_caption(f"— {address}, {first[0].lower()}{first[1:]}")
    return rows


def story(router, prompt, strips, work):
    paths = []
    for i in range(0,len(strips),2):
        pair = strips[i:i+2]
        sheet = Image.new("RGB",(540,320*len(pair)))
        for j,strip in enumerate(pair):
            sheet.paste(strip,(0,j*320))
        p = work/f"scene{i}.jpg"
        sheet.save(p,quality=93)
        paths.append(p)
    request = f"{prompt}\nПланов {len(strips)}. Один горизонтальный ряд из трёх кадров = один план."
    keys = [f"shot_{i+1}" for i in range(len(strips))]
    schema = {k:"короткая реплика из 3–7 слов" for k in keys}
    ending = re.search(r"финал(?:ьная реплика)?[ :–—]*«([^»]+)»",prompt,re.I)
    system = EDITOR + " " + "Верни только JSON по этим ключам. На план одна строка, перенос выполнит монтаж: " + json.dumps(schema,ensure_ascii=False)
    for _ in range(2):
        result = router.vision_check(system,request,paths,max_tokens=520)
        if not result:
            break
        raw = result.text
        try:
            data = json.loads(raw[raw.index("{"):raw.rindex("}")+1])
            rows = data["lines"] if "lines" in data else [data[k] for k in keys]
            if not isinstance(rows,list) or len(rows)!=len(keys):
                raise ValueError("scene count")
            if ending:
                rows[-1] = ending[1]
            return address_dialogue(prompt,[fit_caption(row) for row in rows])
        except (ValueError,TypeError,KeyError):
            request += "\\nИсправь число планов. На каждый ключ нужна фраза из 3–7 слов. Предыдущий ответ "+raw[:600]
    raise RuntimeError("Invalid captions")

def position(strip, previous):
    gray = strip.convert("L")
    options = []
    for y in (176,102,210,134,80,195):
        band = gray.crop((0,y-4,540,y+32))
        pixels = sorted(band.getdata())
        low, high = pixels[len(pixels)//10],pixels[9*len(pixels)//10]
        dark = low > 136
        contrast = low if dark else 255-high
        score = contrast-.35*(high-low)-18*(abs(previous-y)<32)
        options.append((score,y,dark,high))
    _,y,dark,high = max(options)
    return y, dark, 0 if dark else round(min(.32,max(0,(high-118)/265)),3)

def build_video_reel(clips,path,work,*,router,prompt,report,total_seconds,
                     locked_timeline,source_cache,title,subtitle,brand_line):
    work.mkdir(exist_ok=True)
    rows = locked_timeline
    if len(rows)!=len(clips) or sum(r["frames"] for r in rows)!=total_seconds*30:
        raise ValueError("Invalid locked cut")
    samples = [source_cache.sample(Path(c),r["start"],r["frames"]/30) for c,r in zip(clips,rows)]
    strips = [s for s,_ in samples]
    report["stage"] = "captions"
    lines = [] if report["no_titles"] else story(router,prompt,strips,work)
    report.update(stage="encode",lines=lines,layout=[])
    args = ["ffmpeg","-nostdin","-loglevel","error","-y","-filter_complex_threads","3"]
    graph = []
    previous = -100
    for i,(c,r,(strip,light)) in enumerate(zip(clips,rows,samples)):
        n = r["frames"]
        size = n+6*(i>0)+6*(i<len(rows)-1)
        args += ["-ss",str(r["start"]),"-t",str(n/30),"-threads","2","-i",str(c)]
        sat = ImageStat.Stat(strip.convert("HSV")).mean[1]
        q = (f"[{i}:v]setpts=(PTS-STARTPTS)*{size}/{n},fps=30,tpad=stop_mode=clone:stop_duration=0.3,"
             f"trim=end_frame={size},settb=1/30,setpts=N,fps=30,scale=1080:1920:force_original_aspect_ratio=increase:"
             f"force_divisible_by=2,crop=1080:1920,setsar=1,format=yuv420p,"
             f"eq=saturation={max(.62,min(.96,1.04-sat/300)):.3f}:brightness={max(-.045,min(.025,(104-light)/950)):.3f}")
        if lines:
            previous,dark,dim = position(strip,previous)
            color = "0x22262a" if dark else "0xfff9eb"
            report["layout"].append([previous*6,color,dim])
            if dim:
                q += f",drawbox=w=iw:h=ih:color=black@{dim}:t=fill"
            for j,(font,value) in enumerate(zip(FONTS,lines[i])):
                p = work/f"line{i}_{j}.txt"
                p.write_text(value,encoding="utf8")
                fs = (54,78)[j]
                fs = int(fs*min(1,890/ImageFont.truetype(font,fs).getlength(value)))
                start = min(.95,size/90) if j else (.38 if i else -.4)
                end = size/30-(.05 if i==len(rows)-1 else .24)
                q += (f",drawtext=fontfile={font}:textfile={p}:expansion=none:fontsize={fs}:"
                      f"fontcolor={color}:x=(w-tw)/2:y={previous*6+j*95}:"
                      f"alpha='clip(min((t-{start})*3.4,({end}-t)*4),0,1)'")
        graph.append(q+f"[v{i}]")
    last = "v0"
    for i in range(1,len(rows)):
        offset = (sum(r["frames"] for r in rows[:i])-6)/30
        graph.append(f"[{last}][v{i}]xfade=duration=0.4:offset={offset},fps=30[x{i}]")
        last = f"x{i}"
    subprocess.run(args+["-filter_complex",";".join(graph),"-map",f"[{last}]","-an","-t",str(total_seconds),
                   "-pix_fmt","yuv420p","-c:v","libx264","-preset","veryfast","-crf","17","-threads","4",
                   "-maxrate","7500k","-bufsize","12M","-movflags","+faststart",str(path)],check=True,timeout=300)
    return dict(duration=probe_video(path)["duration"],continuity=verify_video_continuity(path))
