"""Final re-review only. No search, no writing model calls, no new creative edit."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import requests
from ai_client import TokenBudgetTracker
from media_pipeline import ReelSourceCache, file_sha256
from qa_gate import audit_video
from reel_direction import build_video_reel
from reel_reference_gate import review_export
from stock_media import download_stock_file
from licensed_media import HOSTS

ASSETS = (
    ("https://mixkit.co/free-stock-video/passenger-train-at-sunset-2869/",
     "https://assets.mixkit.co/videos/2869/2869-1080.mp4",
     "3246ad99ec996b756e8d817967920f5bf0362490b6195bf0b3c5b4af8a66e539"),
    ("https://mixkit.co/free-stock-video/sunset-over-train-tracks-1594/",
     "https://assets.mixkit.co/videos/1594/1594-1080.mp4",
     "86dd962982f298f0d5138b8f3c8a71ec6583d45bdd01fefe92e80defb51ed70c"),
)
BRIEF = ("Рилс 11 секунд, 2 плана: движущийся поезд, затем рельсы. Без узнаваемых лиц, "
         "звука и логотипа. Маленькая история об опоздании, которое даёт повод задержаться "
         "с близким человеком. Короткий разговорный диалог, не пересказ кадра.")
LINES = json.loads(Path(__file__).with_name("train-dialogue.json").read_text(encoding="utf-8"))
TIMELINE = [{"start": 1.487, "frames": 165}, {"start": 3.145, "frames": 165}]


def execute(root, out, report):
    router = SimpleNamespace(
        tracker=TokenBudgetTracker(), session=requests.Session(),
        vision_check=lambda *_a, **_k: SimpleNamespace(text=json.dumps({"lines": LINES}, ensure_ascii=False)),
    )
    report["stage"] = "pinned_sources"
    clips = []
    for index, (_, url, digest) in enumerate(ASSETS):
        local, sha, _ = download_stock_file(url, "video", root, f"ref-{index}", session=router.session,
                                            allowed_hosts=HOSTS["mixkit"])
        if sha != digest:
            raise RuntimeError("Cannot prove that the locked footage is unchanged")
        clips.append(local)
    report["stage"] = "typography"
    path = root / "candidate.mp4"
    edit = root / "edit"
    meta = build_video_reel(clips, path, edit, router=router, prompt=BRIEF, report=report, total_seconds=11,
                            locked_timeline=TIMELINE, source_cache=ReelSourceCache(),
                            title="", subtitle="", brand_line="")
    report["stage"] = "technical"
    qa = audit_video(path, BRIEF, "", None, workdir=edit)
    if not qa.passed or qa.artifact_sha256 != file_sha256(path) or meta["continuity"]["black_intervals"]:
        raise RuntimeError("Technical review failed")
    report["stage"] = "reference_review"
    verdict = review_export(path, root / "proof", router, BRIEF)
    report["reference_review"] = verdict
    if verdict.get("criteria", {}).get("brief") == "mismatch":
        raise RuntimeError("Export brief mismatch")
    final = verdict["status"] == "match" and verdict["sha256"] == qa.artifact_sha256 and not report.get("weak_layout")
    report.update(stage="complete", outcome="reference_match" if final else "draft",
                  artifact_sha256=qa.artifact_sha256, manual_fallback=not final)
    path.replace(out / ("reel.mp4" if final else "manual-review.mp4"))


if __name__ == "__main__":
    out = Path("private-result")
    out.mkdir()
    report = {"no_titles": False, "timeline": TIMELINE, "sources": [{"url": page, "sha256": sha}
              for page, _, sha in ASSETS], "stage": "init", "publication_authorized": False,
              "operation": "editorial_dialogue_repair_same_sources_and_timeline"}
    try:
        with TemporaryDirectory(dir=".") as tmp:
            execute(Path(tmp), out, report)
    except Exception as e:
        report["failure"] = str(e)
        print("Failed at",report["stage"],type(e).__name__)
        raise SystemExit(1) from None
    finally:
        (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2))
        print("Stage:", report["stage"], "Outcome:", report.get("outcome", "not_delivered"))
