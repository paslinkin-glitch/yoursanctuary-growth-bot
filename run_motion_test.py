import os, time, subprocess
from pathlib import Path
from production_queue import ProductionQueue
from director_inbox import import_brief
from runninghub_worker import submit, collect
from telegram_client import TelegramAPI

q = ProductionQueue("production-test.db")
p = Path("director-inbox/2026-12-06/motion-test-01.json")
j = import_brief(q, p)
guard = Path("director-state/2026-12-06-motion-test-01.txt")
if guard.exists():
    raise SystemExit("Already attempted; no duplicate paid submission")
guard.parent.mkdir(exist_ok=True)
guard.write_text("submission_attempted\n")
def git(*args):
    subprocess.run(["git", *args], check=True)
git("add", str(guard))
git("commit", "-m", "Record motion test submission guard")
git("push", "origin", "HEAD:ys/growth-media-v2")
task, state = submit(q, j)
print("SUBMISSION", state, task, flush=True)
if state == "balance_blocked":
    tg = TelegramAPI(os.environ["TG_BOT_TOKEN"], os.environ.get("TG_CHANNEL_ID", "@yoursanctuary_ru"), os.environ["TG_ADMIN_CHAT_ID"])
    tg.send_message(tg.admin_chat_id, "RunningHub: баланс закончился. Генерация невозможна.")
    raise SystemExit(2)
if not task:
    raise SystemExit("Submission not confirmed")
guard.write_text("task_id=" + task + "\n")
git("add", str(guard))
git("commit", "-m", "Record RunningHub task ID")
git("push", "origin", "HEAD:ys/growth-media-v2")
for _ in range(90):
    state = collect(q, j, task, "production-media")
    print("COLLECT", state, flush=True)
    if state == "QUALITY_PENDING":
        break
    if state not in {"RUNNING", "QUEUED", "PENDING"}:
        raise SystemExit("Video not technically approved: " + state)
    time.sleep(20)
else:
    raise SystemExit("Polling timed out; task ID preserved")
