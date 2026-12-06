"""Private preview only; no public publication."""
import json
import hashlib
from contextlib import closing
from quality_gate_v2 import digest

def deliver_preview(queue, telegram, job_id):
    admin = str(telegram.admin_chat_id).strip()
    if not admin.isdecimal() or admin == str(telegram.channel_id).strip():
        raise ValueError("Private founder chat required")
    with closing(queue.connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT photo,video,copy,quality_report FROM production_jobs WHERE id=? AND status='founder_pending'", (job_id,)).fetchone()
        if row is None:
            raise ValueError("Job not ready for preview")
        photo, video, copy, report = row
        hashes = {**{k:digest(v) for k,v in (("photo",photo),("video",video)) if v}, "copy":hashlib.sha256(copy.encode()).hexdigest()}
        if hashes != json.loads(report)["technical"]["hashes"]:
            raise ValueError("Media changed after review")
        if len(copy) > 3800:
            raise ValueError("Preview copy too long")
        db.execute("UPDATE production_jobs SET status='preview_sending' WHERE id=?", (job_id,))
    try:
        if photo:
            telegram.send_media_to(admin, photo, "Фото · " + job_id[:12])
        if video:
            telegram.send_media_to(admin, video, "Видео · " + job_id[:12])
        telegram.send_message(admin, "На согласование · " + job_id[:12] + "\n\n" + copy)
    except Exception:
        with closing(queue.connect()) as db, db:
            db.execute("UPDATE production_jobs SET status='preview_uncertain' WHERE id=?", (job_id,))
        raise
    with closing(queue.connect()) as db, db:
        db.execute("UPDATE production_jobs SET status='preview_sent' WHERE id=?", (job_id,))

def weekly_report(posts, views, subscribers_delta, ready, healthy):
    def value(v):
        return "нет данных" if v is None else str(v)
    delta = "нет данных" if subscribers_delta is None else f"{subscribers_delta:+d}"
    status = "Бот работает штатно. 🟢" if healthy is True else "Состояние бота: требует проверки."
    return "\n".join(["YOURSANCTUARY · Итоги недели", "", "Публикаций: " + value(posts), "Просмотров: " + value(views), "Подписчики: " + delta, "Готовых материалов: " + value(ready), "", status])
