"""Offline boundary tests for the private calibration entry point."""
import os
import unittest
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from unittest.mock import patch

import reels_private_trial as trial


class TrialTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.work = Path(stack.enter_context(TemporaryDirectory()))
        self.out = self.work / "out"
        self.out.mkdir()
        self.report = {"publication_authorized": False}
        self.missing = set()
        self.bad = set()
        self.calls = []
        self.verdicts = []
        self.scenes = [dict(role=r, query=q, fallback_query=q+" trees", subjects=["snow"],
                            context=[], setting=[], seconds_hint=4, cue=q, exclude=[], people=False)
                       for r, q in zip(("opening","bridging","ending"),("snow forest","snow road","snow town"))]
        stack.enter_context(patch.dict(os.environ, OPENROUTER_API_KEY="test", REELS_BRIEF="Снег"))
        for name in ("ReelSourceCache","GrowthDB","StockAggregator","ModelRouter","validate_video_source",
                     "plan_reel","acquire_verified","_review_cut","build_video_reel","audit_video"):
            setattr(self, name, stack.enter_context(patch.object(trial, name)))
        self.final_review = stack.enter_context(patch.object(trial,"final_review",side_effect=lambda router,path,*args: {"status":"pass","artifact_sha256":trial.file_sha256(path)}))
        self.plan_reel.return_value = dict(scenes=self.scenes,visual_title="Снег",visual_subtitle="")
        self.acquire_verified.side_effect = self.acquire
        self._review_cut.side_effect = self.judge
        self.ReelSourceCache.return_value.replacement.side_effect = lambda _p,row,_f: dict(row)
        self.build_video_reel.side_effect = self.render
        self.audit_video.side_effect = lambda path,*a,**k: NS(passed=True,artifact_sha256=trial.file_sha256(path))

    def acquire(self, stock, queries, kind, work, check, used, **kw):
        role = next(iter(kw["scenes"].values()))["role"]
        self.calls.append(role)
        if role in self.missing:
            return [], []
        path = self.work / f"src{len(self.calls)}"
        path.write_text(path.name)
        return [NS(local_path=str(path), sha256=trial.file_sha256(path), scene_role=role,
                   license_url="license", author="author", title="white ceramic cup", description="", page_url=path.name, ai_generated=False,
                   origin_verified=role not in self.bad)], []

    def judge(self, router, prompt, shots, seconds, clips, reserve, cache, reviews, **kwargs):
        verdict = self.verdicts.pop(0)
        if isinstance(verdict, Exception):
            raise verdict
        if verdict is not None:
            reviews.append(verdict)
        timeline = kwargs.get("locked_timeline") or [
            dict(role=c.scene_role,start=float(i),frames=seconds*30//len(clips),duration=seconds/len(clips))
            for i,c in enumerate(clips)]
        return NS(clips=clips, timeline=timeline, review=verdict)

    def render(self, clips, path, *a, **kw):
        path.write_bytes(b"test")
        return {"duration": kw["total_seconds"], "continuity": {"black_intervals":[]}}

    def run_trial(self, *reviews):
        self.verdicts = list(reviews)
        trial.run(self.work, self.out, self.report)

    def verdict(self, rejected=(), brief="match"):
        return dict(continuity="consistent", rejected=list(rejected), brief=brief, scores={"story":.6},
                    weakest_shot=.5, replan=False)

    def test_only_weak_scene_replaced(self):
        self.run_trial(self.verdict([2]), self.verdict())
        self.assertEqual(self.calls, ["opening","bridging","ending","bridging"])
        self.assertEqual([s["url"] for s in self.report["sources"]], ["src1","src4","src3"])
        self.assertTrue((self.out/"preview.mp4").exists())

    def test_soft_rejections_keep_best(self):
        self.run_trial(self.verdict([2]), self.verdict([1,2]))
        self.assertEqual(self.report["sources"][1]["url"], "src2")
        self.assertTrue((self.out/"manual-review.mp4").exists())
        self.assertEqual(self._review_cut.call_count, 2)

    def test_failed_replacement_keeps_first(self):
        self.run_trial(self.verdict([2]), RuntimeError("short clip"))
        self.assertTrue(self.report["manual_fallback"])

    def test_offline(self):
        self.run_trial(None)
        self.assertTrue(self.report["judge_unavailable"])
        self.assertFalse((self.out/"preview.mp4").exists())
        self.assertTrue((self.out/"manual-review.mp4").exists())

    def test_missing_bridge(self):
        self.missing.add("bridging")
        self.run_trial(self.verdict())
        self.assertEqual(self.calls.count("bridging"), 3)
        self.assertEqual(len(self.report["sources"]),2)
        self.assertTrue(self.report["manual_fallback"])

    def test_fixed_count(self):
        self.missing.add("bridging")
        with patch.dict(os.environ, REELS_BRIEF="Снег, 3 плана"), self.assertRaises(RuntimeError):
            self.run_trial()
        self._review_cut.assert_not_called()

    def test_unconfirmed_short_cut(self):
        self.missing.add("bridging")
        with self.assertRaises(RuntimeError):
            self.run_trial(None)
        self.build_video_reel.assert_not_called()

    def test_conflict(self):
        with self.assertRaises(RuntimeError):
            self.run_trial(self.verdict([1,2], "conflict"))
        self.build_video_reel.assert_not_called()

    def test_invalid_source(self):
        self.bad.add("ending")
        with self.assertRaises(RuntimeError):
            self.run_trial()
        self._review_cut.assert_not_called()

    def test_technical_failure(self):
        self.audit_video.side_effect = lambda *a, **kw: NS(passed=False)
        with self.assertRaises(RuntimeError):
            self.run_trial(None)
        self.assertEqual(list(self.out.iterdir()), [])

    def test_corrupt_first_file_is_replaced_before_judging(self):
        self.ReelSourceCache.return_value.probe.side_effect = [RuntimeError("bad file"), {}, {}, {}]
        self.run_trial(self.verdict())
        self.assertEqual(self.calls, ["opening","opening","bridging","ending"])
        self.assertEqual(self.report["sources"][0]["url"], "src2")

    def test_missing_opening_never_shortened(self):
        self.missing.add("opening")
        with self.assertRaises(RuntimeError):
            self.run_trial()
        self._review_cut.assert_not_called()

    def test_unavailable_retry_keeps_reviewed_cut(self):
        self.run_trial(self.verdict([2]), None)
        self.assertEqual(self.report["sources"][1]["url"], "src2")
        self.assertTrue(self.report["manual_fallback"])
        self.assertEqual(self._review_cut.call_count, 2)

    def test_ten_seconds_no_titles_even_on_retry(self):
        with patch.dict(os.environ, REELS_BRIEF="Сделай рилс на 10 секунд, 3 плана. Сначала кофейные зёрна, затем кофе наливают в чашку, в конце чашка с паром. Без титров"):
            self.run_trial(self.verdict([2]), self.verdict())
        self.assertEqual([c.args[3] for c in self._review_cut.call_args_list], [10, 10])
        args = self.build_video_reel.call_args.kwargs
        self.assertEqual(args["total_seconds"], 10)
        self.assertEqual([args[k] for k in ("title", "subtitle", "brand_line")], ["", "", ""])
        self.assertEqual(len(self.report["sources"]), 3)

    def test_linked_cups_reserve_and_targeted_retry(self):
        for scene, q in zip(self.scenes, ["coffee beans", "pour coffee into cup", "steaming coffee mug"]):
            scene.update(query=q, subjects=q.split(), fallback_query=q+" closeup")
        self.run_trial(dict(self.verdict([3]), continuity="shot_3"), self.verdict())
        calls = self.acquire_verified.call_args_list
        self.assertEqual([c.kwargs["compare"] for c in calls], [False, False, True, False])
        self.assertEqual(calls[2].kwargs["anchor"].page_url, "src2")
        self.assertIn("ceramic", calls[3].args[1][0])
        self.assertEqual([s["url"] for s in self.report["sources"]], ["src1","src2","src4"])

    def test_unresolved_object_change_is_manual_only(self):
        self.run_trial(*[dict(self.verdict([3]), continuity="shot_3") for _ in range(2)])
        self.assertIn("shot_3", self.report["warning"])
        self.assertTrue((self.out/"manual-review.mp4").exists())
        self.assertFalse((self.out/"preview.mp4").exists())

    def test_uncertain_continuity_is_manual(self):
        self.run_trial(dict(self.verdict(), continuity="unclear"))
        self.assertTrue(self.report["manual_fallback"])

    def test_collection_replaces_two_failed_rows_in_one_call(self):
        def choose(pools, *args):
            return [g[0] for g in pools], [g[1:] for g in pools]
        with patch.dict(os.environ, REELS_COLLECTION="1"), patch("reel_collection.shortlist",side_effect=choose):
            self.run_trial(self.verdict([1,2],"conflict"),self.verdict())
        self.assertEqual(self._review_cut.call_count,2)
        a,b = [c.args[4] for c in self._review_cut.call_args_list]
        self.assertEqual([i+1 for i in range(3) if a[i]!=b[i]],[1,2])
        self.assertEqual(self.report["replacement_rows"],[1,2])

    def test_same_visual_assignment_both_reviews(self):
        brief = "Только море на закате, без людей. В титрах звонок маме. Оформление: белый текст."
        with patch.dict(os.environ,REELS_BRIEF=brief):
            self.run_trial(self.verdict([2]),self.verdict())
        visual = self.plan_reel.call_args.args[0]
        self.assertIn("без людей",visual)
        self.assertNotIn("маме",visual)
        self.assertNotIn("белый",visual)
        self.assertEqual([c.args[1] for c in self._review_cut.call_args_list],[visual,visual])
        self.assertEqual(self.final_review.call_args.args[3],brief)
        self.assertEqual(self.build_video_reel.call_args.kwargs["prompt"],brief)

    def test_bad_query_replanned_before_stock_retry(self):
        def repair(router,brief,candidate,roles):
            self.assertEqual(roles,{"bridging"})
            candidate["scenes"][1] = dict(self.scenes[1],query="train arriving",subjects=["train"])
            return True
        bad = dict(self.verdict([2]),replan=True,scores={"query_2":.1,"plan":.6,"story":.5})
        with patch.object(trial,"repair_plan",side_effect=repair):
            self.run_trial(bad,self.verdict())
        self.assertEqual(self.report["replan_rows"],[2])
        self.assertIn("train",self.report["search"][-1][0])
        self.assertEqual(self.calls.count("opening"),1)

    def test_failed_final_review_keeps_draft(self):
        self.final_review.side_effect = None
        self.final_review.return_value={"status":"unavailable"}
        self.run_trial(self.verdict())
        self.assertTrue((self.out/"manual-review.mp4").exists())
        self.assertFalse((self.out/"preview.mp4").exists())

    def test_story_failure_cannot_be_auto_approved(self):
        self.final_review.side_effect = None
        self.final_review.return_value={"status":"review","checks":{"story":"fail"}}
        self.run_trial(self.verdict())
        self.assertTrue(self.report["manual_fallback"])
        self.assertTrue((self.out/"manual-review.mp4").exists())
        self.assertFalse((self.out/"preview.mp4").exists())

    def test_explicit_caller_without_changing_final_quote(self):
        from reel_direction import address_dialogue
        with patch("reel_direction.fit_caption",side_effect=lambda s:[s]):
            for name,word in [("маме","Мам"),("папе","Пап"),("сыну","Сынок")]:
                rows=address_dialogue("В титрах видеозвонок "+name,[["Смотри,","какое море!"],["Финал"]])
                self.assertEqual(rows[0],[f"— {word}, смотри, какое море!"])
                self.assertEqual(rows[1],["Финал"])
            original=[["Смотри,","какое море!"],["Финал"]]
            self.assertEqual(address_dialogue("В титрах звонок другу",original.copy()),original)

    def test_final_verdict_for_different_export_is_draft(self):
        self.final_review.side_effect = None
        self.final_review.return_value = {"status":"pass","artifact_sha256":"another-digest"}
        self.run_trial(self.verdict())
        self.assertTrue((self.out/"manual-review.mp4").exists())
        self.assertFalse((self.out/"preview.mp4").exists())

    def test_small_contrast_never_passes_release_gate(self):
        def render(*args, **kwargs):
            kwargs["report"]["weak_layout"] = True
            return self.render(*args, **kwargs)
        self.build_video_reel.side_effect = render
        self.run_trial(self.verdict())
        self.assertTrue((self.out/"manual-review.mp4").exists())
        self.assertFalse((self.out/"preview.mp4").exists())

    def test_replacement_keeps_the_same_frame_slots_and_untouched_starts(self):
        self.ReelSourceCache.return_value.replacement.side_effect = lambda _p,row,_f: dict(row,start=2.5)
        self.run_trial(self.verdict([2]),self.verdict())
        timeline = self._review_cut.call_args.kwargs["locked_timeline"]
        self.assertEqual([row["start"] for row in timeline],[0.0,2.5,2.0])
        self.assertEqual([row["frames"] for row in timeline],[160,160,160])
