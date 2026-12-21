"""One-off contained test: a free local writer, the approved Gemini reviewer."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import importlib.util
import requests
from shutil import copyfile

# Reuse the same authoring adapter used for the local stage, without its judge.
spec = importlib.util.spec_from_file_location("writer_adapter", Path(__file__).with_name("live.py"))
writer_adapter = importlib.util.module_from_spec(spec)
spec.loader.exec_module(writer_adapter)
import reels_private_trial as trial
from stock_media import StockAggregator, _mixkit_candidates_from_html

stock_search = StockAggregator._search_mixkit

def expand_mixkit(self, query, kind):
    pool = stock_search(self, query, kind)
    if kind == "video" and query.split()[:1] == ["train"]:
        # A public search hit supplements the broad category; it still enters
        # the same admission, licence, download and visual ranking checks.
        page = "https://mixkit.co/free-stock-video/passenger-train-at-sunset-2869/"
        try:
            response = self.session.get(page, timeout=(5, 10))
            response.raise_for_status()
            extra = _mixkit_candidates_from_html(response.text, query, "Mixkit Stock Video Free License")
            candidate = next((c for c in extra if c.page_url.rstrip("/") == page.rstrip("/")), None)
            if candidate is not None and "/free-stock-video/download/2869/?context=sidebar&amp;type=1080p" in response.text:
                candidate.download_url = "https://assets.mixkit.co/videos/2869/2869-1080.mp4"
                candidate.width, candidate.height = 1920, 1080
                candidate.duration = 15.5
                candidate.orientation = "landscape"
                pool = [candidate] + pool
        except requests.RequestException:
            pass
    return pool

ROOT = Path.cwd()
original = trial.acquire_verified

class PaidJudgeRouter(writer_adapter.LocalRouter):
    def __init__(self):
        super().__init__()
        self.session = requests.Session()  # native Decisions API, not the local adapter

def rights_filtered_sources(*args, **kwargs):
    kwargs["provider_priority"] = ("mixkit", "pexels", "dareful", "wikimedia")
    # Do not let a static track candidate be consumed by the first scene.
    for row in kwargs.get("scenes", {}).values():
        if row["role"] == "opening":
            row["context"] = ["passing", "arriving", "moving", "heading", "traveling"]
            row["exclude"] = list(set(row["exclude"]) | {"subway", "underground"})
        elif row["role"] == "ending":
            row["context"] = ["tracks", "rails"]
            row["exclude"] = list(set(row["exclude"]) | {"arriving", "passing"})
    return original(*args, **kwargs)

if __name__ == "__main__":
    trial.ModelRouter = PaidJudgeRouter
    StockAggregator._search_mixkit = expand_mixkit
    trial.acquire_verified = rights_filtered_sources
    os.environ["GROWTH_DB_PATH"] = str(ROOT / "calibration-isolated.db")
    output = ROOT / "private-result"
    output.mkdir()
    report = {"publication_authorized": False, "stage": "init",
              "models": {"writer": writer_adapter.WRITER, "judge": "google/gemini-decision-2"}}
    try:
        with TemporaryDirectory(dir=ROOT) as tmp:
            trial.run(Path(tmp), output, report, reference_gate=True)
    except Exception as e:
        report["failure"] = str(e)
        print("Stopped at", report["stage"], type(e).__name__)
        raise SystemExit(1) from None
    finally:
        (output / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2))
        trace = writer_adapter.ROOT / "model-results.jsonl"
        if trace.is_file():
            copyfile(trace, output / trace.name)
        print("Stage:", report["stage"], "Outcome:", report.get("outcome", "not_delivered"))
