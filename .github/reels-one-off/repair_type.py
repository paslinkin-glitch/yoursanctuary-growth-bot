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
    ("https://mixkit.co/free-stock-video/a-red-sports-car-traveling-along-a-curvy-asphalt-road-52427/",
     "https://assets.mixkit.co/videos/52427/52427-1080.mp4",
     "ca6981c2dbc2dbfa26d7c5b3cf9ca0ab95bd506d78d3fca02d84449895c1bdb5"),
    ("https://mixkit.co/free-stock-video/turquoise-ocean-background-with-foaming-waves-2091/",
     "https://assets.mixkit.co/videos/2091/2091-1080.mp4",
     "35e4fdafec85ca5edb5b9805ab3d0675b7e9c2df64104ed23ec1bbc6defd0c25"),
)
BRIEF = ("Собрать рилс на 10 секунд, 2 плана. Сначала движение по дороге; затем морские волны. "
         "Без людей, звука и логотипа. Точная реплика первого плана: «Ты уже дома?» "
         "Точная реплика второго плана: «Да. У моря.» Смысл: морем заменяет привычное понимание дома.")
LINES = [["Ты уже дома?"], ["Да. У моря."]]
TIMELINE = [{"start": .342, "frames": 150}, {"start": 3.996, "frames": 150}]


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
    meta = build_video_reel(clips, path, edit, router=router, prompt=BRIEF, report=report, total_seconds=10,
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
              "operation": "typography_only_same_sources_and_timeline"}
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
