"""One private qualification with real stock and real production renderer.

No Telegram, dispatch, database queue, persistent Git changes or publication.
The pause/branch gate is isolated to the test process only.
"""
import os, sys, tempfile, json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
import manual_media_preview as preview
from agent_runner import classify_prompt, InstantAgentRunner, REPORTS_DIR
from ai_client import ModelRouter
from stock_media import StockAggregator
from reel_edits import choose
from cloud_visual_qa import exact_hash

router=ModelRouter()
import atexit
atexit.register(lambda: print("Run estimate USD",router.tracker.summary()["estimated_openai_usd"],flush=True))
runner=SimpleNamespace(router=router,stock=StockAggregator(),
    d1=SimpleNamespace(pause_state=lambda:{"paused":0}))
prompt="Подготовь атмосферный рилс 8 секунд, 3 плана. Сюжет: утренний туман над озером. Естественное камерное видео, мягкая смена состояния. Без титров. Без публикации."
route=classify_prompt(prompt,router)
assert route["kind"]=="video"
card=choose(prompt,route,REPORTS_DIR)
route["_card"]=card
route["template_id"]=card["id"]
from astra_reels import search_terms
route["stock_queries"]=search_terms(router,prompt,route)
print("Stock queries",route["stock_queries"],flush=True)
caption,text_qa=InstantAgentRunner.prepare_caption(runner,prompt,route)
print("Creative concept and text gate passed",flush=True)
env=preview.env
original_acquire=preview.acquire_verified
def observed_acquire(*args,**kwargs):
    try:
        result=original_acquire(*args,**kwargs)
    except preview.SourceExhausted as error:
        print("Stock shortlist",[(c.page_url,c.title) for c in error.candidates],flush=True)
        raise
    print("Stock shortlist",[(c.page_url,c.title) for c in result[0]],flush=True)
    return result
preview.acquire_verified=observed_acquire
with tempfile.TemporaryDirectory() as tmp:
    # No commit or delivery. All writes are confined to the disposable Actions checkout.
    with patch.object(preview,"env",lambda name,*args: "main" if name=="GITHUB_REF_NAME" else env(name,*args)),patch.object(preview,"git_run",return_value="qualification-no-commit"):
        path,meta,selected,logs,receipt_path,_,technical=preview.prepare_manual_preview(runner,9999999999999,"astra-qualification",prompt,route,caption,text_qa,Path(tmp))
        receipt=json.loads(receipt_path.read_text())
        assert receipt["artifact_sha256"]==exact_hash(path)
        assert not meta["selection"]["title"] and not meta["selection"]["subtitle"]
        assert receipt["technical_passed"] and receipt["visual_review"]=="astra_sampled_frames_passed"
        assert receipt["publication_authorized"] is False
        assert len(selected)==len({c.sha256 for c in selected})==3
        assert all(0<c.width<c.height and c.duration>=3 for c in selected)
        selected_sha={c.sha256 for c in selected}
        curation=receipt["curation"]
        assert curation["mode"]=="collection_curator" and curation["threshold"]==7
        assert 3 <= curation["candidate_count"] <= 15
        assert curation["anchor_sha256"] in selected_sha
        assert selected_sha <= {r["sha256"] for r in curation["individual"] if r["pass"] is True}
        comparisons={r["sha256"]:r for r in curation["comparisons"]}
        for sha in selected_sha-{curation["anchor_sha256"]}:
            r=comparisons[sha]
            assert r["pass"] is True and r["anchor_sha256"]==curation["anchor_sha256"]
            assert min(r[k] for k in ("score","temperature","brightness_contrast","saturation","style"))>=7
        assert meta["style_recipe"]["match_exposure"] is False
        assert meta["art_signals"]["measured"] and "light_jump" not in meta["art_signals"]["flags"]
        assert any(r["stage"]=="sources" and r["pass"] and r["sha256"]==[c.sha256 for c in selected] for r in receipt["astra_reviews"])
        print("Curated collection",curation["candidate_count"],"anchor",curation["anchor_sha256"],
              "selected comparisons",[(sha,comparisons[sha]["score"]) for sha in selected_sha-{curation["anchor_sha256"]}],
              "cut luma delta",meta["art_signals"]["max_cut_luma_delta"],flush=True)
        print("QUALIFIED",[(c.provider,c.width,c.height,c.duration) for c in selected],flush=True)
        print("Approved source pages",[c.page_url for c in selected],flush=True)
        print("Astra observations",[r["observation"] for r in receipt["astra_reviews"] if r["pass"]],flush=True)
        assert len(selected)==3 and all(c.origin_verified and c.license_url for c in selected)
        assert receipt["astra_reviews"][-1]["pass"]
        print("Real stock, Astra source review, FFmpeg, technical and final visual review OK",flush=True)
        print("Production usage USD",router.tracker.summary()["estimated_openai_usd"],flush=True)

