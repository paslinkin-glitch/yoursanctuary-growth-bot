"""Storyboard-first private review. One optional Cloudflare vision request; no video rendering."""
from pathlib import Path
import base64
import io
import json
import os
import requests
from PIL import Image, ImageDraw, ImageFont, ImageOps
from config import env, cloudflare_credentials
from video_story import download_scene, run
from telegram_client import TelegramAPI

OUT = Path("state/storyboard")
BASE = "https://s3.twcstorage.ru/digital-sanctuary/mp4-1080-new/"
MODEL = "@cf/google/gemma-4-26b-a4b-it"
FONT = Path("assets/fonts/CormorantGaramond-Regular.ttf")
SANS = Path("assets/fonts/Manrope-Light.ttf")
# One visual motif: the forest, not unrelated stock landscapes.
BEATS = [
    (0, "sc-05", 0.5, "", "01 / ENTER", "Slow reveal"),
    (2, "sc-05", 2.5, "Между", "02 / TYPE", "Mask reveals the title"),
    (5, "sc-10", 1.5, "деревьями", "03 / MATCH", "Match vertical trunks"),
    (8, "sc-10", 4.5, "", "04 / HOLD", "Hold the image"),
    (9.8, "sc-10", 6.2, "", "05 / END", "Quiet brand reveal"),
]

def font(path,size):
    return ImageFont.truetype(str(path),size)

def board():
    OUT.mkdir(parents=True,exist_ok=True)
    for clip in sorted({b[1] for b in BEATS}):
        download_scene(BASE+clip+".mp4",OUT/(clip+".mp4"))
    canvas=Image.new("RGB",(1500,710),(22,25,23))
    d=ImageDraw.Draw(canvas)
    d.text((42,24),"YOURSANCTUARY   /   MOTION STUDY 01",font=font(SANS,25),fill=(222,220,208))
    d.text((42,62),"Между деревьями — раскадровка 10 секунд",font=font(FONT,35),fill=(222,220,208))
    for i,(t,clip,seek,word,heading,note) in enumerate(BEATS):
        src=OUT/(clip+".mp4")
        frame=OUT/f"frame-{i}.jpg"
        run(["ffmpeg","-hide_banner","-nostdin","-y","-loglevel","error","-ss",str(seek),"-i",str(src),"-frames:v","1","-vf","scale=540:960",str(frame)],60)
        with Image.open(frame) as im:
            shot=ImageOps.fit(im.convert("RGB"),(270,480),Image.Resampling.LANCZOS)
        p=ImageDraw.Draw(shot)
        if word:
            # Large editorial text, not a tiny caption. Placement is deliberately
            # provisional and must be reviewed on the actual shot.
            f=font(FONT,57 if i==1 else 47)
            p.text((18,336),word,font=f,fill=(227,221,209),stroke_width=0)
        if i==4:
            from brand_overlay import load_approved_logo
            logo,_=load_approved_logo()
            logo.thumbnail((28,28),Image.Resampling.LANCZOS)
            shot.paste(logo,(18,396),logo)
            p=ImageDraw.Draw(shot)
            p.text((54,399),"YOURSANCTUARY",font=font(SANS,16),fill=(227,221,209))
        x=42+i*286
        canvas.paste(shot,(x,122))
        d.text((x,614),f"{t:04.1f}s  /  {clip}",font=font(SANS,16),fill=(222,220,208))
        d.text((x,642),heading,font=font(SANS,17),fill=(222,220,208))
        d.text((x,669),note,font=font(SANS,15),fill=(165,171,159))
    path=OUT/"storyboard.jpg"
    canvas.save(path,quality=94,subsampling=0)
    return path

def vision(path, calibration=False):
    # Explicitly one bounded request; do not upgrade plans or retry on failure.
    creds=cloudflare_credentials()
    if not creds:
        return {"status":"skipped","reason":"Cloudflare credentials unavailable"}
    if env("YS_WORKERS_FREE_CONFIRMED")!="true":
        return {"status":"skipped","reason":"Workers Free plan not independently confirmed"}
    account,token=creds
    with Image.open(path) as im:
        image=im.copy()
        image.thumbnail((1200,720))
        buf=io.BytesIO()
        image.save(buf,format="JPEG",quality=85)
    uri="data:image/jpeg;base64,"+base64.b64encode(buf.getvalue()).decode("ascii")
    prompt=("Ты арт-директор. Оцени приложенную раскадровку, опираясь только на видимые кадры. "
            "Сравни цвет, свет, фактуру и композицию соседних сцен. Оцени читаемость титров и логотипа. "
            "Укажи конкретные несоответствия и максимум три исправления. "
            "Не утверждай, что видел движение или слышал музыку. Не одобряй публикацию. Ответ по-русски, до 550 символов.")
    if calibration:
        prompt=("Ты арт-директор кинематографического motion-дизайна YOURSANCTUARY. "
                "На листе восемь реальных кадров с ID. Выбери максимум два визуально совместимых "
                "кадра по сезону, свету, палитре, масштабу и направлению композиции. "
                "Если нет сильной пары, выбери один. Не подбирай по названию. "
                "Предложи одну выразительную дизайнерскую идею на 10 секунд: "
                "композиция, форма маски, ритм, иерархия титров и конкретные таймкоды. "
                "Не утверждай, что видел движение или слышал музыку. Не утверждай новый референс. "
                "Ответ по-русски до 650 символов, сначала ID и причина выбора.")
    try:
        r=requests.post(f"https://api.cloudflare.com/client/v4/accounts/{account}/ai/v1/chat/completions",
                        headers={"Authorization":"Bearer "+token},json={
                            "model":MODEL,"max_completion_tokens":1200,"temperature":0.2,
                            "chat_template_kwargs":{"enable_thinking":False},
                            "messages":[{"role":"user","content":[{"type":"text","text":prompt},{"type":"image_url","image_url":{"url":uri}}]}]},
                        timeout=(10,60))
        if r.status_code!=200:
            return {"status":"unavailable","http_status":r.status_code}
        choice=r.json()["choices"][0]
        result=choice["message"].get("content")
        print("VISION_FINISH",choice.get("finish_reason","unknown"),flush=True)
        if not isinstance(result,str) or not result.strip():
            return {"status":"unavailable","reason":"empty response"}
        return {"status":"ok","model":MODEL,"review":result[:700]}
    except Exception as exc:
        return {"status":"unavailable","reason":type(exc).__name__}

def calibration_board():
    """Actual candidate frames for art direction BEFORE selecting the edit."""
    OUT.mkdir(parents=True,exist_ok=True)
    ids=["sc-02","sc-05","sc-06","sc-08","sc-09","sc-10","sc-16","sc-21"]
    sheet=Image.new("RGB",(1200,840),(22,25,23))
    for i,clip in enumerate(ids):
        src=OUT/(clip+".mp4")
        download_scene(BASE+clip+".mp4",src)
        frame=OUT/(clip+".jpg")
        run(["ffmpeg","-hide_banner","-nostdin","-y","-loglevel","error","-ss","3","-i",str(src),"-frames:v","1","-vf","scale=270:480",str(frame)],60)
        with Image.open(frame) as im:
            shot=ImageOps.fit(im.convert("RGB"),(216,384),Image.Resampling.LANCZOS)
        x=42+(i%4)*290
        y=8+(i//4)*420
        sheet.paste(shot,(x,y))
        ImageDraw.Draw(sheet).text((x,y+386),clip,font=font(SANS,22),fill=(222,220,208))
    path=OUT/"candidates.jpg"
    sheet.save(path,quality=92)
    return path


def main():
    admin=env("TG_ADMIN_CHAT_ID")
    tg=TelegramAPI(env("TG_BOT_TOKEN"),"",admin)
    if not admin or tg.get_chat(admin).get("type")!="private":
        raise RuntimeError("Private administrator required")
    path=calibration_board()
    review=vision(path,calibration=True)
    (OUT/"review.json").write_text(json.dumps({"cloud_review":review,"approval":"pending","video_rendered":False},ensure_ascii=False,indent=2),encoding="utf-8")
    if review["status"]!="ok":
        print("AI_REVIEW_UNAVAILABLE",review.get("http_status",review.get("reason","unknown")),flush=True)
        raise RuntimeError("Cloud art-direction test did not return a valid response; no draft sent")
    caption="AI-арт-дирекция · тест выбора кадров\n\n"+review["review"][:700]+"\n\nНе ролик. Решение требует художественной проверки."
    result=tg.send_media_to(admin,str(path),caption=caption)
    if not result.get("message_id"):
        raise RuntimeError("Unconfirmed art-direction delivery")
    print("ART_DIRECTION_SENT",result["message_id"],"AI_REVIEW",review["status"],flush=True)


if __name__=="__main__":
    main()
