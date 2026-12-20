"""Сборка фото (Pillow) и вертикальных Reels (FFmpeg) из стоковых материалов."""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
from functools import cache
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps, ImageStat

from config import BASE_DIR
from color_correction import adaptive_grade, color_stats, grade_photo
from design_reference import REEL_STYLE_PATH

FONTS_DIR = BASE_DIR / "assets" / "fonts"
DESIGN = json.loads((BASE_DIR / "agent/design-system/v3/tokens.json").read_text(encoding="utf-8"))
PHOTO = DESIGN["photo"]
REEL = DESIGN["reel"]
FONTS = DESIGN["fonts"]
try:
    REEL_STYLE = json.loads(REEL_STYLE_PATH.read_text(encoding="utf-8"))
except (OSError, ValueError):
    REEL_STYLE = {}
REEL_MAX_BYTES = 19_000_000
REEL_W = 1080
REEL_H = 1920
REEL_CROP = (f"scale={REEL_W}:{REEL_H}:force_original_aspect_ratio=increase:force_divisible_by=2,"
             f"crop={REEL_W}:{REEL_H},setsar=1")
POST_W = 1080
POST_H = 1350
_FONT_FOR_FAMILY = {"Inter": "action", "Cormorant": "display", "Cormorant Garamond": "display",
                    "Manrope": "support", "Manrope Light": "support"}


def _reel_look(name=None):
    """Return (contrast/saturation/brightness or None, resolved name).

    The legacy path stays with REEL["grade"]. "original" skips eq and the
    automatic brightness correction entirely.
    """
    looks = REEL_STYLE.get("looks") if isinstance(REEL_STYLE, dict) else None
    if name and isinstance(looks, dict) and name in looks:
        values = looks[name]
        if isinstance(values, list) and len(values) == 3 and all(isinstance(v, (int, float)) for v in values):
            if name == "original":
                return None, name
            return tuple(float(v) for v in values), name
    return tuple(REEL["grade"]), "mds"


def _reel_profile(name):
    profiles = REEL_STYLE.get("profiles") if isinstance(REEL_STYLE, dict) else None
    if not name or not isinstance(profiles, dict) or name not in profiles:
        return None
    spec = profiles[name]
    if not isinstance(spec, list) or len(spec) != 4:
        return None
    family, size, line_height, tracking = spec
    font_key = _FONT_FOR_FAMILY.get(str(family))
    if not font_key:
        return None
    try:
        return {"name": name, "font_key": font_key, "size": int(size),
                "line_height": float(line_height), "tracking_em": float(tracking)}
    except (TypeError, ValueError):
        return None


def _text_width(draw, text, font, tracking=0.0):
    if not text:
        return 0.0
    return draw.textlength(text, font=font) + max(0, len(text) - 1) * tracking


def _text_bbox(draw, text, font, tracking=0.0):
    if not text:
        return (0, 0, 0, 0)
    if not tracking:
        return draw.textbbox((0, 0), text, font=font)
    boxes = []
    for index, char in enumerate(text):
        x = draw.textlength(text[:index], font=font) + index * tracking
        boxes.append(draw.textbbox((x, 0), char, font=font))
    return (min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes))


def _draw_text(draw, origin, text, font, fill, *, tracking=0.0, stroke_width=0, stroke_fill=None):
    if not text:
        return
    if not tracking:
        draw.text(origin, text, font=font, fill=fill, stroke_width=stroke_width, stroke_fill=stroke_fill)
        return
    x, y = origin
    for index, char in enumerate(text):
        offset = draw.textlength(text[:index], font=font) + index * tracking
        draw.text((x + offset, y), char, font=font, fill=fill, stroke_width=stroke_width, stroke_fill=stroke_fill)


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _load_font(preferred: str, size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    if preferred in FONTS.values():
        return ImageFont.truetype(str(FONTS_DIR / preferred), size)
    candidates = [
        FONTS_DIR / preferred,
        FONTS_DIR / "CormorantGaramond-Regular.ttf",
        FONTS_DIR / "Manrope-Light.ttf",
        FONTS_DIR / "Inter-Regular.ttf",
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
        Path(r"C:\Windows\Fonts\georgia.ttf"),
        Path(r"C:\Windows\Fonts\arial.ttf"),
    ]
    for path in candidates:
        if path.is_file():
            try:
                return ImageFont.truetype(str(path), size)
            except OSError:
                continue
    return ImageFont.load_default()


def _wrap_lines(draw: ImageDraw.ImageDraw, text: str, font: Any, max_width: int, tracking: float = 0.0) -> List[str]:
    words = (text or "").split()
    if not words:
        return []
    lines: List[str] = []
    cur = words[0]
    for w in words[1:]:
        cand = f"{cur} {w}"
        if _text_width(draw, cand, font, tracking) <= max_width:
            cur = cand
        else:
            lines.append(cur)
            cur = w
    lines.append(cur)
    return lines


def _add_top_bottom_gradient(rgba: Image.Image, alpha_max: int = 125) -> Image.Image:
    w, h = rgba.size
    grad = Image.new("RGBA", (1, h), (0, 0, 0, 0))
    px = grad.load()
    for y in range(h):
        ratio = y / max(1, h - 1)
        if ratio < 0.25:
            a = int(alpha_max * ((0.25 - ratio) / 0.25) ** 1.3)
        elif ratio > 0.70:
            a = int(alpha_max * ((ratio - 0.70) / 0.30) ** 1.3)
        else:
            a = 0
        px[0, y] = (10, 10, 12, a)
    return Image.alpha_composite(rgba, grad.resize((w, h), Image.Resampling.BILINEAR))


def _luminance(rgb):
    def linear(v):
        v=v/255
        return v/12.92 if v<=.04045 else ((v+.055)/1.055)**2.4
    return sum(w*linear(v) for w,v in zip((.2126,.7152,.0722),rgb))


def _legible_block(canvas, entries, *, revision=0):
    """Render every line from exact font bounds; prove contrast under the glyphs.

    The soft tonal correction is local, not an opaque text panel. The renderer
    never silently truncates text or accepts clipped/overlapping glyphs.
    """
    w,h=canvas.size
    boxes=[ImageDraw.Draw(canvas).textbbox(origin,line,font=font) for line,font,origin,_ in entries]
    if any(b[0]<0 or b[1]<0 or b[2]>w or b[3]>h for b in boxes):
        raise RuntimeError("Типографика: текст выходит за пределы холста")
    for i,a in enumerate(boxes):
        for b in boxes[i+1:]:
            if a[0]<b[2] and a[2]>b[0] and a[1]<b[3] and a[3]>b[1]:
                raise RuntimeError("Типографика: наложение строк")
    x0,y0=min(b[0] for b in boxes),min(b[1] for b in boxes)
    x1,y1=max(b[2] for b in boxes),max(b[3] for b in boxes)
    mean=ImageStat.Stat(canvas.convert('L').crop((x0,y0,x1,y1))).mean[0]
    dark=mean>=154
    ink=tuple(DESIGN["ink"]["graphite" if dark else "paper"])
    veil_rgb=(248,245,238) if dark else (12,15,18)
    halo=max(22,round(w*.045)); feather=max(8,halo//2)
    glyph_masks=[]
    for (line,font,origin,minimum),b in zip(entries,boxes):
        glyph=Image.new('L',(b[2]-b[0],b[3]-b[1]),0)
        ImageDraw.Draw(glyph).text((origin[0]-b[0],origin[1]-b[1]),line,font=font,fill=255)
        glyph_masks.append((b,glyph.point(lambda p:255 if p>=180 else 0),minimum))
    ink_y=_luminance(ink)
    for opacity in ((145,185,225,245) if revision else (0,55,100,145,185,225,245)):
        mask=Image.new('L',canvas.size,0)
        ImageDraw.Draw(mask).rounded_rectangle((x0-halo,y0-halo,x1+halo,y1+halo),radius=halo,fill=opacity)
        mask=mask.filter(ImageFilter.GaussianBlur(feather))
        veil=Image.new('RGBA',canvas.size,(*veil_rgb,0));veil.putalpha(mask)
        adjusted=Image.alpha_composite(canvas,veil)
        scores=[]
        for b,glyph,minimum in glyph_masks:
            ratios=[]
            for pixel,g in zip(adjusted.crop(b).convert('RGB').getdata(),glyph.getdata()):
                if not g:continue
                y=_luminance(pixel);ratios.append((max(y,ink_y)+.05)/(min(y,ink_y)+.05))
            if not ratios:raise RuntimeError('Типографика: нет отрисованных глифов')
            ratios.sort();p10=ratios[len(ratios)//10];scores.append((p10,minimum))
        if all(value>=minimum for value,minimum in scores):
            draw=ImageDraw.Draw(adjusted)
            for line,font,origin,_ in entries:draw.text(origin,line,font=font,fill=(*ink,255))
            return adjusted,boxes,[round(v,2) for v,_ in scores]
    raise RuntimeError('Типографика: контраст недостаточен на фоне')


def render_editorial_photo(
    source_path: Path | str,
    output_path: Path | str,
    *,
    size: Tuple[int, int] = (POST_W, POST_H),
    title: str = "",
    subtitle: str = "",
    brand_line: str = "",
    crop_anchor: str = "center",
    color_grade: str = "neutral",
    layout_revision: int = 0,
    layout_hints: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """Готовит фото 1080x1350 (4:5) или 1080x1920 (9:16) с аккуратной типографикой."""
    src = Path(source_path)
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    target_w, target_h = size
    anchors={"center":(.5,.5),"left":(.1,.5),"right":(.9,.5),"top":(.5,.1),"bottom":(.5,.9)}
    grades=PHOTO["grades"]
    if crop_anchor not in anchors or color_grade not in grades:raise ValueError("Неизвестный план кадрирования/цветокоррекции")
    with Image.open(src) as im:
        im = ImageOps.exif_transpose(im)
        im.load()
        orig_w, orig_h = im.size
        if min(orig_w, orig_h) < 400:
            raise RuntimeError(f"Исходное фото слишком маленькое: {orig_w}x{orig_h}")
        fitted = ImageOps.fit(im.convert("RGB"), (target_w, target_h), method=Image.Resampling.LANCZOS, centering=anchors[crop_anchor])

    # Индивидуальная коррекция фактического кадра; профиль — только подсказка.
    fitted, color_recipe = grade_photo(fitted, grades[color_grade])

    clean_title = (title or "").strip()
    clean_sub = (subtitle or "").strip()
    clean_brand = (brand_line or "").strip()

    text_boxes=[];contrast_scores=[]
    layout_name=None
    if clean_title or clean_sub or clean_brand:
        canvas=fitted.convert("RGBA")
        draw=ImageDraw.Draw(canvas)
        pad=max(64,round(target_w*PHOTO["margin"]))
        max_w=round(target_w*PHOTO["width"])
        # Actual fit, not truncation; a short title is required by the production contract.
        if clean_title:
            for sz in range(round(target_w*PHOTO["title"][0]/1080),round(target_w*PHOTO["title"][1]/1080)-1,-4):
                title_font=_load_font(FONTS["display"],sz)
                lines=_wrap_lines(draw,clean_title,title_font,max_w)
                if " ".join(lines)==" ".join(clean_title.split()) and len(lines)<=2 and all(draw.textlength(x,font=title_font)<=max_w for x in lines):
                    break
            else:raise RuntimeError("Титр не помещается без ухудшения читаемости")
            sub_font=_load_font(FONTS["support"],round(target_w*PHOTO["subtitle"]/1080))
            sub_lines=_wrap_lines(draw,clean_sub,sub_font,max_w) if clean_sub else []
            if " ".join(sub_lines)!=" ".join(clean_sub.split()) or len(sub_lines)>2 or any(draw.textlength(line,font=sub_font)>max_w for line in sub_lines):raise RuntimeError("Подзаголовок не помещается")
            entries=[(line,title_font,3.0) for line in lines]
            if sub_lines:entries += [(line,sub_font,4.5) for line in sub_lines]
            bounds=[draw.textbbox((0,0),line,font=font) for line,font,_ in entries]
            width=max(b[2]-b[0] for b in bounds)+12
            height=sum(b[3]-b[1]+round(target_w*.025) for b in bounds)
            # Place typography in comparatively quiet image space, without covering the whole scene.
            gray=fitted.convert("L")
            edge=gray.filter(ImageFilter.FIND_EDGES)
            options=[]
            for name,x,y in (("upper_left",pad,round(target_h*.13)),("lower_left",pad,round(target_h*.68)),("upper_right",target_w-pad-width,round(target_h*.13)),("lower_right",target_w-pad-width,round(target_h*.68)),("middle_left",pad,round(target_h*.43)),("center",(target_w-width)//2,round(target_h*.5-height/2)),("upper_center",(target_w-width)//2,round(target_h*.22))):
                if x<pad or x+width>target_w-pad or y+height>target_h-(145 if clean_brand else pad):continue
                region=(x,y,x+width,y+height)
                stat=ImageStat.Stat(gray.crop(region))
                texture=ImageStat.Stat(edge.crop(region)).mean[0]
                options.append((texture+stat.stddev[0]*.17,name,x,y,stat.mean[0]))
            if not options:raise RuntimeError("Нет безопасной композиционной зоны для титра")
            preferred={str(name) for name in (layout_hints or []) if str(name)}
            options.sort(key=lambda row:(row[0]*(.92 if row[1] in preferred else 1.0),
                                         0 if row[1] in preferred else 1))
            _,layout_name,x,y,_=options[min(layout_revision,len(options)-1)]
            cursor=y
            placed=[]
            for line,font,minimum in entries:
                bbox=draw.textbbox((0,0),line,font=font)
                origin=(x+((width-12-bbox[2]+bbox[0])//2 if "center" in layout_name else 0)-bbox[0],cursor-bbox[1])
                placed.append((line,font,origin,minimum))
                cursor+=bbox[3]-bbox[1]+round(target_w*.025)
            canvas,boxes,scores=_legible_block(canvas,placed,revision=layout_revision)
            text_boxes.extend(boxes);contrast_scores.extend(scores)
        if clean_brand:
            b_font=_load_font(FONTS["signature"],round(target_w*PHOTO["brand"]/1080))
            b=ImageDraw.Draw(canvas).textbbox((0,0),clean_brand,font=b_font)
            origin=(pad-b[0],target_h-pad-b[3])
            canvas,boxes,scores=_legible_block(canvas,[(clean_brand,b_font,origin,4.5)],revision=layout_revision)
            if any(a[0]<z[2] and a[2]>z[0] and a[1]<z[3] and a[3]>z[1] for a in text_boxes for z in boxes):
                raise RuntimeError('Типографика: фирменная строка перекрывает титр')
            text_boxes.extend(boxes);contrast_scores.extend(scores)
        final_img=canvas.convert("RGB")
    else:
        final_img=fitted

    if out.suffix.lower() == ".png":
        final_img.save(out, format="PNG", optimize=True)
    else:
        final_img.save(out, format="JPEG", quality=92, optimize=True, progressive=True)
    return {
        "design_version": DESIGN["version"],
        "path": str(out),
        "width": target_w,
        "height": target_h,
        "title_bbox_pct": _bbox_pct(text_boxes,target_w,target_h),
        "crop_anchor":crop_anchor,"color_grade":color_grade,"color_correction":color_recipe,"type_layout":layout_name,"authored_title":clean_title,
        "authored_subtitle":clean_sub,"authored_brand":clean_brand,"layout_revision":layout_revision,
        "text_boxes_px":[list(b) for b in text_boxes],"text_contrast_p10":contrast_scores,
        "source_width": orig_w,
        "source_height": orig_h,
        "bytes": out.stat().st_size,
        "sha256": file_sha256(out),
    }


def _bbox_pct(boxes,w,h):
    if not boxes:return None
    x0=min(b[0] for b in boxes);y0=min(b[1] for b in boxes);x1=max(b[2] for b in boxes);y1=max(b[3] for b in boxes)
    if x0<0 or y0<0 or x1>w or y1>h:raise RuntimeError("Титр выходит за поля")
    return [round(100*x0/w,4),round(100*y0/h,4),round(100*(x1-x0)/w,4),round(100*(y1-y0)/h,4)]


def _render_title_overlay_png(
    output_png: Path,
    title: str,
    subtitle: str = "",
    brand_line: str = "",
    *,
    samples=(),
    typography_revision=0,
    title_profile=None,
    size_factor=1.0,
    text_position=None,
    text_ink=None,
) -> Path:
    canvas = Image.new("RGBA", (REEL_W, REEL_H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)
    x = REEL["left"]
    width = REEL_W - 2*max(x, REEL["right"])
    dark_ink = str(text_ink or "").strip().lower() in ("dark", "graphite")
    ink_rgb = tuple(DESIGN["ink"]["graphite" if dark_ink else "paper"])
    ink = ink_rgb + (255,)
    profile = _reel_profile(title_profile)

    def fit_rows(text, font_key, sizes, limit, *, tracking_em=0.0):
        if not text.strip():
            return []
        sizes=[round(v*size_factor) for v in sizes] if text==title else sizes
        for size in range(sizes[0], sizes[1]-1, -4):
            font = _load_font(FONTS[font_key], size)
            tracking = tracking_em * size
            lines = _wrap_lines(draw, text, font, width, tracking)
            rows = []
            for line in lines:
                box = _text_bbox(draw, line, font, tracking)
                rows.append({"text": line, "font": font, "bbox": box, "tracking": tracking, "size": size})
            if len(rows) <= limit and all(r["bbox"][2]-r["bbox"][0] <= width for r in rows):
                return rows
        raise RuntimeError("Текст Reels не помещается в безопасную зону без сокращения")

    title_rows = []
    title_line_height = None
    if profile and title.strip():
        try:
            title_rows = fit_rows(title, profile["font_key"],
                                  [profile["size"], min(REEL["title"][1], profile["size"])], 3,
                                  tracking_em=profile["tracking_em"])
            title_line_height = profile["line_height"]
        except RuntimeError:
            title_rows = []
    if not title_rows and title.strip():
        title_rows = fit_rows(title, "action", REEL["title"], 3)
    subtitle_rows = fit_rows(subtitle, "support", [REEL["subtitle"]]*2, 2)
    body = []
    for index, row in enumerate(title_rows):
        if title_line_height is None:
            gap = 22
        else:
            gap = max(0, round(row["size"] * title_line_height) - (row["bbox"][3] - row["bbox"][1]))
        if index == len(title_rows) - 1 and subtitle_rows:
            gap = 22
        body.append({**row, "gap": gap})
    for row in subtitle_rows:
        body.append({**row, "gap": 22})
    # Stay inside the same MDS safe area, strengthening the signature only
    # when the previous version failed mobile readability.
    brand_size=REEL["brand"]+min(2,max(0,typography_revision))*8
    brand = fit_rows(brand_line, "action" if typography_revision else "signature", [brand_size]*2, 1)
    def quiet(center):
        costs=[]
        for sample in samples:
            w,h=sample.size
            region=sample.crop((round(w*.1),round(h*(center-.115)),round(w*.84),round(h*(center+.115))))
            stats=ImageStat.Stat(region)
            costs.append(stats.stddev[0]+stats.mean[0]*.16)
        return max(costs,default=0),abs(center-.5)
    center=None
    if text_position is not None:
        try:
            hint=float(text_position)
        except (TypeError, ValueError):
            hint=None
        if hint is not None:
            if hint>1:hint/=100.0
            if any(abs(hint-c)<1e-6 for c in REEL["centers"]):center=hint
    if center is None:
        center=min(REEL["centers"],key=quiet)
    height=sum((row["bbox"][3]-row["bbox"][1])+row["gap"] for row in body)-(body[-1]["gap"] if body else 0)
    bottom_limit=min(REEL["bodyBottom"],round(center*REEL_H+height/2))
    placements = []
    for rows, bottom in ((brand, REEL["brandBottom"]), (body, bottom_limit)):
        if bottom > REEL_H - REEL["bottom"]:
            raise RuntimeError("Нарушено нижнее поле Reels")
        for row in reversed(rows):
            height_px = row["bbox"][3]-row["bbox"][1]
            y = bottom - height_px
            if y < REEL["top"] or any(bottom > placed["y"] for placed in placements):
                raise RuntimeError("Пересечение строк или выход за границу Reels")
            origin = ((REEL_W-row["bbox"][2]+row["bbox"][0])//2-row["bbox"][0], bottom-row["bbox"][3])
            placements.append({**row, "origin": origin, "y": y})
            bottom = y - row.get("gap", 22)
    if placements:
        top = min(row["y"] for row in placements)
        # Keep the feather below the alpha threshold used to measure the title.
        shade = Image.new("L",(1,REEL_H))
        # Fade only around actual type. Preserve blacks on already dark frames.
        lower=max(row["origin"][1]+row["bbox"][3] for row in placements)
        if dark_ink:
            strength=0
            for frame in samples:
                w,h=frame.size
                hist=frame.crop((w//7,int(h*top/REEL_H),w-w//7,round(h*lower/REEL_H)+1)).convert("L").histogram()
                total=sum(hist)
                running=0
                low=255
                for value,count in enumerate(hist):
                    running+=count
                    if running>=.05*total:
                        low=value
                        break
                strength=max(strength,min(154,max(0,round(150-low))))
            if not samples:strength=60
            veil_rgb=(248,245,238)
        else:
            peak=0
            for frame in samples:
                w,h=frame.size
                hist=frame.crop((w//7,int(h*top/REEL_H),w-w//7,round(h*lower/REEL_H)+1)).convert("L").histogram()
                peak=max(peak,next(i for i in range(256) if sum(hist[:i+1])>=.95*sum(hist)))
            strength=min(154,max(0,round(255*(1-101/max(1,peak))))) if samples else 148
            veil_rgb=(0,0,0)
        if typography_revision:strength=max(strength,148)
        shade.putdata([round(strength*max(0,min(1,(y-top+250)/250,(lower+250-y)/250))) for y in range(REEL_H)])
        veil=Image.new("RGBA",canvas.size,(*veil_rgb,255))
        veil.putalpha(shade.resize(canvas.size))
        canvas=Image.alpha_composite(canvas,veil)
        draw = ImageDraw.Draw(canvas)
        for row in placements:
            _draw_text(draw,row["origin"],row["text"],row["font"],ink,tracking=row["tracking"],
                       stroke_width=min(2,typography_revision),
                       stroke_fill=tuple(DESIGN["ink"]["paper" if dark_ink else "graphite"])+(255,))

    canvas.save(output_png, format="PNG")
    return output_png


def probe_video(path: Path | str) -> Dict[str, Any]:
    proc = subprocess.run(
        ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
        capture_output=True,
        text=True,
        timeout=60,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"ffprobe error: {proc.stderr[:200]}")
    info = json.loads(proc.stdout)
    streams = info.get("streams") or []
    v = next((s for s in streams if s.get("codec_type") == "video"), None)
    if not v:
        raise RuntimeError("В файле нет видеопотока")
    duration = float((info.get("format") or {}).get("duration") or v.get("duration") or 0)
    return {
        "duration": duration,
        "width": int(v.get("width") or 0),
        "height": int(v.get("height") or 0),
        "codec": v.get("codec_name"),
    }


def _run_ffmpeg(args: Sequence[str], timeout: int = 300) -> None:
    proc = subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-y", *args],
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"FFmpeg error: {proc.stderr[:300]}")


class VideoContinuityError(RuntimeError):
    """An objective black-frame or source-window problem, not an art judgment."""


def sharpness_metrics(image: Image.Image) -> Dict[str, Any]:
    """Cheap, deterministic edge-energy screen for hard source blur.

    The score is deliberately block-local: a sharp subject against intentionally
    blurred background (bokeh) must not be rejected as a blurred source.
    """
    gray = ImageOps.fit(image.convert("L"), (360, 640), method=Image.Resampling.LANCZOS)
    edges = gray.filter(
        ImageFilter.Kernel((3, 3), (0, 1, 0, 1, -4, 1, 0, 1, 0), scale=1, offset=128)
    )

    def score(box):
        return round(float(ImageStat.Stat(edges.crop(box)).stddev[0]), 3)

    blocks = []
    for row in range(4):
        for col in range(3):
            x0, y0 = col * 120, row * 160
            blocks.append(score((x0, y0, x0 + 120, y0 + 160)))
    return {
        "global_stddev": score((0, 0, 360, 640)),
        "center_stddev": score((120, 160, 240, 480)),
        "best_block_stddev": max(blocks),
        "block_scores": blocks,
    }


def sharpness_metrics_from_frames(paths: Sequence[Path | str]) -> Dict[str, Any]:
    samples = []
    for path in paths:
        with Image.open(path) as im:
            samples.append(sharpness_metrics(im))
    if not samples:
        return {"samples": [], "best_block_stddev": 0, "center_stddev": 0, "global_stddev": 0}
    return {
        "samples": samples,
        "best_block_stddev": min(s["best_block_stddev"] for s in samples),
        "center_stddev": min(s["center_stddev"] for s in samples),
        "global_stddev": min(s["global_stddev"] for s in samples),
    }


def black_intervals(path, *, source=False, duration=None, look=None, start=0.0):
    """Decode real frames, flag near-black full screens, never interpret lighting as a story.

    98% of the image below the normalized 5% luminance threshold; minimum
    interval zero. The source scan uses the output crop before adaptive grading;
    the final export is separately decoded and checked for black intervals.
    """
    limit=float(duration or probe_video(path)["duration"])
    if source:limit=min(limit,60.0)
    vf=("fps=30,scale=90:160:force_original_aspect_ratio=increase:force_divisible_by=2,"
        "crop=90:160," if source else "scale=90:160,")+ "blackdetect=d=0:pix_th=0.05:pic_th=0.98"
    seek = ["-ss", f"{start:.6f}"] if start else []
    p=subprocess.run(["ffmpeg","-nostdin","-v","info","-xerror",*seek,"-i",str(path),"-t",f"{limit:.6f}",
                      "-map","0:v:0","-an","-vf",vf,"-f","null","-"],capture_output=True,text=True,timeout=100)
    if p.returncode:raise VideoContinuityError("Не удалось полностью декодировать видео для контроля непрерывности")
    results=[]
    for a,b in re.findall(r"black_start:([0-9.]+)\s+black_end:([0-9.]+)",p.stderr):
        start,end=max(0.,float(a)),min(limit,float(b))
        if end>=start:results.append((start,end))
    # FFmpeg can report black_start with black_end at the same final timestamp.
    return {"scan_seconds":limit,"black_intervals":results,"threshold_pct":98,"normalized_pixel_threshold":.05}


def longest_clean_window(scan):
    """Select a contiguous non-black span with two-frame margins at black cuts."""
    end=float(scan["scan_seconds"]);start=0.;clean=[];margin=2/30
    for a,b in sorted(scan["black_intervals"]):
        if a-start>margin:clean.append((start,max(start,a-margin)))
        start=max(start,min(end,b+margin))
    if end>start:clean.append((start,end))
    if not clean:raise VideoContinuityError("Исходник не содержит непрерывного светового окна без чёрного экрана")
    return max(clean,key=lambda w:w[1]-w[0])


def verify_video_continuity(path):
    report=black_intervals(path)
    if report["black_intervals"]:
        raise VideoContinuityError("Точный экспорт содержит чёрные кадры: "+str(report["black_intervals"][:5]))
    return report


def reel_timeline(clips, seconds, plan=None):
    """Allocate exact 30fps timeline from real clip lengths; no looping or synthesis."""
    count=len(clips)
    if not 2<=count<=8:raise RuntimeError("Reels требует 2–8 разных исходных клипов")
    if plan and len(plan)!=count:raise RuntimeError("Неполный монтажный план")
    total_frames=round(float(seconds)*30)
    capacities=[max(0,int((duration-.12)*30)) for _,duration in clips]
    if sum(capacities)<total_frames or any(n<30 for n in capacities):
        raise RuntimeError("Реальных исходников недостаточно для заказанной длины")
    # Strong short opening, development, spacious finish. For two clips, the
    # second delivers both transition and resolution.
    weights=[.30,.70] if count==2 else [2]+[1]*(count-2)+[3]
    if plan:
        weights=[x["weight"] for x in plan]
    frames=[max(30,min(capacities[i],round(total_frames*weights[i]/sum(weights)))) for i in range(count)]
    while sum(frames)>total_frames:
        i=max(range(count),key=lambda j:frames[j]-30)
        if frames[i]<=30:raise RuntimeError("Недостаточно кадров на монтаж")
        frames[i]-=1
    while sum(frames)<total_frames:
        i=max(range(count),key=lambda j:capacities[j]-frames[j])
        if frames[i]>=capacities[i]:raise RuntimeError("Недостаточно исходных кадров")
        frames[i]+=1
    rows=[]
    for i,(_,duration) in enumerate(clips):
        fraction=plan[i]["start_fraction"] if plan else .15
        start=max(0,(duration-frames[i]/30-.1)*fraction)
        rows.append({"start":round(start,3),"frames":frames[i],"duration":frames[i]/30,
                     "role":("hook" if i==0 else "resolution" if i==count-1 else "transition")})
    return rows


def sample_reel_shot(path: Path, start: float, duration: float, frames: int = 3) -> tuple[Image.Image, float]:
    """Один проход по отрезку монтажа даёт и кадры 9:16, и среднюю яркость."""
    width, height = 180, 320
    filters = (f"setpts=PTS-STARTPTS,fps={frames / duration:.8f},"
               f"scale={width}:{height}:force_original_aspect_ratio=increase:force_divisible_by=2,"
               f"crop={width}:{height},format=rgb24")
    raw = subprocess.check_output([
        "ffmpeg", "-nostdin", "-v", "error", "-xerror", "-ss", str(start), "-t", str(duration),
        "-i", str(path), "-an", "-vf", filters, "-frames:v", str(frames), "-f", "rawvideo", "-"
    ], timeout=45)
    size = width * height * 3
    if len(raw) != size * frames:
        raise VideoContinuityError("Не удалось получить все кадры монтажного отрезка.")
    strip = Image.new("RGB", (width * frames, height))
    for i in range(frames):
        image = Image.frombytes("RGB", (width, height), raw[i * size:(i + 1) * size])
        strip.paste(image, (i * width, 0))
    return strip, ImageStat.Stat(strip.convert("L")).mean[0]


class ReelSourceCache:
    """Временные исходники неизменны в пределах одного задания, включая замену сцен."""

    def __init__(self) -> None:
        self.probe = cache(probe_video)
        self.scan = cache(black_intervals)
        self.sample = cache(sample_reel_shot)

    def clips(self, paths: Sequence[Path | str]) -> list[tuple[Path, float]]:
        clips = []
        for source in paths:
            path = Path(source)
            if not path.is_file():
                raise RuntimeError("Утрачен один из проверенных исходников")
            meta = self.probe(path)
            if meta["duration"] < 1.5 or min(meta["width"], meta["height"]) < 240:
                raise RuntimeError("Клип не подходит для монтажа")
            clips.append((path, meta["duration"]))
        return clips

    def replacement(self, path: Path, row: dict[str, Any], fraction: float) -> dict[str, Any] | None:
        """Резерв не должен сдвигать утверждённые отрезки остальных планов."""
        length = self.clips([path])[0][1]
        # Сканируем только начало резерва. Длинный исходник не нужен целиком.
        span = min(length, row["duration"] + 3)
        scan = self.scan(path, source=True, duration=span, look=None)
        start, end = longest_clean_window(scan)
        if end - start < row["duration"] + .12:
            return None
        offset = (end - start - row["duration"] - .1) * fraction
        return {"role": row["role"], "frames": row["frames"], "duration": row["duration"],
                "start": round(start + offset, 3), "source_clean_window": [round(start, 3), round(end, 3)],
                "source_black_intervals": scan["black_intervals"]}

    def timeline(self, valid_clips: Sequence[tuple[Path, float]], total_seconds: float,
                 edit_plan: list[dict[str, float]] | None, color_look: str | None = None,
                 edit_revision: int = 0) -> list[dict[str, Any]]:
        """Фиксируем точки монтажа до проверки, чтобы не менять уже оценённые кадры."""
        if edit_revision and edit_plan:
            edit_plan=[{**r,"start_fraction":1-float(r["start_fraction"])} for r in edit_plan]
        clips = [(path, min(length, 60.0)) for path, length in valid_clips]
        timeline = reel_timeline(clips, total_seconds, edit_plan)
        # Декодируем только выбранные отрезки с полями для сдвига первого плана.
        windows = []
        for i, ((path, length), row) in enumerate(zip(clips, timeline)):
            margin = 1.25 if i == 0 else .15
            left = max(0., row["start"] - margin)
            right = min(length, row["start"] + row["duration"] + margin)
            scan = self.scan(path, source=True, start=left, duration=right-left, look=color_look)
            if scan["black_intervals"]:
                break
            windows.append((left, right))
        if len(windows) < len(clips):
            # При затемнении пересчитываем монтаж по полным чистым окнам, как и раньше.
            scans = [self.scan(p, source=True, duration=d, look=color_look) for p, d in clips]
            windows = [longest_clean_window(scan) for scan in scans]
            clean = [(p, b-a) for (p, _), (a, b) in zip(clips, windows)]
            timeline = reel_timeline(clean, total_seconds, edit_plan)
            for row, (left, _), scan in zip(timeline, windows, scans):
                row["start"] = round(row["start"] + left, 3)
                row["source_black_intervals"] = scan["black_intervals"]
        for row, (left, right) in zip(timeline, windows):
            row["source_clean_window"] = [round(left, 3), round(right, 3)]
            row.setdefault("source_black_intervals", [])
        # Уточняем начало первого плана по движению.
        from reel_control import best_opening
        opening=timeline[0]
        start,end=windows[0]
        left=max(start,opening["start"]-1.25)
        span=min(end-left,opening["duration"]+2.5)
        raw=subprocess.check_output(["ffmpeg","-v","error","-nostdin","-ss",str(left),
            "-i",str(valid_clips[0][0]),"-t",str(span),"-an","-vf",
            "fps=4,scale=36:64:force_original_aspect_ratio=increase,crop=36:64,format=gray",
            "-f","rawvideo","-"],timeout=45)
        samples=[raw[i:i+2304] for i in range(0,len(raw)-2303,2304)]
        proposed=opening["start"]
        offset=left+best_opening(samples,opening["duration"],proposed-left)
        if abs(offset-proposed)<=1 and offset+opening["duration"]+.1<=end:
            opening["start"]=offset
        opening["motion_adjustment_seconds"]=round(opening["start"]-proposed,3)
        opening["start"] = round(opening["start"], 3)
        return timeline


def _reel_rate(seconds: float, segments: int) -> list[str]:
    """Резерв на контейнер и полсекунды буфера на каждую независимую кодировку."""
    kbps = min(12_000, int(REEL_MAX_BYTES * 8 * 0.94 / (seconds + segments * 0.5) / 1000))
    return ["-maxrate", f"{kbps}k", "-bufsize", f"{kbps // 2}k"]


def build_video_reel(
    clip_paths: Sequence[Path | str],
    output_path: Path | str,
    workdir: Path | str,
    *,
    title: str = "",
    subtitle: str = "",
    brand_line: str = "Твое пространство",
    total_seconds: float = 10.0,
    edit_plan=None,
    locked_timeline=None,
    source_cache: ReelSourceCache | None = None,
    size_factor=1.0,
    exposure=0.0,
    edit_revision=0,
    typography_revision=0,
    cache_dir: Path | str | None = None,
    title_profile=None,
    color_look=None,
    text_position=None,
    text_ink=None,
    preserve_color=False,
    previous_exposure=0.0,
) -> Dict[str, Any]:
    """Монтирует вертикальный 1080x1920 30fps H.264 без аудиопотока (OPERATOR §4–5)."""
    if not clip_paths:
        raise RuntimeError("Нет видеоклипов для монтажа")
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    work = Path(workdir)
    work.mkdir(parents=True, exist_ok=True)
    cache = Path(cache_dir) if cache_dir else None
    if cache:
        cache.mkdir(parents=True, exist_ok=True)

    sources = source_cache or ReelSourceCache()
    valid_clips = sources.clips(clip_paths)
    grade,look_name=_reel_look(color_look)
    if locked_timeline is not None:
        timeline=[dict(row) for row in locked_timeline]
        if len(timeline)!=len(valid_clips) or sum(row["frames"] for row in timeline)!=round(total_seconds*30):
            raise RuntimeError("Не удалось сохранить исходный монтаж")
        for row,(_,length) in zip(timeline,valid_clips):
            if row["start"]<0 or row["start"]+row["duration"]>length+.05 or abs(row["duration"]*30-row["frames"])>.05:
                raise RuntimeError("Исходная точка монтажа недоступна")
    else:
        timeline = sources.timeline(valid_clips, total_seconds, edit_plan, color_look, edit_revision)
    with_title = any(text and text.strip() for text in (title, subtitle, brand_line))
    rate = [] if with_title else _reel_rate(total_seconds, len(valid_clips))
    segments: List[Path] = []
    boundaries: List[float] = []
    cache_hits = 0

    previous_light = None
    for idx, (clip_path, clip_dur) in enumerate(valid_clips):
        seg_len = timeline[idx]["duration"]
        row = timeline[idx]
        if preserve_color and "brightness" in row:
            # Preserve existing edits unless the owner requested exposure changes.
            prior = row.get("color_correction", {})
            contrast = float(prior.get("contrast", grade[0] if grade is not None else 1.0))
            saturation = float(prior.get("saturation", grade[1] if grade is not None else 1.0))
            shift = float(row["brightness"]) - float(previous_exposure) + exposure
            light = float(row.get("mean_luma", 0))
            recipe = {**prior, "policy": prior.get("policy", "preserved-legacy"),
                      "contrast": contrast, "saturation": saturation}
        elif grade is None:
            contrast, saturation, shift = 1.0, 1.0, exposure
            light = float(row.get("mean_luma", 0))
            recipe = {"policy": "original", "contrast": contrast, "saturation": saturation}
        else:
            strip, _ = sources.sample(clip_path, row["start"], seg_len)
            stats = color_stats(strip)
            contrast, saturation, shift = adaptive_grade(stats, grade, previous=previous_light)
            shift += exposure
            light = stats["mean"] * 255
            previous_light = stats["mean"]
            recipe = {"policy": "adaptive-v1", "source": {k: round(v, 4) for k, v in stats.items()},
                      "contrast": contrast, "saturation": saturation}
        shift = round(shift, 4)
        recipe["brightness"] = shift
        row.update(mean_luma=round(light, 1), brightness=shift, color_correction=recipe)
        # A byte-identical render recipe has the same segment; reuse it across
        # a title-only or one-shot repair instead of re-encoding every clip.
        seg_key = hashlib.sha256(json.dumps({
            "source": file_sha256(clip_path),
            "start": round(timeline[idx]["start"], 3),
            "frames": int(timeline[idx]["frames"]),
            "duration": round(seg_len, 6),
            "width": REEL_W, "height": REEL_H, "fps": 30,
            "start_pts": 0, "rate": rate, "preset": "veryfast",
            "grade": [contrast, saturation, shift],
            "look": look_name, "brightness": round(shift, 4),
        }, sort_keys=True).encode()).hexdigest()
        seg_path = (cache / f"seg-{seg_key}.mp4") if cache else (work / f"seg_{idx}.mp4")
        vf = (
            REEL_CROP + ",setpts=PTS-STARTPTS,fps=30,"
            + (f"eq=contrast={contrast}:saturation={saturation}:brightness={shift:.4f}," if (contrast, saturation, shift) != (1.0, 1.0, 0.0) else "")
            + "format=yuv420p"
        )
        if cache and seg_path.is_file():
            cache_hits += 1
        else:
            render_path = seg_path.with_name(seg_path.stem + ".part.mp4") if cache else seg_path
            _run_ffmpeg(
                [
                    "-ss",
                    f"{timeline[idx]['start']:.3f}",
                    "-t",
                    f"{seg_len + .1:.6f}",
                    "-i",
                    str(clip_path),
                    "-map",
                    "0:v:0",
                    "-an",
                    "-vf",
                    vf,
                    "-c:v",
                    "libx264",
                    "-preset",
                    "veryfast",
                    *rate,
                    "-profile:v", "high",
                    "-crf",
                    "19",
                    "-pix_fmt",
                    "yuv420p",
                    "-r",
                    "30",
                    "-frames:v",str(timeline[idx]["frames"]),
                    str(render_path),
                ]
            )
            if cache:
                render_path.replace(seg_path)
        segments.append(seg_path)
        boundaries.append(round(sum(row["frames"] for row in timeline[:idx+1]) / 30, 6))

    # Длительность MP4 округлена до миллисекунд. Для склейки берём точное число кадров.
    merged = work / "merged.mp4"
    if cache:
        merged_key = hashlib.sha256(
            "\n".join(f'{file_sha256(seg)}:{row["frames"]}' for seg, row in zip(segments, timeline)).encode()
        ).hexdigest()
        merged = cache / f"merged-{merged_key}.mp4"
    merged_hit = bool(cache and merged.is_file())
    if not merged_hit:
        concat_list = work / "concat.txt"
        concat_list.write_text(
            "".join(f"file '{seg.resolve().as_posix()}'\nduration {row['frames'] / 30:.9f}\n"
                    for seg, row in zip(segments, timeline)),
            encoding="utf-8",
        )
        target = merged.with_suffix(".part.mp4") if cache else merged
        _run_ffmpeg(["-f", "concat", "-safe", "0", "-i", str(concat_list), "-c", "copy", str(target)])
        if cache:
            target.replace(merged)
    merged_dur = probe_video(merged)["duration"]

    title_bbox=None
    if with_title:
        # Test several positions across the merged footage before setting one stable axis.
        raw=subprocess.check_output(["ffmpeg","-nostdin","-v","error","-i",str(merged),
            "-vf","fps=2,scale=90:160,format=gray","-f","rawvideo","-"],timeout=90)
        samples=[Image.frombytes("L",(90,160),raw[i:i+14400]) for i in range(0,len(raw),14400)]
        if not samples:raise RuntimeError("Нет кадров для компоновки")
        overlay_png = _render_title_overlay_png(work / "title_overlay.png", title, subtitle, brand_line,samples=samples,size_factor=size_factor,
                                                typography_revision=typography_revision,title_profile=title_profile,
                                                text_position=text_position,text_ink=text_ink)
        with Image.open(overlay_png) as overlay:
            bbox=overlay.getchannel("A").point(lambda a:255 if a>160 else 0).getbbox()
            title_bbox=_bbox_pct([bbox] if bbox else [],REEL_W,REEL_H)
        t_start = round(merged_dur * REEL["entry"], 2)
        t_end = round(merged_dur, 2)
        _run_ffmpeg(
            [
                "-i",
                str(merged),
                "-loop",
                "1",
                "-framerate",
                "30",
                "-i",
                str(overlay_png),
                "-filter_complex",
                f"[0:v][1:v]overlay=0:0:shortest=1:enable='between(t,{t_start:.2f},{t_end:.2f})'[v]",
                "-map",
                "[v]",
                "-an",
                "-shortest",
                "-t",
                f"{merged_dur:.2f}",
                "-c:v",
                "libx264",
                "-profile:v",
                "high",
                "-level",
                "4.1",
                "-preset",
                "veryfast",
                *_reel_rate(total_seconds, 1),
                "-crf",
                "19",
                "-pix_fmt",
                "yuv420p",
                "-r",
                "30",
                "-movflags",
                "+faststart",
                "-map_metadata",
                "-1",
                str(out),
            ]
        )
    else:
        # Все отрезки уже закодированы в H.264 с ограничением размера.
        _run_ffmpeg(["-i", str(merged), "-map", "0:v:0", "-c:v", "copy",
                     "-movflags", "+faststart", "-map_metadata", "-1", str(out)])

    final_meta = probe_video(out)
    continuity=verify_video_continuity(out)
    profile = _reel_profile(title_profile)
    return {
        "design_version": DESIGN["version"],
        "path": str(out),
        "width": final_meta["width"],
        "height": final_meta["height"],
        "duration": round(final_meta["duration"], 3),
        "bytes": out.stat().st_size,
        "sha256": file_sha256(out),
        "clips_used": len(segments),
        "editorial_timeline":timeline,
        "continuity":continuity,
        "title_bbox_pct": title_bbox,
        "cut_times": boundaries[:-1],
        "title_start": t_start if with_title else None,
        "render_cache": {"segment_hits": cache_hits, "merged_hit": merged_hit},
        "style_recipe": {"look": look_name, "grade": list(grade) if grade is not None else None,
                          "color_policy": "preserved" if preserve_color else ("original" if grade is None else "adaptive-v1"),
                         "title_profile": profile["name"] if profile else None,
                         "font": FONTS[profile["font_key"]] if profile else FONTS["action"],
                         "text_position": text_position, "text_ink": text_ink},
    }


def reel_plan_preview(
    clip_paths: Sequence[Path | str],
    plan,
    output_dir: Path | str,
    *,
    title: str = "",
    subtitle: str = "",
    brand_line: str = "",
    title_profile=None,
    color_look=None,
    text_position=None,
    text_ink=None,
) -> Dict[str, Any]:
    """Pre-build storyboard plus a real title-overlay proof, not a finished reel."""
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    frames = []
    grade,look_name=_reel_look(color_look)
    previous_light = None
    preview_grades = []
    for index, raw_clip in enumerate(clip_paths):
        meta = probe_video(raw_clip)
        fraction = float(plan[index].get("start_fraction", .15)) if plan else .15
        usable = max(.2, meta["duration"] - 1.2)
        at = max(.15, min(meta["duration"] - .15, .15 + fraction * usable))
        dest = out / f"plan-shot-{index + 1}.jpg"
        if grade is None:
            contrast, saturation, brightness = 1.0, 1.0, 0.0
        else:
            sample_start = min(at, max(0.0, meta["duration"] - 1.0))
            sample_duration = min(1.0, meta["duration"] - sample_start)
            strip, _ = sample_reel_shot(Path(raw_clip), sample_start, sample_duration)
            stats = color_stats(strip)
            contrast, saturation, brightness = adaptive_grade(stats, grade, previous=previous_light)
            previous_light = stats["mean"]
        preview_grades.append([contrast, saturation, brightness])
        _run_ffmpeg([
            "-ss", f"{at:.3f}", "-i", str(raw_clip), "-frames:v", "1",
            "-vf", (
                REEL_CROP + ","
                + (f"eq=contrast={contrast}:saturation={saturation}:brightness={brightness}," if grade is not None else "")
                + "format=yuv420p"
            ),
            "-q:v", "2", str(dest),
        ])
        frames.append(dest)
    if not frames:
        raise RuntimeError("Нет кадров для раскадровки")

    thumb_w, thumb_h = 270, 480
    columns = min(3, max(1, len(frames)))
    rows = max(1, (len(frames) + columns - 1) // columns)
    board = Image.new("RGB", (columns * thumb_w, rows * thumb_h), (7, 7, 9))
    draw = ImageDraw.Draw(board)
    label_font = _load_font("Manrope-Light.ttf", 26)
    for index, frame_path in enumerate(frames):
        with Image.open(frame_path) as im:
            board.paste(ImageOps.fit(im.convert("RGB"), (thumb_w, thumb_h), method=Image.Resampling.LANCZOS),
                        ((index % columns) * thumb_w, (index // columns) * thumb_h))
        x, y = (index % columns) * thumb_w, (index // columns) * thumb_h
        draw.rectangle((x + 8, y + 8, x + 74, y + 48), fill=(7, 7, 9))
        draw.text((x + 20, y + 12), str(index + 1), font=label_font, fill=(245, 245, 240))
    storyboard = out / "plan-storyboard.jpg"
    board.save(storyboard, format="JPEG", quality=88, optimize=True)

    title_preview = None
    if (title or "").strip() or (subtitle or "").strip() or (brand_line or "").strip():
        samples = []
        for frame_path in frames:
            with Image.open(frame_path) as im:
                samples.append(ImageOps.fit(im.convert("RGB"), (90, 160), method=Image.Resampling.LANCZOS))
        overlay = _render_title_overlay_png(out / "plan-title-overlay.png", title, subtitle, brand_line,
                                            samples=samples, typography_revision=0, title_profile=title_profile,
                                            text_position=text_position, text_ink=text_ink)
        with Image.open(frames[min(1, len(frames) - 1)]) as bg, Image.open(overlay) as layer:
            composed = Image.alpha_composite(bg.convert("RGBA"), layer.convert("RGBA"))
            composed = composed.convert("RGB").resize((540, 960), Image.Resampling.LANCZOS)
            title_preview = out / "plan-title.jpg"
            composed.save(title_preview, format="JPEG", quality=88, optimize=True)
    profile = _reel_profile(title_profile)
    return {"storyboard": str(storyboard), "title": str(title_preview) if title_preview else None, "frames": [str(x) for x in frames],
            "style_recipe": {"look": look_name, "grade": list(grade) if grade is not None else None,
                              "color_policy": "original" if grade is None else "adaptive-v1", "preview_grades": preview_grades,
                             "title_profile": profile["name"] if profile else None,
                             "font": FONTS[profile["font_key"]] if profile else FONTS["action"],
                             "text_position": text_position, "text_ink": text_ink}}


def extract_contact_sheet(
    video_path: Path | str,
    output_jpg: Path | str,
    *,
    frame_count: int = 4,
) -> Path:
    """Извлекает реальные кадры по таймлайну и склеивает их в контакт-лист 2x2."""
    vpath = Path(video_path)
    out = Path(output_jpg)
    out.parent.mkdir(parents=True, exist_ok=True)
    dur = max(1.0, probe_video(vpath)["duration"])
    timestamps = [
        round(min(dur - 0.15, max(0.2, dur * (i + 0.5) / frame_count)), 2)
        for i in range(frame_count)
    ]

    thumbs: List[Image.Image] = []
    for idx, ts in enumerate(timestamps):
        frame_file = out.parent / f"_frame_{idx}.jpg"
        _run_ffmpeg(["-ss", f"{ts:.2f}", "-i", str(vpath), "-frames:v", "1", "-q:v", "3", str(frame_file)])
        with Image.open(frame_file) as im:
            thumbs.append(ImageOps.fit(im.convert("RGB"), (540, 960), method=Image.Resampling.LANCZOS))
        frame_file.unlink(missing_ok=True)

    sheet = Image.new("RGB", (1080, 1920), (14, 14, 16))
    positions = [(0, 0), (540, 0), (0, 960), (540, 960)]
    draw = ImageDraw.Draw(sheet)
    font = _load_font("Manrope-Light.ttf", 28)
    for idx, thumb in enumerate(thumbs[:4]):
        x, y = positions[idx]
        sheet.paste(thumb, (x, y))
        draw.rectangle((x + 12, y + 12, x + 130, y + 54), fill=(0, 0, 0))
        draw.text((x + 22, y + 18), f"{timestamps[idx]:.1f}s", font=font, fill=(240, 238, 232))

    sheet.save(out, format="JPEG", quality=88, optimize=True)
    return out
