import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock,patch
from types import SimpleNamespace
import reel_resume as rr
from cloud_visual_qa import review_temporal_packet,ReviewServiceUnavailable,VideoReviewRejected


def response(*ids,status="clear"):
    return {"frames":[{"frame":i,"status":status,"observation":"Виден край стола на фоне окна."} for i in ids]},{"reviewer_ref":"test"}


class Recovery(unittest.TestCase):
    def test_single_retry_and_backup(self):
        review=SimpleNamespace(request=Mock(side_effect=[response(1,2,4,5),response(1,status="unknown")]),
            fallback_frame=Mock(return_value=response(1)),temporal_journal={})
        images=list("abcde")
        result,proof=review_temporal_packet(review,"test",images,label="4")
        self.assertEqual(review.request.call_args.args[1],["c"])
        self.assertEqual(review.fallback_frame.call_args.args[1],["c"])
        self.assertEqual(len(proof["frame_proofs"]),5)
        self.assertEqual(result["inspected_frames"],5)
        self.assertEqual(review_temporal_packet(review,"test",images,label="4")[1]["packet_attempt"],0)
        self.assertEqual(review.request.call_count,2)

    def test_progress_survives_outage(self):
        r=SimpleNamespace(request=Mock(side_effect=[response(1,4),response(1),response(1,status="unknown")]),temporal_journal={})
        with self.assertRaises(ReviewServiceUnavailable):
            review_temporal_packet(r,"test",list("abcd"),label="4")
        r.request=Mock(return_value=response(1))
        self.assertTrue(review_temporal_packet(r,"test",list("abcd"),label="4")[0]["passed"])
        self.assertEqual(r.request.call_count,1)
        self.assertEqual(r.request.call_args.args[1],["c"])
        r.request=Mock(return_value=response(1,2,3,4))
        review_temporal_packet(r,"test",list("abzd"),label="4")
        self.assertEqual(r.request.call_args.args[1],list("abzd"))

    def test_defect_cannot_be_overruled(self):
        for answers in [[response(1,status="defect")],[response(1),response(1,status="defect")]]:
            review=SimpleNamespace(request=Mock(side_effect=answers),fallback_frame=Mock())
            with self.assertRaises(VideoReviewRejected):
                review_temporal_packet(review,"x",["a","b"],label="4")
            review.fallback_frame.assert_not_called()

    def test_backup_cannot_skip_or_reject_silently(self):
        for status,exc in [("unknown",ReviewServiceUnavailable),("defect",VideoReviewRejected)]:
            review=SimpleNamespace(request=Mock(side_effect=[response(2),response(1,status="unknown")]),
                fallback_frame=Mock(return_value=response(1,status=status)))
            with self.assertRaises(exc):
                review_temporal_packet(review,"x",["a","b"],label="4")

    def test_request_must_be_explicit(self):
        self.assertEqual(rr.requested("Продолжи проверку рилс №318525800"),318525800)
        for task in ["Сделай рилс","Статус 318525799","Продолжи проверку рилс №123456 и опубликуй"]:
            self.assertIsNone(rr.requested(task))

    def test_checkpoint_restore_and_tamper(self):
        with tempfile.TemporaryDirectory() as tmp,patch.dict(os.environ,GITHUB_RUN_ID="900",YS_PRIVATE_REVIEW="1"):
            root=Path(tmp)
            path=root/"fixture";path.write_bytes(b"not media")
            with patch.object(rr,"ROOT",root/"store"),patch.object(rr,"REPORTS",root/"reports"):
                reviewer=SimpleNamespace()
                rr.begin(123456,path,reviewer,{"caption":"fixture","route":{"kind":"video"}})
                reviewer.temporal_journal["proof"]={"verified":True}
                reviewer.save_progress()
                def download(cmd,**kwargs):shutil.copytree(rr.ROOT,cmd[-1],dirs_exist_ok=True)
                with patch.object(rr.subprocess,"run",side_effect=download):
                    state=rr.restore(123456,123457,root/"dest",None)
                    self.assertEqual(state["journal"],reviewer.temporal_journal)
                    with self.assertRaises(RuntimeError):rr.restore(123456,123456,root/"dest",None)
                    with patch.object(rr,"policy",return_value=["changed"]):
                        with self.assertRaises(RuntimeError):rr.restore(123456,123457,root/"dest",None)
                    with patch.object(rr.time,"time",return_value=state["created"]+3*86400):
                        with self.assertRaises(RuntimeError):rr.restore(123456,123457,root/"dest",None)
                    (rr.ROOT/"123456"/"review.mp4").write_bytes(b"changed")
                    with self.assertRaises(RuntimeError):rr.restore(123456,123457,root/"dest",None)
                    (rr.ROOT/"123456"/"checkpoint.json").write_bytes(b"{}")
                    with self.assertRaises(RuntimeError):rr.restore(123456,123457,root/"dest",None)

    def test_resume_exact_cut_through_both_gates_without_search_or_render(self):
        from test_media_production import MockReviewer,OBS,plan_art,PLAN_HASH
        import media_production as mp
        from media_pipeline import build_video_reel
        from stock_media import StockCandidate
        from cloud_visual_qa import exact_hash
        import subprocess
        with tempfile.TemporaryDirectory() as tmp,patch.dict(os.environ,GITHUB_ACTIONS="true",GITHUB_REF_NAME="main"):
            work=Path(tmp)
            paths=[];items=[];by={}
            for i,color in enumerate(("green","blue")):
                path=work/f"source{i}.mp4"
                subprocess.run(["ffmpeg","-v","error","-f","lavfi","-i",f"color=c={color}:s=270x480:r=30:d=5","-an",str(path)],check=True)
                paths.append(path)
                c=StockCandidate("pexels","video","fixture",f"https://www.pexels.com/video/fixture-{i}/",
                    f"https://videos.pexels.com/video{i}","Pexels License","TEST",sha256=exact_hash(path),
                    license_url="https://www.pexels.com/license/",origin_verified=True)
                items.append(vars(c))
                by[str(i)]={"observation":OBS,"source_sha256":c.sha256,"roles":["hook" if not i else "resolution"]}
            video=work/"test.mp4"
            meta=build_video_reel(paths,video,work/"edit",total_seconds=8,brand_line="")
            resume=dict(prompt="Рилс 8 секунд без текста.",caption="A technical fixture.",catalog=exact_hash(mp.CAT),
                uid=100001,restored=str(video),sha=exact_hash(video),meta=meta,candidates=items,by=by,
                pre={k:OBS for k in ("concept","brand_connection","feasible_plan","catalog_comparison")},
                selected=[0,1],pre_ref={"reviewer_ref":"fixture"},usable=[0,1],attempts=1,rounds=1,journal={})
            resume["pre"]["plan_art_review"]=plan_art()
            resume["pre"]["plan_preview"]={"storyboard_sha256":"d"*64,"title_sha256":None,"plan_sha256":PLAN_HASH}
            def download(url,*args,**kw):
                path=paths[int(url[-1])]
                return path,exact_hash(path),path.stat().st_size
            runner=Mock()
            runner.d1.pause_state.return_value={"paused":0};runner.started_at_ms=rr.time.time()*1000
            with patch.object(rr,"download_stock_file",side_effect=download),patch.object(mp,"CloudVisualReviewer",return_value=MockReviewer()),patch("reel_frame_recovery.ReelReviewer",return_value=MockReviewer()),patch.object(mp,"acquire_verified",side_effect=AssertionError("search")),patch.object(mp,"build_video_reel",side_effect=AssertionError("render")):
                res=mp.prepare_media(runner,100002,"resume-test",resume["prompt"],dict(kind="video",concept=OBS,brand_connection=OBS,visual_title="Тихое утро"),
                    resume["caption"],SimpleNamespace(checks={"ai_qa":{"model":"mock","score":9}}),work,
                    validate_only=True,resume=resume)
                self.assertEqual(res["review"]["reviewed_sha256"],resume["sha"])
                self.assertEqual(res["report"]["production_stages"]["recovery"][0]["from"],100001)
