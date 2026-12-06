"""Import explicitly founder-requested director briefs; no generation side effects."""
import json
from pathlib import Path
from datetime import date

def import_brief(queue, path):
    brief = json.loads(Path(path).read_text(encoding="utf-8"))
    if brief.get("trigger") != "founder_manual":
        raise ValueError("Manual founder request required")
    date.fromisoformat(brief["date"])
    fmt = brief.get("format")
    expected = {"photo": "chatgpt_image", "video": "runninghub"}
    if fmt not in expected or brief.get("generator") != expected[fmt]:
        raise ValueError("Incorrect generator routing")
    return queue.enqueue(brief)
