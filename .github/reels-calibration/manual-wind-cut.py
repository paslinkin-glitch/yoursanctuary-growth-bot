"""One diagnostic: real agent through source judge, with no render or delivery."""
import json
import os
import subprocess
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
import reels_private_trial as agent

class ReachedRenderBoundary(Exception):
    pass

def preserve_review_cut(clips, rows, seconds):
    if len(clips) != len(rows) or sum(int(row["frames"]) for row in rows) != round(seconds*30):
        raise RuntimeError("Missing locked shot evidence")
    dest = out / "review-cut.mp4"
    args = ["ffmpeg","-nostdin","-v","error","-y","-filter_complex_threads","2"]
    filters = []
    for i,(clip,row) in enumerate(zip(clips,rows)):
        frames = int(row["frames"])
        args.extend(["-ss",str(row["start"]),"-t",str(frames/30),"-threads","2","-i",str(clip)])
        filters.append(f"[{i}:v]fps=30,scale=720:1280:force_original_aspect_ratio=increase:"
                       f"force_divisible_by=2,crop=720:1280,setsar=1,format=yuv420p,"
                       f"tpad=stop_mode=clone:stop_duration=0.12,trim=end_frame={frames},"
                       f"setpts=PTS-STARTPTS[v{i}]")
    filters.append("".join(f"[v{i}]" for i in range(len(rows))) + f"concat=n={len(rows)}:v=1:a=0[out]")
    subprocess.run(args+["-filter_complex",";".join(filters),"-map","[out]","-an","-c:v","libx264",
                         "-preset","veryfast","-crf","21","-threads","3","-movflags","+faststart",
                         str(dest)],check=True,timeout=120)
    probe = json.loads(subprocess.check_output(
        ["ffprobe","-v","error","-show_entries","stream=nb_frames,width,height,codec_type:format=duration",
         "-of","json",str(dest)],timeout=20))
    streams=probe["streams"]
    if (len(streams)!=1 or streams[0]["codec_type"]!="video"
            or int(streams[0]["nb_frames"])!=round(seconds*30)):
        raise RuntimeError("Review output has different timing or media streams")
    subprocess.run(["ffmpeg","-nostdin","-v","error","-i",str(dest),"-f","null","-"],check=True,timeout=35)
    report["cut"] = dict(sha256=hashlib.sha256(dest.read_bytes()).hexdigest(), seconds=seconds,
                         windows=[dict(start=row["start"],frames=row["frames"]) for row in rows],
                         has_audio=False, has_titles=False, grade_applied=False)

def no_render(clips,*_a,**kw):
    if report.get("review") is not None:
        preserve_review_cut(clips,kw["locked_timeline"],kw["total_seconds"])
    raise ReachedRenderBoundary

actual_review = agent._review_cut
actual_search = agent.acquire_verified
report = dict(publication_authorized=False, final_render_attempted=False, stage="init",
              model_run=True, case="manual-calibration-wind-cut", observed_searches=[], source_judge_attempts=[])

def observe_search(*a, **kw):
    try:
        sources, searches = actual_search(*a, **kw)
    except agent.SourceExhausted as exc:
        report["observed_searches"].extend(exc.searches)
        raise
    report["observed_searches"].extend(searches)
    return sources, searches

captured = []

def observe_review(*a, **kw):
    cut = actual_review(*a, **kw)
    captured.append(cut)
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
with TemporaryDirectory() as d:
    try:
        agent.run(Path(d),out,report)
    except ReachedRenderBoundary:
        report["stage"] = "source_judge_cut_ready" if report.get("cut") else "source_judge_unavailable"
    except Exception as exc:
        report["error_type"] = type(exc).__name__
        # A declined shot collection is eligible for private manual review, never for delivery as ready.
        if report.get("stage") == "judge" and report.get("review") and not report.get("cut"):
            picked=next((c for c in reversed(captured) if c.review == report["review"]),None)
            if picked is not None:
                try:
                    preserve_review_cut([c.local_path for c in picked.clips],picked.timeline,report["seconds"])
                    report["stage"] = "source_judge_rejected_cut_ready"
                except Exception as fault:
                    report["preview_error"] = type(fault).__name__
    finally:
        if not report.get("cut"):
            (out/"review-cut.mp4").unlink(missing_ok=True)
        (out/"report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2))
        print(f"calibration stage={report['stage']} search_requests={len(report.get('search', []))} "
              f"judge_attempts={len(report['source_judge_attempts'])} has_cut={bool(report.get('cut'))}",flush=True)
