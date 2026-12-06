"""Private test delivery; not an approval for public posting."""
import os, subprocess
from pathlib import Path
from quality_gate_v2 import technical_check
from telegram_client import TelegramAPI

root = Path("production-media")
video, = root.glob("*/*/*-video.mp4")
copy = video.with_name("2026-12-06-copy.txt").read_text(encoding="utf-8")
report = technical_check(None, str(video), copy)
assert report["ok"]
assert report["hashes"]["video"] == "e36465bbd2d0001855797d8b6888ad45bb326ddee86b6112003e5c00ff17368c"
assert report["hashes"]["copy"] == "f345113da98481136dfa8a845c27e56fbd163a64b930f3ec5710afe3c761d9d9"
tg = TelegramAPI(os.environ["TG_BOT_TOKEN"], "@yoursanctuary_ru", os.environ["TG_ADMIN_CHAT_ID"])
admin = str(tg.admin_chat_id)
assert admin.isdecimal() and tg.get_chat(admin).get("type") == "private"
guard = Path("director-state/2026-12-06-motion-preview.txt")
if guard.exists():
    raise SystemExit("Already attempted; no duplicate delivery")
def record(value):
    guard.write_text(value + "\n")
    for cmd in (["git","add",str(guard)], ["git","commit","-m","Record private motion preview state"], ["git","push","origin","HEAD:ys/growth-media-v2"]):
        subprocess.run(cmd,check=True)
record("sending")
result = tg.send_media_to(admin, str(video), "Тест · Город за окном · 06.12.2026")
assert result.get("message_id")
record("video_message_id=" + str(result["message_id"]))
result = tg.send_message(admin, copy)
assert result.get("message_id")
record("delivered; text_message_id=" + str(result["message_id"]))
print("PRIVATE_DELIVERY_OK")
