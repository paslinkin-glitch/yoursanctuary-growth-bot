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
from reel_review import (ENDPOINT, MODEL, ChangeShots, ReviewUnavailable, rejected_shots,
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
        self.payload = {"answers": self.answers, "usage": {"input_tokens": 2050, "cost": 0.000205}}
        self.response = self.router.session.post.return_value
        self.response.status_code = 200
        self.response.json.return_value = self.payload
        self.reviews = []

    def review(self):
        review_sequence(self.router, "Море", self.shots, ["a", "b", "c"], self.reviews, self.strips)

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
        with self.assertRaises(ChangeShots) as raised:
            self.review()
        self.assertEqual(raised.exception.indexes, [1])
        self.assertFalse(raised.exception.replan)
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
        with self.assertRaises(ChangeShots) as error:
            self.review()
        self.assertEqual(error.exception.indexes, [2])
        self.assertFalse(error.exception.replan)

    def test_repair_preserves_unaffected_scenes_and_title(self):
        route = {"scenes": self.shots, "visual_title": "Тишина"}
        revised = [dict(s, query=f'{s["query"]} beach') for s in self.shots]
        with patch("reel_review.plan_reel", return_value={"scenes": revised}):
            repair_plan(self.router, "Море", route, {"bridging"})
        self.assertEqual(route["stock_queries"], ["sea waves", "sea foam beach", "sea horizon"])
        self.assertEqual(route["visual_title"], "Тишина")

    @patch.dict(os.environ, GITHUB_ACTIONS="true", GITHUB_REF_NAME="main")
    def test_second_rejection_stops_before_encoding_or_saving(self):
        self.answers["shot_2"]["score"] = 0.1

        def clip(role, name):
            return StockCandidate("coverr", "video", "Sea", name, name, "Free", "Author",
                                  duration=8, origin_verified=True, license_url="license",
                                  scene_role=role, local_path=name, sha256=name)

        first = [clip(role, role) for role in ROLES]
        acquire = Mock(side_effect=[(first, []), ([clip("bridging", "replacement")], [])])
        sources = Mock()
        sources.probe.return_value = {"width": 1080, "height": 1920, "duration": 8}
        sources.clips.side_effect = lambda paths: [(Path(p), 8) for p in paths]
        sources.timeline.side_effect = lambda *args: [{"start": 0, "duration": 4} for _ in self.shots]
        sources.sample.return_value = self.strips[0], 120
        build = Mock()

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            catalog = root / "catalog.json"
            catalog.write_text('{"entries":[]}', encoding="utf-8")
            git = Mock()
            legacy_sheet = Mock()
            with patch.multiple(preview, REPORTS=root, CAT=catalog, git_run=git, run_cli=Mock(),
                                checkpoint=Mock(), source_view=legacy_sheet, acquire_verified=acquire,
                                exact_hash=str, build_video_reel=build, ReelSourceCache=Mock(return_value=sources),
                                text_gate_passed=Mock(return_value=True),
                                resolve_video_typography=Mock(return_value=("", "", {"required": False}))):
                with self.assertRaisesRegex(RuntimeError, "связный видеоряд"):
                    preview.prepare_manual_preview(Mock(router=self.router), 1, "draft", "Море",
                                                   {"kind": "video", "scenes": self.shots}, "", Mock(), root)
            git.assert_not_called()
            legacy_sheet.assert_not_called()
            self.assertEqual(sources.probe.call_count, 4)
        build.assert_not_called()
        self.assertEqual([call.args[0] for call in sources.clips.call_args_list],
                         [list(ROLES), ["opening", "replacement", "ending"]])
        self.assertFalse(acquire.call_args_list[0].kwargs["compare"])
        self.assertTrue(acquire.call_args.kwargs["compare"])
        self.assertEqual(acquire.call_args.args[1], ["ocean foam"])
        self.assertEqual(self.router.session.post.call_count, 2)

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
        self.answers.update(alt_shot={"type": "score", "score": 2.8},
                            alt_story={"type": "score", "score": 2.6})
        self.answers["shot_2"]["score"] = .2
        sources = Mock()
        sources.clips.return_value = [(Path(role), 8) for role in ROLES]
        sources.timeline.return_value = [{"start": 0, "duration": 4} for _ in self.shots]
        sources.sample.return_value = self.strips[0], 120
        sources.replacement.return_value = {"start": 1.2, "duration": 4}
        choice = [Mock(local_path=r, sha256=r, scene_role=r) for r in ROLES]
        reserve = Mock(local_path="extra", sha256="extra", scene_role="bridging")
        chosen, cuts = preview._review_cut(self.router, "Море", self.shots, 12, choice, reserve,
                                           sources, self.reviews)
        self.assertIs(chosen[1], reserve)
        self.assertEqual(cuts[1]["start"], 1.2)
        self.assertEqual(self.reviews[-1]["ordered_sha256"], ["opening", "extra", "ending"])
        self.router.session.post.assert_called_once()
        self.assertEqual(sum(isinstance(v, dict) for v in self.router.session.post.call_args.kwargs["json"]["state"]), 4)

    def test_bad_alternative_cannot_replace_good_cut_or_bypass_story_check(self):
        self.answers.update(alt_shot={"type": "score", "score": 0.2},
                            alt_story={"type": "score", "score": 3.0})
        def compare():
            return review_sequence(self.router, "Море", self.shots, ["a", "b", "c"], self.reviews,
                                   self.strips, alternative=(1, "extra", self.strips[1]))
        self.assertFalse(compare())
        self.assertEqual(self.reviews[-1]["ordered_sha256"], ["a", "b", "c"])
        self.answers["story"]["score"] = .1
        with self.assertRaises(ChangeShots):
            compare()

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
