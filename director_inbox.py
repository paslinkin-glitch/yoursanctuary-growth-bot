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
    if fmt == "video":
        if brief.get("video_size", [1080, 1920]) != [1080, 1920]:
            raise ValueError("Only Full HD vertical video permitted")
        if brief.get("duration_seconds", 13) != 13 or brief.get("fps", 30) != 30:
            raise ValueError("Invalid video delivery specification")
        brief.update(video_size=[1080, 1920], duration_seconds=13, fps=30)
    return queue.enqueue(brief)


def scan_inbox(queue, root):
    """Scan a locally synchronized checkout; malformed briefs do not block others."""
    results = []
    for path in sorted(Path(root).glob("*/*.json")):
        try:
            results.append({"path": str(path), "job_id": import_brief(queue, path)})
        except (ValueError, KeyError, TypeError, OSError) as exc:
            results.append({"path": str(path), "error": type(exc).__name__})
    return results
