"""Private Reels edit. All imagery comes from the judge's locked time ranges."""
import json
import re
import subprocess
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont, ImageStat
from media_pipeline import verify_video_continuity, probe_video
from reel_reference_gate import REFERENCE
from reel_calibration import prompt_block
from reel_self_edit import self_edit

FONTS = ("Manrope_400Regular.ttf", "CormorantGaramond_400Regular_Italic.ttf")
TITLE_SIZES = (72, 82)
EDITOR = """Ты режиссёр миниатюр YOURSANCTUARY. Перед тобой выбранные планы в порядке монтажа.
Напиши очень короткую естественную историю по-русски, которую хочется переслать близкому.
Первая реплика цепляет сразу. Через бытовую мелочь в финале меняется смысл начала.
Покажи отношения через поступок или живую речь. Не описывай пейзаж. Без афоризмов,
назидания, пафоса, штампов, хештегов. Учитывай реальный ритм изображения.
В каждом плане 0–2 строки, пустой список означает паузу без букв.
Не разрывай реплику ради второй строки. Если нужен второй смысловой акцент, он появляется позже.
До 8 слов суммарно на план. Считай только то, что видно: не выдумывай жест или смену предмета.
Выполняй сюжет и точные реплики из задания. Верни только JSON {"lines":[["строка"],[],["строка","акцент"]]}.
""" + REFERENCE

def exact_lines(prompt, count):
    """Only adopt a complete, explicitly indexed set of exact quotes."""
    order = ("первого", "второго", "третьего", "четвёртого", "пятого",
             "шестого", "седьмого", "восьмого")
    matches = re.findall(r"точная реплика (" + "|".join(order) + r") плана:\s*«([^»]+)»",
                         prompt.replace("четвертого", "четвёртого"), flags=re.I)
    rows = {key.casefold(): text for key, text in matches}
    if len(matches) == count == len(rows) and all(key in rows for key in order[:count]):
        return [[rows[key]] for key in order[:count]]
    return None


def story(router, prompt, strips, work, *, report=None):
    mandated = exact_lines(prompt, len(strips))
    if mandated:
        if report is not None:
            report["caption_origin"] = "owner_exact_text"
        return mandated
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
    feedback = prompt_block("video")
    if feedback:
        request += "\n" + feedback
    if getattr(router, "self_edit_enabled", False) is True:
        rows, proof = self_edit(router, request, len(strips), paths)
        if report is not None:
            report["caption_origin"] = "agent_self_edited"
            report["caption_selection"] = proof
        return rows
    for _ in range(2):
        result = router.vision_check(EDITOR,request,paths,max_tokens=520)
        if not result:
            break
        raw = result.text
        try:
            rows = json.loads(raw[raw.index("{"):raw.rindex("}")+1])["lines"]
            if (isinstance(rows,list) and len(rows)==len(strips)
                    and any(rows)
                    and all(isinstance(row,list) and len(row)<=2 and
                            all(isinstance(v,str) and v.strip() and v.isprintable() and
                                ImageFont.truetype(f,40 if j==0 else 55).getlength(v)<900
                                for j,(v,f) in enumerate(zip(row,FONTS))) for row in rows)):
                return rows
        except (ValueError,TypeError,KeyError):
            pass
        request += "\nИсправь число списков и сократи длинные строки. Предыдущий ответ "+raw[:600]
    raise RuntimeError("Invalid captions")

def _luminance(value):
    n = value / 255
    return n / 12.92 if n <= .04045 else ((n + .055) / 1.055) ** 2.4


LUMA = tuple(_luminance(x) for x in range(256))


def layout(strip, lines, previous=None, *, large=False):
    """Compare sampled pixels directly behind the letter shapes on all three frames."""
    specs = []
    for j, (value, font) in enumerate(zip(lines, FONTS)):
        fs = TITLE_SIZES[j] if large else (54, 78)[j]
        fs = int(fs * min(1, 800 / ImageFont.truetype(font, fs).getlength(value)))
        scaled = ImageFont.truetype(font, max(1, round(fs / 6)))
        left, top, right, bottom = scaled.getbbox(value)
        glyph = Image.new("L", (right - left, bottom - top))
        ImageDraw.Draw(glyph).text((-left, -top), value, font=scaled, fill=255)
        mask = [(x, y) for y in range(glyph.height) for x in range(glyph.width)
                if glyph.getpixel((x, y)) >= 96]
        if not mask:
            raise ValueError("No visible glyphs in title")
        specs.append((fs, glyph.size, mask))
    gray = strip.convert("L")
    best = None
    for y in (45, 60, 75, 90, 105, 118, 130, 146, 160, 180, 198, 211, 226, 238):
        for align in ("center", "left", "right"):
            samples = []
            for j, (_, (width, height), mask) in enumerate(specs):
                x = {"center": (15 + 151 - width) // 2, "left": 15, "right": 151 - width}[align]
                yy = y + j * 16
                if x < 15 or x + width > 152 or yy + height > (253 if len(lines) == 1 else 228):
                    break
                for i in range(strip.width // 180):
                    values = sorted(gray.getpixel((i * 180 + x + xx, yy + dy)) for xx, dy in mask)
                    samples.append((values[len(values) // 10], values[len(values) * 9 // 10]))
            else:
                for dark in (False, True):
                    if dark:
                        ratio = min((LUMA[low] + .05) / (LUMA[30] + .05) for low, _ in samples)
                    else:
                        ratio = min((LUMA[243] + .05) / (LUMA[high] + .05) for _, high in samples)
                    score = (ratio + (.12 if align == "center" else 0)
                             + (.2 if y in (118, 160, 198) else 0) + (.1 if previous == y else 0))
                    if best is None or score > best[0]:
                        best = (score, y, align, dark, ratio)
    if best is None:
        raise ValueError("Title cannot fit the safe area")
    _, y, align, dark, ratio = best
    return y, align, dark, ratio, [fs for fs, _, _ in specs]


def timed_layout(source_cache, source, source_start, seconds, lines, previous, *, opening=False):
    """Use dense samples from the time the viewer actually sees the caption."""
    frames = max(3, round(2 * seconds))
    strip, _ = source_cache.sample(Path(source), source_start, seconds, frames)
    step = seconds / frames
    best = None
    for length in {max(3, round(2.7 / step)), max(3, round(3.6 / step)), frames}:
        length = min(length, frames)
        for index in range(frames - length + 1):
            window = strip.crop((180 * index, 0, 180 * (index + length), 320))
            placement = layout(window, lines, previous, large=True)
            ratio = placement[3]
            start = index * step + .10
            end = min(seconds - .06, (index + length) * step - .06)
            if end <= start:
                continue
            score = min(ratio, 6) + .24 * (end - start) - (.45 if opening else .06) * start
            if best is None or score > best[0]:
                best = score, placement, start, end
    if best is None:
        raise ValueError("Cannot place title within the window")
    _, placement, start, end = best
    return *placement, start, end


def build_video_reel(clips,path,work,*,router,prompt,report,total_seconds,
                     locked_timeline,source_cache,title,subtitle,brand_line):
    work.mkdir(exist_ok=True)
    rows = locked_timeline
    if len(rows)!=len(clips) or sum(r["frames"] for r in rows)!=total_seconds*30:
        raise ValueError("Invalid locked cut")
    samples = [source_cache.sample(Path(c),r["start"],r["frames"]/30) for c,r in zip(clips,rows)]
    strips = [s for s,_ in samples]
    lines = [] if report["no_titles"] else story(router,prompt,strips,work,report=report)
    report.update(lines=lines,layout=[])
    args = ["ffmpeg","-nostdin","-loglevel","error","-y","-filter_complex_threads","3"]
    graph = []
    previous = None
    for i,(c,r,(strip,light)) in enumerate(zip(clips,rows,samples)):
        n = r["frames"]
        size = n
        args += ["-ss",str(r["start"]),"-t",str(n/30),"-threads","2","-i",str(c)]
        sat = ImageStat.Stat(strip.convert("HSV")).mean[1]
        q = (f"[{i}:v]setpts=(PTS-STARTPTS)*{size}/{n},fps=30,tpad=stop_mode=clone:stop_duration=0.3,"
             f"trim=end_frame={size},settb=1/30,setpts=N,fps=30,scale=1080:1920:force_original_aspect_ratio=increase:"
             f"force_divisible_by=2,crop=1080:1920,setsar=1,format=yuv420p,"
             f"eq=saturation={max(.62,min(.96,1.04-sat/300)):.3f}:brightness={max(-.045,min(.025,(104-light)/950)):.3f}")
        if lines and lines[i]:
            previous, align, dark, ratio, sizes, caption_start, caption_end = timed_layout(
                source_cache, c, r["start"], n / 30, lines[i], previous, opening=i == 0)
            color = "0x1E1E21" if dark else "0xF7F3EA"
            report["layout"].append({"scene": i + 1, "y": previous * 6, "ink": color,
                                     "align": align, "sample_contrast": round(ratio, 2),
                                     "visible_from": round(caption_start, 2),
                                     "visible_to": round(caption_end, 2), "font_sizes": sizes})
            if ratio < 4.5 or caption_end - caption_start < 2.2:
                report["weak_layout"] = True
            x = {"center": "92+(818-tw)/2", "left": "92", "right": "910-tw"}[align]
            for j, (font, value, fs) in enumerate(zip(FONTS, lines[i], sizes)):
                p = work/f"line{i}_{j}.txt"
                p.write_text(value,encoding="utf8")
                start = caption_start + (min(.65, (caption_end - caption_start) / 3) if j else 0)
                end = caption_end
                q += (f",drawtext=fontfile={font}:textfile={p}:expansion=none:fontsize={fs}:"
                      f"fontcolor={color}:x={x}:y={previous*6+j*96}:"
                      f"alpha='clip(min((t-{start})*6,({end}-t)*6),0,1)'")
        graph.append(q+f"[v{i}]")
    # No blanket dissolution: it ghosts the gesture and changes the reviewed scene timing.
    # The collection already ranks adjacent shot endpoints and the final gate judges the cut.
    last = "assembled"
    graph.append("".join(f"[v{i}]" for i in range(len(rows))) + f"concat=n={len(rows)}:v=1:a=0,fps=30[{last}]")
    subprocess.run(args+["-filter_complex",";".join(graph),"-map",f"[{last}]","-an","-t",str(total_seconds),
                   "-pix_fmt","yuv420p","-c:v","libx264","-preset","veryfast","-crf","17","-threads","4",
                   "-maxrate","7500k","-bufsize","12M","-movflags","+faststart",str(path)],check=True,timeout=300)
    return dict(duration=probe_video(path)["duration"],continuity=verify_video_continuity(path))
