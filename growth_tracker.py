"""Partner pipeline. Records actual, explicitly supplied outcomes, never estimates conversions."""
import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from collections import Counter

STATE=Path("state/channel-scout.json")
STAGES=("selected","contacted","replied","agreed","published","declined")

def summarize(state):
    partners=state.get("partners",{})
    counts=Counter(p.get("status","previously_selected") for p in partners.values())
    measured=[p["joins"] for p in partners.values() if type(p.get("joins")) is int]
    return {"tracked":len(partners),"statuses":dict(counts),"attributed_joins":sum(measured) if measured else None,"measured_partners":len(measured)}

def report(state):
    s=summarize(state)
    counts=s["statuses"]
    return ("Growth Tracker\n"
            f"В базе: {s['tracked']} · новые: {counts.get('selected',0)} · "
            f"контакт: {counts.get('contacted',0)} · ответ: {counts.get('replied',0)} · "
            f"согласовано: {counts.get('agreed',0)} · размещено: {counts.get('published',0)} · "
            f"отказ: {counts.get('declined',0)}.\n"
            + (f"Подписки по подтверждённым источникам: {s['attributed_joins']} (партнёров с данными: {s['measured_partners']})."
               if s["attributed_joins"] is not None else "Данные о привлечённых подписчиках ещё не получены."))

def update(state, handle, status, placement=None, joins=None):
    partner=state["partners"][handle.lower().lstrip("@")]
    if status not in STAGES:raise ValueError("Unknown status")
    if placement and not placement.startswith("https://t.me/"):raise ValueError("Telegram placement URL required")
    if joins is not None and (joins<0 or status!="published"):raise ValueError("Verified nonnegative joins for published placement required")
    partner["status"]=status
    partner["updated_at"]=datetime.now(timezone.utc).isoformat()
    if status=="contacted":partner["contacted"]=partner["updated_at"]
    if placement:partner["placement"]=placement
    if joins is not None:partner["joins"]=joins
    return state

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--handle")
    parser.add_argument("--status",choices=STAGES)
    parser.add_argument("--placement")
    parser.add_argument("--joins",type=int)
    a=parser.parse_args()
    state=json.loads(STATE.read_text())
    if a.handle and a.status:
        update(state,a.handle,a.status,a.placement,a.joins)
        STATE.write_text(json.dumps(state,ensure_ascii=False,indent=2))
    print(report(state))
if __name__=="__main__":main()
