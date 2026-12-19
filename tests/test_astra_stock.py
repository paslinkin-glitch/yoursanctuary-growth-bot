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

    def test_rejected_first_collection_reaches_broader_search(self):
        import tempfile,hashlib
        from pathlib import Path
        from types import SimpleNamespace
        from unittest.mock import patch
        from PIL import Image
        import manual_media_preview as preview
        import astra_reels
        runner = Mock()
        runner.router.complete.return_value.text = '["misty lake","foggy shore","lake reflections"]'
        exact = ["morning lake mist","morning lake fog","dawn lake fog"]
        route = {"kind":"video","stock_queries":exact,"_card":{"id":"fixture"}}
        def clip(idx):
            sha=hashlib.sha256(str(idx).encode()).hexdigest()
            return SimpleNamespace(sha256=sha,local_path=sha,page_url="p"+str(idx),
                download_url="d"+str(idx),license_url="license",origin_verified=True,
                author="author",ai_generated=False,width=720,height=1280,duration=5,
                title="misty lake",tags="fog")
        batches = [([clip(i) for i in range(10)],[]),([clip(10),clip(11)],[])]
        new_shas={clip(10).sha256,clip(11).sha256}
        def sample(c,work):
            for j in range(4):
                Image.new("RGB",(36,64),"#858b90").save(work/f"source-{c.sha256[:10]}-{j}.jpg")
        def curate(router,mode,prompt,boards,**kwargs):
            import re
            ids=re.findall(r"C\d+",prompt.split("ID ")[-1] if mode=="anchor" else prompt.split("для ")[-1] if mode=="compare" else prompt.split("ID ")[-1])
            if mode=="anchor":return {"mode":mode,"anchor_id":"C01","observation":"misty lake"}
            if mode=="inspect":return {"mode":mode,"clips":[{"id":i,"pass":True,"observation":"fog lake"} for i in ids]}
            return {"mode":mode,"anchor_id":"C01","clips":[dict(id=i,temperature=8,brightness_contrast=8,saturation=8,style=8,score=8 if int(i[1:])>=11 or int(i[1:])<=5 else 6,observation="fog lake") for i in ids]}
        acquire = Mock(side_effect=batches)
        class ReachedSecondReview(Exception):
            pass
        reject = {"pass":False,"observation":"wrong scene"}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            catalog = root/"catalog.json"
            catalog.write_text('{"entries":[]}')
            with patch.multiple(preview, CAT=catalog,REPORTS=root,checkpoint=Mock(),run_cli=Mock(),
                    text_gate_passed=lambda qa: True,exact_hash=str,source_view=sample,
                    env={"GITHUB_ACTIONS":"true","GITHUB_REF_NAME":"main","YS_ASTRA_REELS":"1"}.get,
                    resolve_video_typography=lambda *args: ("","",{"required":False}),
                    acquire_verified=acquire), patch.object(astra_reels,"_curation_request",side_effect=curate), patch.object(astra_reels,"sources",
                    side_effect=[reject,reject,ReachedSecondReview]) as reviews:
                with self.assertRaises(ReachedSecondReview):
                    preview.prepare_manual_preview(runner,0,"fixture","3 плана, 8 секунд",route,"",None,root)
                self.assertEqual(acquire.call_args_list[0].args[1],exact)
                self.assertEqual(acquire.call_args_list[1].args[1],["misty lake","foggy shore","lake reflections"])
                self.assertEqual(acquire.call_args_list[0].kwargs["video_limit"],10)
                self.assertEqual(acquire.call_args_list[1].kwargs["video_limit"],5)
                reviewed={c.sha256 for c in reviews.call_args.args[1]}
                self.assertIn(clip(0).sha256,reviewed)
                self.assertTrue(reviewed & new_shas)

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


class CollectionTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        from pathlib import Path
        from hashlib import sha256
        from PIL import Image
        from stock_media import StockCandidate
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.work=Path(self.tmp.name)
        self.clips=[]
        for i in range(12):
            h=sha256(str(i).encode()).hexdigest()
            c=StockCandidate("pexels","video","misty lake",f"https://www.pexels.com/video/{i}",
                f"https://videos.pexels.com/{i}.mp4","Pexels License",
                "creator A" if i<5 else "creator B",width=720,height=1280,duration=6,
                sha256=h,collection_id="fog" if i<5 else "")
            for j in range(4):
                Image.new("RGB",(36,64),"#cc8833" if i==2 else "#778899").save(self.work/f"source-{h[:10]}-{j}.jpg")
            self.clips.append(c)
        self.router=Mock()
        self.router.resolve_route.return_value=("openai","gpt-6.3-astra",1000)

    def _reply(self,router,mode,prompt,boards,**kwargs):
        import re
        self.assertTrue(all(p.exists() for p in boards))
        self.assertLessEqual(len(boards),4)
        parts=prompt.rsplit("ID ",1)[-1] if mode!="compare" else prompt.rsplit("для ",1)[-1]
        ids=re.findall(r"C\d+",parts)
        if mode=="inspect":
            return {"mode":mode,"clips":[dict(id=i,observation="fog and water",**{"pass":i!="C02"}) for i in ids]}
        if mode=="anchor":
            return {"mode":mode,"anchor_id":"C01","observation":"cool diffuse light"}
        self.assertEqual(mode,"compare")
        self.assertNotIn("C02",ids)
        return {"mode":mode,"anchor_id":"C01","clips":[dict(id=i,temperature=4 if i=="C03" else 8,
            saturation=8,brightness_contrast=8,style=8,score=8 if i!="C04" else 6,
            observation="matching diffused light") for i in ids]}

    def test_curator_rejects_low_axis_and_overall_and_caches(self):
        from astra_reels import CollectionCurator
        from unittest.mock import patch
        curator=CollectionCurator(self.router,self.work,"fog lake",{"id":"R01"})
        with patch("astra_reels._curation_request",side_effect=self._reply) as requests:
            eligible=curator.curate(self.clips[:10],3)
            self.assertEqual(curator.anchor_sha,self.clips[0].sha256)
            self.assertEqual(eligible,[self.clips[0],*self.clips[4:10]])
            self.assertFalse(curator.approves([self.clips[0],self.clips[2],self.clips[4]]))
            self.assertFalse(curator.approves(self.clips[4:7])) # anchor mandatory
            self.assertTrue(curator.approves([self.clips[0],self.clips[4],self.clips[5]]))
            prev=requests.call_count
            curator.curate(self.clips[:10],3)
            self.assertEqual(requests.call_count,prev)
            curator.curate(self.clips,3)
            self.assertEqual(requests.call_count,prev+2) # only newly added inspect/compare
            evidence=curator.evidence()
            self.assertEqual(len(evidence["individual"]),12)
            self.assertEqual(len(evidence["comparisons"]),10)
            self.assertTrue(all(x["anchor_sha256"]==curator.anchor_sha for x in evidence["comparisons"]))

    def test_incomplete_or_duplicate_review_cannot_approve(self):
        from astra_reels import CollectionCurator
        from unittest.mock import patch
        for rows in ([],[{"id":"C01","pass":True,"observation":"visible fog"}]*3):
            curator=CollectionCurator(self.router,self.work,"fog lake",{})
            with patch("astra_reels._curation_request",return_value={"mode":"inspect","clips":rows}):
                with self.assertRaises(RuntimeError):
                    curator.curate(self.clips[:3],3)
            self.assertFalse(curator.approves(self.clips[:3]))

    def test_compare_bad_anchor_or_noninteger_is_hard_failure(self):
        from astra_reels import CollectionCurator
        from unittest.mock import patch
        for bad in ("C04",True,11,6.5):
            curator=CollectionCurator(self.router,self.work,"fog lake",{})
            def reply(router,mode,prompt,boards,**kwargs):
                data=self._reply(router,mode,prompt,boards,**kwargs)
                if mode=="compare":
                    if bad=="C04":data["anchor_id"]=bad
                    else:data["clips"][0]["score"]=bad
                return data
            with patch("astra_reels._curation_request",side_effect=reply):
                with self.assertRaises(RuntimeError):
                    curator.curate(self.clips[:6],3)
            self.assertFalse(curator.approves([self.clips[0],self.clips[4],self.clips[5]]))

    def test_missing_sample_stops_before_visual_request(self):
        from astra_reels import CollectionCurator
        from unittest.mock import patch
        (self.work/f"source-{self.clips[0].sha256[:10]}-0.jpg").unlink()
        curator=CollectionCurator(self.router,self.work,"fog lake",{})
        with patch("astra_reels._curation_request") as requests:
            with self.assertRaises(RuntimeError):curator.curate(self.clips[:3],3)
            requests.assert_not_called()

    def test_same_collection_and_author_preferred_but_platform_is_not_author(self):
        from stock_media import stock_group_keys
        from licensed_media import rank_video_candidates
        from dataclasses import replace
        anchor=self.clips[0]
        another=replace(self.clips[4],collection_id="",author="creator A")
        platform=replace(self.clips[5],provider="mixkit",author="Mixkit")
        self.assertFalse(stock_group_keys(platform))
        ranked=rank_video_candidates([self.clips[6],another,self.clips[3]],"misty lake",
            ["misty lake","fog lake"],preferred_sources=[anchor],curate=True)
        self.assertEqual(ranked,[self.clips[3],another,self.clips[6]])

    def test_ranked_sequences_cannot_omit_anchor_or_include_failed_clip(self):
        from astra_reels import CollectionCurator
        from manual_media_preview import _rank_reels
        from unittest.mock import patch
        curator=CollectionCurator(self.router,self.work,"fog lake",{})
        with patch("astra_reels._curation_request",side_effect=self._reply):
            eligible=curator.curate(self.clips[:10],4)
        choices=list(_rank_reels(eligible,4,["fog lake"],12,self.work,"fog lake",reviews=[],curator=curator))
        self.assertTrue(choices)
        for choice,_ in choices:
            self.assertTrue(curator.approves(choice))
            self.assertEqual(len(choice),4)
            self.assertIn(self.clips[0],choice)

    def test_no_group_acceptance_means_no_render(self):
        from astra_reels import CollectionCurator
        from unittest.mock import patch
        import manual_media_preview as preview
        import astra_reels
        from pathlib import Path
        from PIL import Image
        from types import SimpleNamespace
        runner=Mock()
        runner.d1.pause_state.return_value={"paused":0}
        runner.router.complete.return_value.text='["misty lake","foggy shore","lake reflections"]'
        clips=self.clips
        for c in clips:
            c.local_path=c.sha256
            c.origin_verified=True
            c.license_url="http://license"
        def sample(c,work):
            for j in range(4):
                Image.new("RGB",(36,64),"#778899").save(work/f"source-{c.sha256[:10]}-{j}.jpg")
        catalog=self.work/"catalog.json"
        catalog.write_text('{"entries":[]}')
        route={"kind":"video","stock_queries":["morning lake mist","morning fog","dawn mist"],"_card":{"id":"fixture"}}
        with patch.multiple(preview,CAT=catalog,REPORTS=self.work,checkpoint=Mock(),run_cli=Mock(),
            text_gate_passed=lambda qa:True,exact_hash=str,source_view=sample,
            env={"GITHUB_ACTIONS":"true","GITHUB_REF_NAME":"main","YS_ASTRA_REELS":"1"}.get,
            resolve_video_typography=lambda *args:("","",{"required":False}),
            acquire_verified=Mock(side_effect=[(clips[:10],[]),(clips[10:],[]),([],[])]),
            build_video_reel=Mock()) as patches, patch.object(astra_reels,"_curation_request",side_effect=self._reply),             patch.object(astra_reels,"sources",return_value={"pass":False,"observation":"несовместимы на стыке"}):
            with self.assertRaisesRegex(RuntimeError,"Astra отклонила план"):
                preview.prepare_manual_preview(runner,0,"fixture","3 плана, 8 секунд",route,"",None,self.work)
            preview.build_video_reel.assert_not_called()
            self.assertFalse(list(self.work.glob("*.mp4")))
