"""Private Reels edit. All imagery comes from the judge's locked time ranges."""
import json
import re
import subprocess
from pathlib import Path
from PIL import Image, ImageFont, ImageStat
from media_pipeline import verify_video_continuity, probe_video

FONTS = (str(Path(__file__).resolve().parent / "assets/fonts/Inter-Regular.ttf"),) * 2
TITLE_SIZES = (68,64)
INK_PAPER = 0xF7F3EA
INK_GRAPHITE = 0x1E1E21
EDITOR_LABEL = re.compile(r"^\s*[-—–]*\s*(?:титр|кадр|план|реплика|сцена|текст)\s*:", re.I)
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
    fonts = [ImageFont.truetype(f,size) for f,size in zip(FONTS,TITLE_SIZES)]
    if len(" ".join(words)) <= 24 and words and fonts[0].getlength(" ".join(words)) <= 818:
        return [" ".join(words)]
    options = []
    for i in range(1,len(words)):
        pair = [" ".join(words[:i])," ".join(words[i:])]
        if any(v in ("—","-","–") or not v.isprintable() for v in pair):
            continue
        widths = [f.getlength(v) for f,v in zip(fonts,pair)]
        if max(widths) <= 818:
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
            seen = set()
            for n, row in enumerate(rows):
                parts = [row] if isinstance(row, str) else row
                if not isinstance(parts,list) or not parts or not all(isinstance(v,str) for v in parts):
                    raise ValueError("Пустая или некорректная реплика")
                phrase = " ".join(parts).strip()
                exact = bool(ending and n == len(rows)-1)
                if not exact and (EDITOR_LABEL.match(phrase) or not re.search(r"[А-Яа-яЁё]",phrase)
                                  or not 2 <= len(phrase.split()) <= 8):
                    raise ValueError("Убери служебные метки. Напиши короткую законченную русскую реплику")
                key = " ".join(re.findall(r"[а-яё]+",phrase.casefold()))
                if key and key in seen and not exact:
                    raise ValueError("Не повторяй реплику. Новый план должен развить историю")
                seen.add(key)
            return address_dialogue(prompt,[fit_caption(row) for row in rows])
        except (ValueError,TypeError,KeyError) as exc:
            request += "\nИсправь: " + str(exc)[:200] + ". Предыдущий ответ: " + raw[:600]
    raise RuntimeError("Invalid captions")

def _linear(value):
    part = value / 255
    return part / 12.92 if part <= .04045 else ((part+.055)/1.055)**2.4


def position(strip, previous, caption=None, *, brightness=0., include_alignment=False):
    """Use the weaker frame and ink; never rely on an overall average."""
    options = []
    gray = strip.convert("L")
    widths = ([ImageFont.truetype(f,size).getlength(v) for f,size,v in zip(FONTS,TITLE_SIZES,caption)]
              if caption else [800])
    fg = {dark: sum(w*_linear((ink>>shift)&255) for w,shift in zip((.2126,.7152,.0722),(16,8,0)))
          for dark,ink in ((True,INK_GRAPHITE),(False,INK_PAPER))}
    luma = tuple(_linear(max(0,min(255,v+brightness*255))) for v in range(256))
    for y in (65,82,102,118,138,156,176,194,207):
        if (y+16*(len(widths)-1)+15)*6 > 1370:
            continue
        for align in ("center","left","right"):
            contrast = {False: [], True: []}
            for n in range(strip.width//180):
                for j,width in enumerate(widths):
                    left={"center":92+(818-width)/2,"left":92,"right":910-width}[align]
                    x0=n*180+int(left/6)
                    x1=max(x0+1,n*180+int((left+width)/6))
                    histogram=gray.crop((x0,y+16*j,x1,y+16*j+15)).histogram()
                    total,acc,bounds=sum(histogram),0,[]
                    for level,count in enumerate(histogram):
                        acc+=count
                        while len(bounds)<2 and acc >= total*(.1,.9)[len(bounds)]:
                            bounds.append(luma[level])
                    lo,hi=bounds
                    contrast[True].append((lo+.05)/(fg[True]+.05))
                    contrast[False].append((fg[False]+.05)/(hi+.05))
            for dark,vals in contrast.items():
                ratio=min(vals)
                score=ratio-(.12 if abs(previous-y)<22 else 0)+(.05 if align=="center" else 0)
                options.append((ratio>=4.5,score,y,dark,ratio,align))
    _,_,y,dark,ratio,align=max(options)
    result=(y,dark,round(ratio,2))
    return (*result,align) if include_alignment else result


def caption_window(strip, previous, lines, duration, brightness):
    """Prefer a full stable reading interval; shorten only if the words still fit."""
    count=strip.width//180
    spacing=duration/count
    start,end=.12,duration-.18
    y,dark,ratio,align=position(strip,previous,lines,brightness=brightness,include_alignment=True)
    if ratio>=4.5:
        return y,dark,ratio,align,start,end
    reading=max(2.1,.33*sum(len(x.split()) for x in lines)+.8)
    windows=[]
    # Candidate windows keep every sample in the reading interval; no single-frame approvals.
    for left,right in ((0,count-1),(1,count),(1,count-1)):
        a=max(start,left*spacing)
        b=min(end,right*spacing)
        if right<=left or b-a<reading:
            continue
        part=strip.crop((left*180,0,right*180,strip.height))
        py,pdark,pcontrast,palign=position(part,previous,lines,brightness=brightness,include_alignment=True)
        if pcontrast>=4.5:
            windows.append((b-a,pcontrast,py,pdark,palign,a,b))
    if windows:
        _,ratio,y,dark,align,start,end=max(windows)
    return y,dark,ratio,align,start,end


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
        size = n
        args += ["-ss",str(r["start"]),"-t",str(n/30),"-threads","2","-i",str(c)]
        sat = ImageStat.Stat(strip.convert("HSV")).mean[1]
        sat_gain = min(1.,max(.88,1.02-max(0.,sat-23.)/380))
        light_shift = min(.018,max(-.012,(92-light)/1400))
        q = (f"[{i}:v]setpts=(PTS-STARTPTS)*{size}/{n},fps=30,tpad=stop_mode=clone:stop_duration=0.3,"
             f"trim=end_frame={size},settb=1/30,setpts=N,fps=30,scale=1080:1920:force_original_aspect_ratio=increase:"
             f"force_divisible_by=2,crop=1080:1920,setsar=1,format=yuv420p,"
             f"eq=saturation={sat_gain:.3f}:brightness={light_shift:.3f}")
        report.setdefault("grade", []).append({"saturation_gain":round(sat_gain,3),
                                               "brightness":round(light_shift,3)})
        if lines:
            dense,_ = source_cache.sample(Path(c),r["start"],n/30,max(3,min(16,(n+14)//15)))
            previous,dark,ratio,align,start,end = caption_window(dense,previous,lines[i],n/30,light_shift)
            color = f"0x{INK_GRAPHITE if dark else INK_PAPER:06x}"
            text_x = {"center":"92+(818-tw)/2","left":"92","right":"910-tw"}[align]
            if ratio < 4.5 or end-start < 1.6:
                report["weak_layout"] = True
            report["layout"].append({"scene":i+1,"y":previous*6,"ink":color,
                                     "sample_contrast":ratio,"alignment":align,"font_sizes":list(TITLE_SIZES[:len(lines[i])]),
                                     "visible_from":start,"visible_to":round(end,2)})
            for j,(font,value,fs) in enumerate(zip(FONTS,lines[i],TITLE_SIZES)):
                p = work/f"line{i}_{j}.txt"
                p.write_text(value,encoding="utf8")
                delay = min(.6,max(0.,(end-start-.9)/3)) if j else 0
                q += (f",drawtext=fontfile={font}:textfile={p}:expansion=none:fontsize={fs}:"
                      f"fontcolor={color}:x={text_x}:y={previous*6+j*96}:"
                      f"alpha='clip(min((t-{start+delay})*5,({end}-t)*6),0,1)'")
        graph.append(q+f"[v{i}]")
    last = "assembled"
    graph.append("".join(f"[v{i}]" for i in range(len(rows))) + f"concat=n={len(rows)}:v=1:a=0,fps=30[{last}]")
    subprocess.run(args+["-filter_complex",";".join(graph),"-map",f"[{last}]","-an","-t",str(total_seconds),
                   "-pix_fmt","yuv420p","-c:v","libx264","-preset","veryfast","-crf","17","-threads","4",
                   "-maxrate","7500k","-bufsize","12M","-movflags","+faststart",str(path)],check=True,timeout=300)
    return dict(duration=probe_video(path)["duration"],continuity=verify_video_continuity(path))
