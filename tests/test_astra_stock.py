import json
import unittest
from unittest.mock import Mock
from astra_reels import search_terms, stock_round
from stock_media import StockAggregator, portrait_clip


class StockTests(unittest.TestCase):
    def setUp(self):
        self.session = Mock()
        self.response = self.session.get.return_value
        self.response.status_code = 200
        self.stock = StockAggregator(session=self.session, pexels_key="fixture")

    def test_rounds(self):
        router = Mock()
        exact = ["morning fog lake", "misty lake dawn", "fog lake reflection"]
        route = {"stock_queries": exact}
        prompt = "Утренний туман над озером"
        self.assertEqual(stock_round(router, prompt, route, 0, []), exact)
        router.complete.assert_not_called()
        router.complete.return_value.text = json.dumps(["misty lake", "foggy shore", "morning fog lake"])
        broad = stock_round(router, prompt, route, 1, exact)
        self.assertEqual(broad, ["misty lake", "foggy shore"])
        self.assertFalse(set(stock_round(router, prompt, route, 2, exact + broad)) & set(exact + broad))
        self.assertEqual(router.complete.call_count, 1)
        self.assertEqual(router.complete.call_args.args[0], "stock_tags")
        self.assertFalse(router.complete.call_args.kwargs["response_json"])

    def test_invalid_response(self):
        router = Mock()
        for data in ({"queries":[]}, ["lake"]*3, ["love","fog","water"], ["туман","fog","water"]):
            router.complete.return_value.text = json.dumps(data)
            with self.assertRaises(ValueError):
                search_terms(router, "test", {"stock_queries":[]})

    def test_pexels(self):
        self.response.json.return_value = {"videos":[
            {"duration":d,"video_files":[{"file_type":"video/mp4","link":"https://videos.pexels.com/test",
                                          "width":w,"height":h}]}
            for w,h,d in [(1080,1920,3),(1920,1080,5),(720,1280,2.99),(720,720,9)]]}
        self.assertEqual(len(self.stock._search_pexels("lake","video")), 1)
        self.assertEqual(self.session.get.call_args.kwargs["params"]["orientation"], "portrait")

    def test_coverr(self):
        hits = [dict(slug=str(i), maxWidth=w, maxHeight=h, duration=d, isAiGenerated=False,
                     urls={"mp4":"https://cdn.coverr.co/videos/test/1080p.mp4"})
                for i,(w,h,d) in enumerate([(720,1280,3),(1280,720,5),(720,1280,2)])]
        self.response.text = '<script id="ng-state">'+json.dumps(
            {"search_coverr_videos":{"hits":hits}})+'</script>'
        self.assertEqual(len(self.stock._search_coverr("fog","video")), 1)
        self.assertIn("orientation=vertical", self.session.get.call_args.args[0])

    def test_actual_file(self):
        self.assertTrue(portrait_clip(720,1280,3))
        for meta in [(720,720,4),(0,1080,4),(1280,720,8),(720,1280,2.99),(720,1280,float("nan"))]:
            self.assertFalse(portrait_clip(*meta))

    def test_rejected_first_batch_reaches_broader_search(self):
        import tempfile
        from pathlib import Path
        from types import SimpleNamespace
        from unittest.mock import patch
        import manual_media_preview as preview
        import astra_reels
        runner = Mock()
        runner.router.complete.return_value.text = '["misty lake","foggy shore","lake reflections"]'
        exact = ["morning lake mist","morning lake fog","dawn lake fog"]
        route = {"kind":"video","stock_queries":exact,"_card":{"id":"fixture"}}
        def clip(idx):
            return SimpleNamespace(sha256=str(idx),local_path=str(idx),page_url="p"+str(idx),
                download_url="d"+str(idx),license_url="license",origin_verified=True,
                author="author",ai_generated=False,width=720,height=1280,duration=5,
                title="misty lake",tags="fog")
        batches = [([clip(i) for i in range(4)],[]),([clip(4),clip(5)],[])]
        acquire = Mock(side_effect=batches)
        class ReachedSecondReview(Exception):
            pass
        reject = {"pass":False,"observation":"wrong scene"}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            catalog = root/"catalog.json"
            catalog.write_text('{"entries":[]}')
            with patch.multiple(preview, CAT=catalog,REPORTS=root,checkpoint=Mock(),run_cli=Mock(),
                    text_gate_passed=lambda qa: True,exact_hash=str,source_view=Mock(),
                    env={"GITHUB_ACTIONS":"true","GITHUB_REF_NAME":"main","YS_ASTRA_REELS":"1"}.get,
                    resolve_video_typography=lambda *args: ("","",{"required":False}),
                    acquire_verified=acquire), patch.object(astra_reels,"sources",
                    side_effect=[reject,reject,ReachedSecondReview]) as reviews:
                with self.assertRaises(ReachedSecondReview):
                    preview.prepare_manual_preview(runner,0,"fixture","3 плана, 8 секунд",route,"",None,root)
                self.assertEqual(acquire.call_args_list[0].args[1],exact)
                self.assertEqual(acquire.call_args_list[1].args[1],["misty lake","foggy shore","lake reflections"])
                self.assertTrue({"4","5"} & {c.sha256 for c in reviews.call_args.args[1]})

    def test_consistent_palette_preferred(self):
        import tempfile
        from pathlib import Path
        from types import SimpleNamespace
        from PIL import Image
        from manual_media_preview import _rank_reels
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            clips = []
            for idx,color in enumerate(["#cc77dd","#858b90","#898d8f","#878b8d"]):
                clips.append(SimpleNamespace(sha256=str(idx),duration=5, title="fog lake",
                                             tags="",page_url=""))
                for j in (1,2,3):
                    Image.new("RGB",(36,64),color).save(root/f"source-{idx}-{j}.jpg")
            best,_ = next(_rank_reels(clips,3,["fog lake"],8,root,"lake",reviews=[]))
            self.assertNotIn(clips[0],best)

    def test_reserved_cost_only_settles_complete_usage(self):
        import os
        from unittest.mock import patch
        from ai_client import ModelRouter, TokenBudgetExceeded
        with patch.dict(os.environ, {"YS_ASTRA_REELS":"1","AI_MODEL_LIGHT":"gpt-4.1-mini"}):
            router=ModelRouter(session=self.session,openai_key="fixture")
            response=self.session.post.return_value
            response.status_code=200
            data={"choices":[{"message":{"content":"ok"}}],
                  "usage":{"prompt_tokens":20,"completion_tokens":5,"total_tokens":25}}
            response.json.return_value=data
            router.complete("stock_tags","system","fixture",max_tokens=180)
            self.assertAlmostEqual(router.tracker.reserved_usd,0.000016)
            data.pop("usage")
            router.complete("stock_tags","system","fixture",max_tokens=180)
            self.assertGreater(router.tracker.reserved_usd,0.00030)
            router.tracker.reserved_usd=.60
            with self.assertRaises(TokenBudgetExceeded):
                router.complete("stock_tags","system","fixture",max_tokens=180)
            self.assertEqual(self.session.post.call_count,2)

    def test_delivery_instruction_stays_outside_title(self):
        from reel_brief import requested_reel_title
        self.assertEqual(requested_reel_title("Титр: «Там, где тише». Без публикации."),"Там, где тише")

    def test_background_keeps_repeated_subject(self):
        from licensed_media import rank_video_candidates
        from types import SimpleNamespace
        def candidate(title):
            return SimpleNamespace(title=title,tags="",page_url="",width=720,height=1280)
        shore=candidate("mist, lake, dawn")
        road=candidate("morning, fog, road")
        self.assertEqual(rank_video_candidates([road,shore],"morning fog",
            ["morning fog","misty lake","lake sunrise"])[0],shore)
