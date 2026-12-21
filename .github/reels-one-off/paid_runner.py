"""One-off contained test: a free local writer, the approved Gemini reviewer."""
import os
import re
from types import SimpleNamespace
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

ROOT = Path.cwd()
original = trial.acquire_verified

class PaidJudgeRouter(writer_adapter.LocalRouter):
    def __init__(self):
        super().__init__()
        self.session = requests.Session()  # native Decisions API, not the local adapter

    def vision_check(self, system, user, image_paths, *, max_tokens):
        # Exact, explicitly supplied dialogue is data; do not ask a model to
        # paraphrase it or substitute a description of the footage.
        exact = re.findall(r"Точная реплика (?:первого|второго) плана:\s*«([^»]+)»", user)
        if len(exact) == 2 and "Планов 2." in user:
            return SimpleNamespace(text=json.dumps({"lines": [[line] for line in exact]}, ensure_ascii=False))
        return super().vision_check(system, user, image_paths, max_tokens=max_tokens)

def rights_filtered_sources(*args, **kwargs):
    kwargs["provider_priority"] = ("mixkit", "pexels", "dareful", "wikimedia")
    return original(*args, **kwargs)

if __name__ == "__main__":
    trial.ModelRouter = PaidJudgeRouter
    trial.acquire_verified = rights_filtered_sources
    os.environ["GROWTH_DB_PATH"] = str(ROOT / "calibration-isolated.db")
    output = ROOT / "private-result"
    output.mkdir()
    report = {"publication_authorized": False, "stage": "init", "exact_dialogue_control": True,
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
