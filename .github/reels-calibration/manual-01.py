"""One diagnostic: real agent through source judge, with no render or delivery."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import reels_private_trial as agent

class ReachedRenderBoundary(Exception):
    pass

def no_render(*_a, **_kw):
    raise ReachedRenderBoundary

actual_review = agent._review_cut
actual_search = agent.acquire_verified
report = dict(publication_authorized=False, render_attempted=False, stage="init",
              model_run=True, case="manual-calibration-01", observed_searches=[], source_judge_attempts=[])

def observe_search(*a, **kw):
    try:
        sources, searches = actual_search(*a, **kw)
    except agent.SourceExhausted as exc:
        report["observed_searches"].extend(exc.searches)
        raise
    report["observed_searches"].extend(searches)
    return sources, searches

def observe_review(*a, **kw):
    cut = actual_review(*a, **kw)
    report["source_judge_attempts"].append({
        "shots": [dict(role=s["role"],cue=s["cue"],query=s["query"]) for s in a[2]],
        "sources": [dict(url=c.page_url,author=c.author,license=c.license_url,
                         sha256=c.sha256,title=c.title,role=c.scene_role) for c in cut.clips],
        "review": cut.review})
    return cut

agent.acquire_verified = observe_search
agent._review_cut = observe_review
agent.build_video_reel = no_render
os.environ["GROWTH_DB_PATH"] = str(Path.cwd()/"calibration-only.db")
out = Path("private-calibration-result")
out.mkdir()
try:
    with TemporaryDirectory() as d:
        agent.run(Path(d),out,report)
except ReachedRenderBoundary:
    report["stage"] = "source_judge_finished_no_render"
except Exception as exc:
    report["error_type"] = type(exc).__name__
finally:
    (out/"report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2))
    print(f"calibration stage={report['stage']} search_requests={len(report.get('search', []))} "
          f"judge_attempts={len(report['source_judge_attempts'])} render_started=false",flush=True)
assert not list(out.glob("*.mp4"))
