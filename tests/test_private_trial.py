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
        self.plan_reel.return_value = dict(scenes=self.scenes,visual_title="Снег",visual_subtitle="")
        self.acquire_verified.side_effect = self.acquire
        self._review_cut.side_effect = self.judge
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

    def judge(self, router, prompt, shots, seconds, clips, reserve, cache, reviews):
        verdict = self.verdicts.pop(0)
        if isinstance(verdict, Exception):
            raise verdict
        if verdict is not None:
            reviews.append(verdict)
        return NS(clips=clips, timeline=[dict(start=0, frames=120)] * len(clips), review=verdict)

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

    def run_gate(self, gate_result="match", *reviews, provisional=False, criteria=None, shortlist=None):
        self.verdicts = list(reviews or (self.verdict(),))
        for scene in self.scenes:
            scene.update(subjects=["snow"], context=[], setting=[])
        factory = self.acquire_verified.side_effect

        def acquire(*a, **kw):
            clips, trace = factory(*a, **kw)
            for clip in clips:
                clip.page_url = "https://example.org/" + clip.page_url
            if provisional:
                trace = [{"candidates": [{"downloaded_sha256": clip.sha256,
                                           "selection_basis": "frames_required"} for clip in clips]}]
            return clips, trace

        self.acquire_verified.side_effect = acquire

        def judge_final(path, *_):
            return {"status": gate_result, "sha256": trial.file_sha256(path), "criteria": criteria or {}}

        with patch("reel_collection.shortlist", side_effect=shortlist or (lambda pools, *_:
                   ([g[0] for g in pools], [g[1:] for g in pools]))), \
             patch.object(trial, "review_export", side_effect=judge_final) as final:
            trial.run(self.work, self.out, self.report, reference_gate=True)
        return final

    def test_reference_gate_is_required_for_a_finished_reel(self):
        self.run_gate().assert_called_once()
        self.assertEqual(self.report["reference_review"]["status"], "match")
        self.assertTrue((self.out / "reel.mp4").exists())
        self.assertFalse(self.report["manual_fallback"])
        self.assertEqual(self.acquire_verified.call_args.kwargs["provider_priority"][:4],
                         ("mixkit", "coverr", "pexels", "dareful"))

    def test_technically_valid_cut_with_weak_story_is_only_a_draft(self):
        self.run_gate("draft").assert_called_once()
        self.assertTrue((self.out / "manual-review.mp4").exists())
        self.assertFalse((self.out / "reel.mp4").exists())

    def test_replacement_reserves_second_review_for_exact_export(self):
        self.ReelSourceCache.return_value.replacement.return_value = dict(start=1, frames=120)
        self.run_gate("draft", self.verdict([2])).assert_called_once()
        self.assertEqual(self._review_cut.call_count, 1)
        self.assertTrue(self.report["review_is_pre_replacement"])
        self.assertTrue((self.out / "manual-review.mp4").exists())

    def test_provisional_footage_requires_explicit_brief_confirmation(self):
        self.run_gate(provisional=True).assert_called_once()
        self.assertEqual(self.report["outcome"], "draft")
        self.assertFalse(self.report["autonomy_verified"])
        self.assertFalse((self.out / "reel.mp4").exists())
        self.assertTrue((self.out / "manual-review.mp4").exists())

    def test_final_brief_rejection_keeps_the_private_draft(self):
        self.run_gate("draft", criteria={"brief": "mismatch"}).assert_called_once()
        self.assertEqual(self.report["outcome"], "draft")
        self.assertFalse(self.report["autonomy_verified"])
        self.assertFalse(self.report["publication_authorized"])
        self.assertTrue((self.out / "manual-review.mp4").exists())

    def test_replacement_tries_next_reserve_if_first_cannot_fit(self):
        def pools_for_cut(pools, *_):
            self.assertGreaterEqual(len(pools[1]), 3)
            return [g[0] for g in pools], [[], pools[1][1:], []]
        cache = self.ReelSourceCache.return_value
        cache.replacement.side_effect = [None, {"start": 2, "frames": 120}]
        self.run_gate("draft", self.verdict([2]), shortlist=pools_for_cut).assert_called_once()
        first_cut = self._review_cut.call_args.args[4]
        final_paths = self.build_video_reel.call_args.args[0]
        self.assertEqual([final_paths[0],final_paths[2]], [first_cut[0].local_path,first_cut[2].local_path])
        self.assertNotEqual(final_paths[1], first_cut[1].local_path)
        self.assertEqual(cache.replacement.call_count, 2)
        self.assertEqual(self.report["replacement_rows"], [2])

    def test_provisional_footage_can_pass_with_explicit_brief_confirmation(self):
        self.run_gate(provisional=True, criteria={"brief":"match"}).assert_called_once()
        self.assertEqual(self.report["metadata_fallback_roles"], ["opening","bridging","ending"])
        self.assertEqual(self.report["outcome"], "reference_match")
        self.assertTrue((self.out / "reel.mp4").exists())

    def test_one_unrepairable_plan_does_not_undo_other_replacement(self):
        cache = self.ReelSourceCache.return_value
        cache.replacement.side_effect = [None, None, {"start": 2, "frames": 120}]
        def pools_for_cut(pools, *_):
            return [g[0] for g in pools], [pools[0][1:3], pools[1][1:2], []]
        # The first shot exhausts two stored candidates and a targeted stock lookup.
        # Its original is retained; the second shot is an independent success.
        real_lookup = self.acquire_verified.side_effect
        def match(*args, **kwargs):
            if args[3].name.endswith("True"):
                return [], []
            return real_lookup(*args, **kwargs)
        self.acquire_verified.side_effect = match
        self.run_gate("draft", self.verdict([1,2]), shortlist=pools_for_cut)
        self.assertEqual(self.report["replacement_rows"], [2])
        a = self._review_cut.call_args.args[4]
        b = self.build_video_reel.call_args.args[0]
        self.assertEqual((b[0], b[2]), (a[0].local_path,a[2].local_path))
        self.assertNotEqual(b[1], a[1].local_path)
