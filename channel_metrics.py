"""Actual Telegram member-count snapshots; no user profiling or public sends."""
import json
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
from config import env
from telegram_client import TelegramAPI

STATE=Path("state/channel-growth-metrics.json")
REPORT=Path("state/channel-growth-report.json")
TZ=ZoneInfo("Europe/Moscow")
ANCHOR=date(2026,12,3)

def summarize(snapshots):
    rows=sorted(snapshots.items())
    if not rows:return {}
    day,current=rows[-1]
    older=[(d,n) for d,n in rows if d<day]
    weekly=[(d,n) for d,n in older if date.fromisoformat(d)<=date.fromisoformat(day)-timedelta(days=7)]
    return {"date":day,"members":current,"baseline":rows[0][1],
            "total_net":current-rows[0][1],
            "previous_date":older[-1][0] if older else None,
            "previous_net":current-older[-1][1] if older else None,
            "weekly_date":weekly[-1][0] if weekly else None,
            "weekly_net":current-weekly[-1][1] if weekly else None}

def prepare():
    day=datetime.now(TZ).date()
    if day<ANCHOR or (day-ANCHOR).days%2:return
    state=json.loads(STATE.read_text()) if STATE.exists() else {"snapshots":{}}
    if day.isoformat() in state["snapshots"]:
        print("METRICS_ALREADY_CLAIMED");return
    admin,channel=env("TG_ADMIN_CHAT_ID"),env("TG_CHANNEL_ID")
    tg=TelegramAPI(env("TG_BOT_TOKEN"),channel,admin)
    if not admin or not channel or tg.get_chat(admin).get("type")!="private":
        raise RuntimeError("Private admin and configured channel required")
    if tg.get_chat(channel).get("type")!="channel":
        raise RuntimeError("Configured target is not a Telegram channel")
    count=tg.api_call("getChatMemberCount",{"chat_id":channel})
    if type(count) is not int or count<0:raise RuntimeError("Invalid member count")
    state["snapshots"][day.isoformat()]=count
    STATE.parent.mkdir(parents=True,exist_ok=True)
    STATE.write_text(json.dumps(state,ensure_ascii=False,indent=2))
    REPORT.write_text(json.dumps(summarize(state["snapshots"]),ensure_ascii=False,indent=2))
    print("METRICS_PREPARED",count)

def deliver():
    r=json.loads(REPORT.read_text())
    admin=env("TG_ADMIN_CHAT_ID")
    tg=TelegramAPI(env("TG_BOT_TOKEN"),"",admin)
    if not admin or tg.get_chat(admin).get("type")!="private":raise RuntimeError("Private admin required")
    lines=["GROWTH TRACKER · "+r["date"],f"Подписчики: {r['members']} / 100 (ориентир)"]
    if r["previous_net"] is None:lines.append("Зафиксирована исходная точка. Динамика появится после второго измерения.")
    else:
        lines.append(f"С {r['previous_date']}: {r['previous_net']:+d} (чистый прирост)")
        lines.append(f"С начала измерений: {r['total_net']:+d}")
    if r["weekly_date"]:lines.append(f"С {r['weekly_date']}: {r['weekly_net']:+d}")
    lines.append("Общий прирост не равен числу новых подписок. Источники пока не атрибутированы.")
    result=tg.send_message(admin,"\n".join(lines))
    if not result.get("message_id"):raise RuntimeError("Delivery unconfirmed")
    print("METRICS_SENT",result["message_id"])

if __name__=="__main__":
    import sys
    if sys.argv[-1]=="prepare":prepare()
    elif sys.argv[-1]=="deliver":deliver()
    elif sys.argv[-1]=="test":
        assert summarize({"2026-12-03":2})["previous_net"] is None
        assert summarize({"2026-12-03":2,"2026-12-05":5})["previous_net"]==3
        assert summarize({"2026-12-03":5,"2026-12-05":3})["previous_net"]==-2
        print("METRICS_TEST_OK")
    else:raise SystemExit("prepare/deliver/test")
