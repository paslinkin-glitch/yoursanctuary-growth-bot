"""Проверяем соответствие брифу до кодирования и границы повторного подбора."""
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import requests
from PIL import Image

import manual_media_preview as preview
from ai_client import ModelRouter, TokenBudgetExceeded
from media_pipeline import ReelSourceCache, sample_reel_shot
from media_production import ReelBlocked
from reel_review import (ENDPOINT, MODEL, ReviewUnavailable, rejected_shots,
                         repair_plan, review_sequence)
from reel_scenario import ROLES, Scene
from stock_media import StockCandidate


@patch.dict(os.environ, OPENROUTER_API_KEY="test")
class ReelReviewTests(unittest.TestCase):
    def setUp(self):
        self.router = ModelRouter(session=Mock())
        self.shots = [Scene(role=role, cue="Волны у берега", query=f"sea {detail}", seconds_hint=3,
                            fallback_query=f"ocean {detail}", subjects=["sea", "ocean"], context=[], setting=[], exclude=[], people=False)
                      for role, detail in zip(ROLES, ("waves", "foam", "horizon"))]
        self.strips = [Image.new("RGB", (540, 320)) for _ in self.shots]
        self.scores = dict.fromkeys(("plan", "story", "query_1", "query_2", "query_3",
                                     "shot_1", "shot_2", "shot_3"), 0.8)
        self.answers = {k: {"type": "score", "score": v * 3} for k, v in self.scores.items()}
        self.answers["outlier"] = {"type": "choice", "choice": "none"}
        self.answers["brief"] = {"type": "choice", "choice": "match"}
        self.payload = {"answers": self.answers, "usage": {"input_tokens": 2050, "cost": 0.000205}}
        self.response = self.router.session.post.return_value
        self.response.status_code = 200
        self.response.json.return_value = self.payload
        self.reviews = []

    def review(self):
        review_sequence(self.router, "Море", self.shots, ["a", "b", "c"], self.reviews, self.strips)

    def compare_palette(self, answer, **changes):
        self.answers.update(alt_brief=self.answers["brief"].copy(),
                            alt_shot=self.answers["shot_2"].copy(),
                            alt_story=self.answers["story"].copy())
        self.answers.update(changes)
        if answer is not None:
            self.answers["palette"] = answer
        return review_sequence(self.router, "Море", self.shots, ["a", "b", "c"], [],
                               self.strips, alternative=(1, "extra", self.strips[1]))

    def test_palette_breaks_only_a_passing_tie_in_one_request(self):
        result = self.compare_palette({"type": "choice", "choice": "alternate"})
        self.router.session.post.assert_called_once()
        body = self.router.session.post.call_args.kwargs["json"]
        self.assertEqual(set(body["questions"]), set(self.answers))
        self.assertEqual(result["ordered_sha256"], ["a", "extra", "c"])
        self.assertTrue(result["comparison"]["palette_decided"])
        self.assertFalse(result["rejected"])
        self.assertFalse(result["replan"])

    def test_palette_optional_or_uncertain_keeps_original(self):
        for value in (None, {}, {"type": "refusal"}, {"type": "choice", "choice": []},
                      {"type": "choice", "choice": "unknown"},
                      {"type": "choice", "choice": "primary"},
                      {"type": "choice", "choice": "tie"}):
            with self.subTest(value=value):
                result = self.compare_palette(value)
                self.assertFalse(result["comparison"]["selected"])
                self.assertFalse(result["rejected"])

    def test_palette_cannot_override_story_brief_or_scene(self):
        for changes in (dict(alt_story={"type": "score", "score": 2}),
                        dict(alt_brief={"type": "choice", "choice": "conflict"}),
                        dict(alt_shot={"type": "score", "score": 1}),
                        dict(alt_shot={"type": "score", "score": 2.2})):
            result = self.compare_palette({"type": "choice", "choice": "alternate"}, **changes)
            self.assertFalse(result["comparison"]["selected"])
        result = self.compare_palette({"type": "choice", "choice": "primary"},
                                      alt_story={"type": "score", "score": 3})
        self.assertTrue(result["comparison"]["selected"])
        self.assertFalse(result["comparison"]["palette_decided"])

    def test_palette_respects_scene_score_even_when_weakest_is_unchanged(self):
        self.answers["shot_1"]["score"] = 1.8
        result = self.compare_palette({"type": "choice", "choice": "alternate"},
                                      alt_shot={"type": "score", "score": 2.2})
        self.assertFalse(result["comparison"]["selected"])

    def test_palette_never_rescues_rejected_tie(self):
        self.answers["plan"]["score"] = 0
        result = self.compare_palette({"type": "choice", "choice": "alternate"})
        self.assertFalse(result["comparison"]["selected"])
        self.assertTrue(result["replan"])
        self.assertEqual(result["rejected"], [1, 2, 3])

    def test_season_break_rejects_first_shot_despite_good_individual_scores(self):
        self.router.check_object_continuity = True
        self.answers["continuity"] = {"type":"choice", "choice":"consistent"}
        self.answers["season_continuity"] = {"type":"choice", "choice":"shot_1"}
        self.review()
        self.assertEqual(self.reviews[0]["season_continuity"],"shot_1")
        self.assertEqual(self.reviews[0]["rejected"],[1])
        self.assertEqual(self.reviews[0]["continuity"],"shot_1")
        q = self.router.session.post.call_args.kwargs["json"]["questions"]["season_continuity"]
        self.assertIn("голые ветки",q["instructions"].casefold())
        self.router.session.post.assert_called_once()

    def test_bad_season_alternative_cannot_win_a_palette_tie(self):
        self.router.check_object_continuity = True
        self.answers["continuity"] = {"type":"choice", "choice":"consistent"}
        self.answers["alt_continuity"] = {"type":"choice", "choice":"consistent"}
        self.answers["season_continuity"] = {"type":"choice","choice":"coherent"}
        self.answers["alt_season_continuity"] = {"type":"choice","choice":"shot_2"}
        r = self.compare_palette({"type":"choice","choice":"alternate"})
        self.assertFalse(r["comparison"]["selected"])
        self.assertEqual(r["comparison"]["alternate_season_continuity"],"shot_2")

    def test_season_can_be_unobservable_or_intentionally_changed(self):
        self.router.check_object_continuity = True
        self.answers["continuity"] = {"type":"choice", "choice":"consistent"}
        for response in ("not_visible","intentional"):
            with self.subTest(response=response):
                self.reviews = []
                self.answers["season_continuity"] = {"type":"choice","choice":response}
                self.review()
                self.assertEqual(self.reviews[0]["season_continuity"],response)
                self.assertEqual(self.reviews[0]["rejected"],[])
                self.assertEqual(self.reviews[0]["continuity"],"consistent")

    def test_missing_season_answer_is_not_reported_as_confirmed(self):
        self.router.check_object_continuity = True
        self.answers["continuity"] = {"type":"choice","choice":"consistent"}
        self.review()
        self.assertEqual(self.reviews[0]["season_continuity"],"not_verified")
        self.assertEqual(self.reviews[0]["continuity"],"unclear")

    def test_single_request_checks_plan_queries_shots_and_story(self):
        self.review()
        post = self.router.session.post
        post.assert_called_once()
        self.assertEqual(post.call_args.args, (ENDPOINT,))
        body = post.call_args.kwargs["json"]
        self.assertEqual(body["model"], MODEL)
        self.assertEqual(set(body["questions"]), set(self.answers))
        images = [item["image_url"] for item in body["state"] if isinstance(item, dict)]
        self.assertEqual(len(images), 3)
        self.assertTrue(all(x["url"].startswith("data:image/jpeg;base64,") for x in images))
        self.assertEqual(self.router.tracker.used_tokens, 2050)
        self.assertAlmostEqual(self.reviews[0]["scores"]["story"], 0.8)
        self.assertEqual(self.reviews[0]["cost_usd"], 0.000205)
        self.assertNotIn("base64", json.dumps(self.reviews))

    def test_retry_bound_and_weak_clip(self):
        self.answers["shot_2"]["score"] = 0.2
        self.review()
        self.assertFalse(self.reviews[0]["replan"])
        self.assertEqual(self.reviews[0]["rejected"], [2])
        self.answers["shot_2"]["score"] = 2.9
        self.review()
        with self.assertRaises(ReviewUnavailable):
            self.review()
        self.assertEqual(self.router.session.post.call_count, 2)

    def test_distinguishes_bad_query_bad_plan_and_broken_story(self):
        self.assertEqual(rejected_shots(dict(self.scores, query_1=0.1), 3), ([0], True))
        self.assertEqual(rejected_shots(dict(self.scores, plan=0.1), 3), ([0, 1, 2], True))
        self.assertEqual(rejected_shots(dict(self.scores, story=0.1, shot_3=0.6), 3), ([2], False))

    def test_story_break_uses_selected_scene_even_if_individual_shots_match(self):
        self.answers["story"]["score"] = 0.4
        self.answers["outlier"]["choice"] = "shot_3"
        self.review()
        self.assertEqual(self.reviews[0]["rejected"], [3])
        self.assertFalse(self.reviews[0]["replan"])

    def test_repair_preserves_unaffected_scenes_and_title(self):
        route = {"scenes": self.shots, "visual_title": "Тишина"}
        revised = [dict(s, query=f'{s["query"]} beach') for s in self.shots]
        with patch("reel_review.plan_reel", return_value={"scenes": revised}):
            repair_plan(self.router, "Море", route, {"bridging"})
        self.assertEqual(route["stock_queries"], ["sea waves", "sea foam beach", "sea horizon"])
        self.assertEqual(route["visual_title"], "Тишина")

    def test_uncertain_compliance_triggers_a_retry_and_missing_verdict_is_unavailable(self):
        for value in ("unclear", "conflict"):
            self.answers["brief"]["choice"] = value
            self.review()
            self.assertEqual(self.reviews[-1]["brief"], value)
            self.assertTrue(self.reviews[-1]["rejected"])
        self.reviews.clear()
        del self.answers["brief"]
        with self.assertRaises(ReviewUnavailable):
            self.review()

    def test_alternative_must_pass_its_own_brief_check(self):
        self.answers.update(alt_brief={"type": "choice", "choice": "conflict"},
                            alt_shot={"type": "score", "score": 3.0},
                            alt_story={"type": "score", "score": 3.0})
        self.answers["story"]["score"] = 0.8
        def compare():
            return review_sequence(self.router, "Море", self.shots, ["a", "b", "c"], self.reviews,
                                   self.strips, alternative=(1, "extra", self.strips[1]))
        self.assertEqual(compare()["ordered_sha256"], ["a", "b", "c"])
        self.answers["alt_brief"]["choice"] = "match"
        self.answers["alt_story"]["score"] = 1.1
        result = compare()
        self.assertEqual(result["ordered_sha256"], ["a", "extra", "c"])
        self.assertEqual(result["brief"], "match")
        self.assertTrue(result["rejected"])

    @patch.dict(os.environ, GITHUB_ACTIONS="true", GITHUB_REF_NAME="main")
    def _preview(self, *, missing=False, broken=False, fail_first_export=False,
                 prompt="Море", roles=ROLES, replace=("bridging",)):

        def clip(role, name):
            return StockCandidate("coverr", "video", "Sea", name, name, "Free", "Author",
                                  duration=8, origin_verified=True, license_url="license",
                                  scene_role=role, local_path=name, sha256=name)

        first = [clip(role, role) for role in roles]
        replacement = [] if missing else [clip(role, "replacement" if len(replace) == 1 else role+"2") for role in replace]
        acquire = Mock(side_effect=[(first, []), (replacement, []), ([], []), ([], [])])
        sources = Mock()
        sources.probe.return_value = {"width": 1080, "height": 1920, "duration": 8}
        sources.clips.side_effect = lambda paths: [(Path(p), 8) for p in paths]
        sources.timeline.side_effect = lambda clips, *_: [
            {"start": int(p.name == "replacement"), "duration": 4} for p, _ in clips]
        sources.sample.return_value = self.strips[0], 120
        def export(paths, path, *args, **kwargs):
            if fail_first_export and self.build.call_count == 1:
                raise OSError("Ошибка кодирования")
            path.write_bytes(b"mp4")
            return {"clips_used": len(paths), "continuity": {"black_intervals": []}, "cut_times": [4, 8]}
        build = Mock(side_effect=export)
        self.build, self.acquire = build, acquire

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            catalog = root / "catalog.json"
            catalog.write_text('{"entries":[]}', encoding="utf-8")
            self.git = Mock()
            legacy_sheet = Mock()
            tech = Mock(passed=not broken, issues=["invalid file"] if broken else [], checks={})
            with patch("subprocess.check_output", return_value=b""), patch.multiple(
                                preview, REPORTS=root, CAT=catalog, git_run=self.git, run_cli=Mock(),
                                probe_video=Mock(return_value={"width": 1080, "height": 1920, "codec": "h264", "duration": 12}),
                                audit_video=Mock(return_value=tech), _art_signals=Mock(return_value={}),
                                checkpoint=Mock(), source_view=legacy_sheet, acquire_verified=acquire,
                                exact_hash=lambda p: str(p) if isinstance(p, str) else tech.artifact_sha256,
                                build_video_reel=build, ReelSourceCache=Mock(return_value=sources),
                                text_gate_passed=Mock(return_value=True),
                                resolve_video_typography=Mock(return_value=("", "", {"required": False}))):
                tech.artifact_sha256 = "sha"
                try:
                    result = preview.prepare_manual_preview(Mock(router=self.router), 1, "draft", prompt,
                                                            {"kind": "video", "scenes": self.shots}, "", Mock(), root)
                    return json.loads(result[4].read_text(encoding="utf-8"))
                finally:
                    legacy_sheet.assert_not_called()
                    self.assertEqual(sources.probe.call_count, len(first) + (len(replacement) if acquire.call_count > 1 else 0))

    def test_two_weak_clips_still_yield_a_single_private_draft(self):
        self.answers["shot_2"]["score"] = 0.1
        receipt = self._preview()
        self.assertFalse(receipt["publication_authorized"])
        self.assertTrue(receipt["render_meta"]["manual_fallback"])
        self.assertIn("2", preview.preview_notice(receipt["render_meta"]))
        self.build.assert_called_once()
        self.assertFalse(self.acquire.call_args_list[0].kwargs["compare"])
        self.assertTrue(self.acquire.call_args.kwargs["compare"])
        self.assertEqual(self.acquire.call_args.args[1], ["ocean foam"])
        self.assertEqual(self.router.session.post.call_count, 2)

    def _story_results(self, *values):
        self.answers["outlier"]["choice"] = "shot_2"
        self.response.json.side_effect = [
            {**self.payload, "answers": dict(self.answers, story={"type": "score", "score": value})}
            for value in values
        ]

    def test_best_draft_preserves_exact_cut_and_pending_status(self):
        for second, selected, fallback in ((0.5, 1, True), (1.0, 1, True), (1.2, 2, True), (2.5, 2, False)):
            with self.subTest(second=second):
                self._story_results(1.0, second)
                receipt = self._preview()
                meta = receipt["render_meta"]
                self.assertEqual(meta["selected_review"], selected)
                self.assertEqual(meta["manual_fallback"], fallback)
                self.assertEqual(receipt["status"], "pending_owner_review")
                self.assertFalse(receipt["publication_authorized"])
                hashes = ["opening", "bridging" if selected == 1 else "replacement", "ending"]
                self.assertEqual([c["sha256"] for c in receipt["sources"]], hashes)
                self.assertEqual(meta["scene_reviews"][selected - 1]["ordered_sha256"], hashes)
                self.build.assert_called_once()
                self.assertEqual(self.build.call_args.args[0], hashes)
                self.assertEqual(self.build.call_args.kwargs["locked_timeline"][1]["start"], selected - 1)

    def test_conflict_keeps_the_better_cut_with_a_warning(self):
        self.answers["brief"]["choice"] = "conflict"
        self._story_results(0.8, 2.1)
        meta = self._preview()["render_meta"]
        self.assertTrue(meta["manual_fallback"])
        self.assertEqual(meta["selected_review"], 2)
        self.assertIn("расхождения", preview.preview_notice(meta))

    def test_match_outranks_conflict_even_if_story_score_is_lower(self):
        self.answers["outlier"]["choice"] = "shot_2"
        self.response.json.side_effect = [
            {**self.payload, "answers": dict(self.answers, story={"type": "score", "score": 1.0})},
            {**self.payload, "answers": dict(self.answers, brief={"type": "choice", "choice": "conflict"})},
        ]
        meta = self._preview()["render_meta"]
        self.assertEqual(meta["selected_review"], 1)
        self.assertTrue(meta["manual_fallback"])
        self.assertEqual(meta["scene_reviews"][1]["brief"], "conflict")

    def test_no_replacement_uses_the_only_checked_draft(self):
        self._story_results(0.8)
        meta = self._preview(missing=True)["render_meta"]
        self.assertTrue(meta["manual_fallback"])
        self.assertEqual(meta["selected_review"], 1)
        self.router.session.post.assert_called_once()

    def test_coffee_two_rejections_keep_the_attempt_with_one_weak_scene(self):
        weak = {"type": "score", "score": 0.1}
        answers = dict(self.answers, brief={"type": "choice", "choice": "conflict"}, shot_3=weak)
        self.response.json.side_effect = [
            {**self.payload, "answers": dict(answers, shot_1=weak)},
            {**self.payload, "answers": answers},
        ]
        meta = self._preview(prompt="Кофе, 3 плана", replace=("opening", "ending"))["render_meta"]
        self.assertEqual([r["rejected"] for r in meta["scene_reviews"]], [[1, 3], [3]])
        self.assertEqual(meta["selected_review"], 2)
        self.assertEqual(self.build.call_args.args[0], ["opening2", "bridging", "ending2"])
        self.assertIn("3", preview.preview_notice(meta))
        self.build.assert_called_once()

    def test_failed_review_keeps_unverified_draft_without_leaking_details(self):
        self.router.session.post.side_effect = requests.Timeout("private status=403")
        receipt = self._preview()
        meta = receipt["render_meta"]
        self.assertTrue(meta["manual_fallback"])
        self.assertIsNone(meta["selected_review"])
        self.assertEqual(meta["scene_reviews"], [])
        self.assertIn("не проверены", preview.preview_notice(meta))
        self.assertNotIn("403", json.dumps(receipt))
        self.assertFalse(receipt["publication_authorized"])
        self.build.assert_called_once()
        self.router.session.post.assert_called_once()

    def test_failed_second_review_prefers_the_known_cut(self):
        self._story_results(0.7)
        self.router.session.post.side_effect = [self.response, requests.Timeout()]
        meta = self._preview()["render_meta"]
        self.assertEqual(meta["selected_review"], 1)
        self.assertTrue(meta["manual_fallback"])
        self.assertEqual(self.build.call_args.args[0], list(ROLES))

    def test_bad_plan_and_unavailable_rewrite_cannot_lose_existing_cut(self):
        self.answers["plan"]["score"] = 0.2
        with patch("reel_review.plan_reel", side_effect=RuntimeError("private details")):
            receipt = self._preview(missing=True)
        self.assertEqual(receipt["render_meta"]["selected_review"], 1)
        self.assertTrue(receipt["render_meta"]["manual_fallback"])
        self.assertNotIn("private details", json.dumps(receipt))
        self.build.assert_called_once()

    def test_refused_review_does_not_override_technical_checks(self):
        self.response.status_code = 403
        with self.assertRaises(ReelBlocked) as blocked:
            self._preview(broken=True)
        self.assertEqual(blocked.exception.summary["attempts"]["assembly_attempts"], 1)
        self.assertEqual(blocked.exception.summary["stop_reason"], "technical")
        self.git.assert_not_called()

    def test_fewer_scenes_only_after_search_and_without_a_fixed_count(self):
        meta = self._preview(roles=("opening", "ending"), missing=True)["render_meta"]
        self.assertEqual(self.acquire.call_count, 3)
        self.assertEqual(self.build.call_args.args[0], ["opening", "ending"])
        self.assertEqual(self.build.call_args.kwargs["total_seconds"], 12)
        self.assertEqual(len(self.build.call_args.kwargs["edit_plan"]), 2)
        self.assertIn("2 из 3", preview.preview_notice(meta))
        self.assertEqual(len(meta["scenes"]), 2)

    def test_search_limit_preserves_explicit_count_and_minimum_two_clips(self):
        for prompt, roles in (("Море, 3 плана", ("opening", "ending")),
                              ("Море, три сцены", ("opening", "ending")),
                              ("Море", ("ending",))):
            with self.subTest(prompt=prompt), self.assertRaises(ReelBlocked) as blocked:
                self._preview(prompt=prompt, roles=roles, missing=True)
            self.assertEqual(blocked.exception.summary["attempts"]["search_rounds"], 3)
            self.assertEqual(blocked.exception.summary["stop_reason"], "search_limit")
            self.build.assert_not_called()
            self.router.session.post.assert_not_called()

    def test_approved_first_cut_needs_no_warning_or_second_call(self):
        meta = self._preview()["render_meta"]
        self.assertFalse(meta["manual_fallback"])
        self.assertEqual(preview.preview_notice(meta), "Черновик • художественная проверка вручную\n\n")
        self.acquire.assert_called_once()
        self.build.assert_called_once()
        self.router.session.post.assert_called_once()

    def test_failed_export_uses_the_next_reviewed_cut_without_new_search(self):
        self._story_results(0.8, 1.2)
        meta = self._preview(fail_first_export=True)["render_meta"]
        self.assertEqual(meta["selected_review"], 1)
        self.assertEqual(self.build.call_count, 2)
        self.assertEqual(self.acquire.call_count, 2)
        self.assertEqual(self.router.session.post.call_count, 2)
        self.assertEqual(self.build.call_args.args[0], list(ROLES))
        self.assertEqual(self.build.call_args.kwargs["locked_timeline"][1]["start"], 0)

    def test_technical_defect_still_blocks_a_fallback(self):
        self._story_results(1.0, 0.5)
        with self.assertRaisesRegex(ReelBlocked, "обработать видео") as blocked:
            self._preview(broken=True)
        self.git.assert_not_called()
        self.assertEqual(self.build.call_count, 2)
        self.assertEqual(blocked.exception.summary["attempts"]["assembly_attempts"], 2)

    @patch.dict(os.environ, GITHUB_ACTIONS="true", GITHUB_REF_NAME="main")
    def test_old_draft_reuses_cuts_and_reports_export_failure(self):
        clips = [StockCandidate("coverr", "video", "Sea", name, name, "Free", "Author",
                                origin_verified=True, duration=6, license_url="license", local_path=name, sha256=name)
                 for name in ("first", "last")]
        cuts = [{"start": 1, "duration": 4}, {"start": 0, "duration": 4}]
        parent = {"sources": [{"sha256": c.sha256} for c in clips],
                  "render_meta": {"duration": 8, "editorial_timeline": cuts}}
        revision = {"parent": parent, "title": "", "subtitle": "", "brand": "", "style": {}}
        build = Mock(side_effect=OSError("ffmpeg: internal details"))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            catalog = root / "catalog.json"
            catalog.write_text('{"entries":[]}', encoding="utf-8")
            with patch("reel_edits.restore", return_value=clips), patch.multiple(
                preview, REPORTS=root, CAT=catalog, git_run=Mock(), run_cli=Mock(), checkpoint=Mock(),
                source_view=Mock(), exact_hash=str, build_video_reel=build, text_gate_passed=Mock(return_value=True)
            ):
                with self.assertRaisesRegex(RuntimeError, "обработать видео") as raised:
                    preview.prepare_manual_preview(Mock(router=self.router), 2, "draft", "Доработка",
                                                   {"kind": "video", "_revision": revision}, "", Mock(), root)
        self.assertNotIn("ffmpeg", str(raised.exception))
        self.assertEqual(build.call_args.kwargs["locked_timeline"], cuts)
        self.router.session.post.assert_not_called()

    def test_compare_once_and_lock_the_exact_winning_cut(self):
        self.answers.update(alt_brief={"type": "choice", "choice": "match"},
                            alt_shot={"type": "score", "score": 2.8},
                            alt_story={"type": "score", "score": 2.6})
        self.answers["shot_2"]["score"] = .2
        sources = Mock()
        sources.clips.return_value = [(Path(role), 8) for role in ROLES]
        sources.timeline.return_value = [{"start": 0, "duration": 4} for _ in self.shots]
        sources.sample.return_value = self.strips[0], 120
        sources.replacement.return_value = {"start": 1.2, "duration": 4}
        choice = [Mock(local_path=r, sha256=r, scene_role=r) for r in ROLES]
        reserve = Mock(local_path="extra", sha256="extra", scene_role="bridging")
        cut = preview._review_cut(self.router, "Море", self.shots, 12, choice, reserve,
                                           sources, self.reviews)
        self.assertIs(cut.clips[1], reserve)
        self.assertEqual(cut.timeline[1]["start"], 1.2)
        self.assertEqual(self.reviews[-1]["ordered_sha256"], ["opening", "extra", "ending"])
        self.router.session.post.assert_called_once()
        self.assertEqual(sum(isinstance(v, dict) for v in self.router.session.post.call_args.kwargs["json"]["state"]), 4)

    def test_bad_alternative_cannot_replace_good_cut_or_bypass_story_check(self):
        self.answers.update(alt_brief={"type": "choice", "choice": "match"},
                            alt_shot={"type": "score", "score": 0.2},
                            alt_story={"type": "score", "score": 3.0})
        def compare():
            return review_sequence(self.router, "Море", self.shots, ["a", "b", "c"], self.reviews,
                                   self.strips, alternative=(1, "extra", self.strips[1]))
        self.assertFalse(compare()["comparison"]["selected"])
        self.assertEqual(self.reviews[-1]["ordered_sha256"], ["a", "b", "c"])
        self.answers["story"]["score"] = .1
        self.assertFalse(compare()["comparison"]["selected"])

    def test_refusal_missing_or_invalid_score_cannot_pass(self):
        for invalid in (None, {"type": "refusal"}, {"type": "score", "score": True},
                        {"type": "score", "score": float("nan")}, {"type": "score", "score": 4}):
            with self.subTest(invalid=invalid), self.assertRaises(ReviewUnavailable):
                self.answers["shot_1"] = invalid
                self.review()
        self.assertFalse(self.reviews)

    def test_budget_timeout_and_missing_usage(self):
        self.router.tracker.run_budget = 1
        with self.assertRaises(TokenBudgetExceeded):
            self.review()
        self.router.session.post.assert_not_called()
        self.router.tracker.run_budget = 8000
        self.payload.pop("usage")
        with self.assertRaises(ReviewUnavailable):
            self.review()
        self.router.session.post.side_effect = requests.Timeout("technical details")
        with self.assertRaises(ReviewUnavailable) as raised:
            self.review()
        self.assertNotIn("technical details", str(raised.exception))


class SampleShotTests(unittest.TestCase):
    @patch("media_pipeline.sample_reel_shot")
    def test_reuse_requires_identical_clip_and_cut_in_the_same_draft(self, sample):
        cache = ReelSourceCache()
        path = Path("same.mp4")
        cache.sample(path, 0, 3)
        cache.sample(path, 0, 3)
        cache.sample(path, 1, 3)
        ReelSourceCache().sample(path, 0, 3)
        self.assertEqual(sample.call_count, 3)

    def test_fast_scan_falls_back_if_cut_contains_black(self):
        with tempfile.TemporaryDirectory() as tmp:
            clip = Path(tmp) / "dark.mp4"
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=black:s=270x480:d=2:r=30",
                            "-f", "lavfi", "-i", "color=red:s=270x480:d=9:r=30",
                            "-filter_complex", "concat=n=2", str(clip)], check=True, timeout=15)
            cache = ReelSourceCache()
            rows = cache.timeline([(clip, 11), (clip, 11)], 8, None)
            self.assertEqual(sum(row["frames"] for row in rows), 240)
            self.assertTrue(all(row["start"] >= 2 for row in rows))
            self.assertTrue(rows[0]["source_black_intervals"])

    @patch("media_pipeline.subprocess.check_output", return_value=bytes(2304 * 20))
    def test_long_file_decodes_only_the_needed_range(self, _):
        cache = ReelSourceCache()
        cache.scan = Mock(return_value={"black_intervals": []})
        rows = cache.timeline([(Path("a"), 60), (Path("b"), 60)], 10, None)
        self.assertLess(sum(c.kwargs["duration"] for c in cache.scan.call_args_list), 14)
        for row in rows:
            left, right = row["source_clean_window"]
            self.assertGreaterEqual(row["start"], left)
            self.assertLessEqual(row["start"] + row["duration"], right)

    def test_strip_covers_only_the_selected_interval_in_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            clip = Path(tmp) / "colors.mp4"
            inputs = [arg for color in ("black", "red", "green", "blue", "white")
                      for arg in ("-f", "lavfi", "-i", f"color={color}:s=320x240:d=1:r=30")]
            subprocess.run(["ffmpeg", "-v", "error", *inputs, "-filter_complex", "concat=n=5",
                            str(clip)], check=True, timeout=15)
            strip, light = sample_reel_shot(clip, 1, 3)
        self.assertEqual(strip.size, (540, 320))
        for i in range(3):
            color = strip.getpixel((90 + 180 * i, 160))
            self.assertEqual(color.index(max(color)), i)
        self.assertTrue(20 < light < 100)
