"""Isolated qualification: no Telegram, publication, repository mutation or queue."""
import os, sys, tempfile, subprocess
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from ai_client import ModelRouter, TokenBudgetExceeded
from astra_reels import sources, final
from media_pipeline import build_video_reel, probe_video
from types import SimpleNamespace
from cloud_visual_qa import exact_hash

router=ModelRouter()
assert router.resolve_route("route")[:2]==("openai","gpt-4.1-mini")
assert router.resolve_route("qa_text")[:2]==("openai","gpt-4.1-mini")
assert router.resolve_route("complex")[:2]==("openai","gpt-6.3-astra")
assert router.resolve_route("qa_vision")[:2]==("openai","gpt-6.3-astra")
print("Hybrid routing OK",flush=True)
assert router.complete("route","JSON only","Return {\"ok\":true}",max_tokens=40,response_json=True).usage.model=="gpt-4.1-mini"
assert router.complete("complex","JSON only","Return {\"ok\":true}",max_tokens=512,response_json=True).usage.model=="gpt-6.3-astra"
with tempfile.TemporaryDirectory() as tmp:
    work=Path(tmp)
    clips=[]
    candidates=[]
    for i,c in enumerate(("0x405060","0x706050")):
        path=work/f"clip{i}.mp4"
        subprocess.run(["ffmpeg","-v","error","-y","-f","lavfi","-i",f"color=c={c}:s=270x480:r=30:d=6","-an","-c:v","libx264",str(path)],check=True)
        sha=exact_hash(path)
        for j,t in ((1,.5),(3,4.5)):
            subprocess.run(["ffmpeg","-v","error","-y","-ss",str(t),"-i",str(path),"-frames:v","1",str(work/f"source-{sha[:10]}-{j}.jpg")],check=True)
        candidates.append(SimpleNamespace(sha256=sha))
        clips.append(path)
    brief="ТЕСТ: два однотонных технических клипа. Оцени фактическое содержание, это не рекламный материал."
    verdict=sources(router,candidates,work,brief,{"id":"test"})
    assert verdict["model"]=="gpt-6.3-astra"
    print("Source visual transport OK; verdict:",verdict["pass"],flush=True)
    path=work/"out.mp4"
    meta=build_video_reel(clips,path,work/"edit",title="Тишина",subtitle="",brand_line="",total_seconds=8,title_profile="literary",color_look="original",text_position=62,text_ink="light")
    info=probe_video(path)
    assert (info["width"],info["height"],info["codec"])==(1080,1920,"h264")
    assert abs(info["duration"]-8)<=.25
    print("Real FFmpeg render OK",flush=True)
    result=final(router,path,work,brief,meta)
    assert result["model"]=="gpt-6.3-astra"
    print("Export visual transport OK; verdict:",result["pass"],flush=True)
    print("Usage",router.tracker.summary()["estimated_openai_usd"],"reserved",router.tracker.summary()["reserved_usd"],flush=True)
router.tracker.reserved_usd=.60
try:
    router.complete("route","JSON only","test",max_tokens=24,response_json=True)
except TokenBudgetExceeded:
    print("Budget gate OK",flush=True)
else:
    raise AssertionError("Budget gate did not stop")
