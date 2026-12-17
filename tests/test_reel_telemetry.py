import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image, ImageDraw

from ai_client import TokenBudgetTracker
from cloud_visual_qa import (CloudVisualReviewer, MODEL, ReviewServiceUnavailable,
                             VideoReviewRejected, VideoTypographyRejected,
                             review_temporal_packet, validate_execution_review)
from media_pipeline import sharpness_metrics


class TelemetryTests(unittest.TestCase):
    def test_stage_and_attempt_are_kept_in_history(self):
        tracker = TokenBudgetTracker(run_budget=5000, daily_budget=5000)
        tracker.record({"total_tokens": 120}, model="test", provider="test",
                       role="qa_vision", stage="final_frames", attempt=2)
        summary = tracker.summary()
        self.assertEqual(summary["stage_totals"], {"final_frames": 120})
        self.assertEqual(summary["breakdown"][0]["stage"], "final_frames")
        self.assertEqual(summary["breakdown"][0]["attempt"], 2)

    def test_reserve_error_explains_the_missing_amount(self):
        from ai_client import TokenBudgetExceeded
        tracker = TokenBudgetTracker(run_budget=1000, daily_budget=5000)
        with self.assertRaises(TokenBudgetExceeded) as ctx:
            tracker.ensure_available(1200)
        self.assertIn("нужно ещё 1200", str(ctx.exception))


class SharpnessTests(unittest.TestCase):
    def test_hard_blur_is_lower_than_real_edges(self):
        uniform = Image.new("RGB", (360, 640), (120, 120, 120))
        checker = Image.new("RGB", (360, 640), (0, 0, 0))
        draw = ImageDraw.Draw(checker)
        for y in range(0, 640, 20):
            for x in range(0, 360, 20):
                if (x // 20 + y // 20) % 2:
                    draw.rectangle((x, y, x + 19, y + 19), fill=(255, 255, 255))
        self.assertGreater(sharpness_metrics(checker)["best_block_stddev"],
                           sharpness_metrics(uniform)["best_block_stddev"] * 5)


class IsolatedFrameCacheTests(unittest.TestCase):
    def test_second_process_reuses_isolated_frame_observation(self):
        import reel_control
        observation = "Виден конкретный предмет на светлом фоне."
        proof = {"reviewer_ref": "origin", "model": MODEL, "usage": {}}

        class Reviewer(CloudVisualReviewer):
            def __init__(self):
                super().__init__(Mock(), Mock())
                self.requests = 0

            def request(self, prompt, images):
                self.requests += 1
                if "Проверяется только изображение" in prompt:
                    return {"frames": [{"frame": 1, "status": "clear", "observation": observation}]}, proof
                return {"frames": [{"frame": 1, "status": "clear", "observation": observation}]}, proof

        with tempfile.TemporaryDirectory() as directory, patch.object(
                reel_control, "FRAME_INDEX", Path(directory)):
            first = Reviewer()
            first_result, _ = review_temporal_packet(first, "stable question", ["frame-a", "frame-b"],
                                                     label="group", cache_question="test-question")
            self.assertTrue(first_result["passed"])
            self.assertEqual(first.requests, 2)

            second = Reviewer()
            second_result, _ = review_temporal_packet(second, "stable question", ["frame-a", "frame-b"],
                                                      label="group", cache_question="test-question")
            self.assertTrue(second_result["passed"])
            # Group call still runs; the missing frame is served from the SHA cache.
            self.assertEqual(second.requests, 1)


class ExecutionValidationTests(unittest.TestCase):
    OBS = "Виден конкретный предмет на светлом фоне."

    def row(self, **changes):
        base = {
            "artifact_inspected": True, "passed": True, "critical_defects": 0, "issues": [],
            "plan_compliance": True, "plan_deviation": "", "text_visible": False,
            "visible_title": "", "visible_subtitle": "", "public_name": "",
            "public_name_visible": False, "forbidden_slogan_absent": True,
            "legacy_logo_absent": True, "brand_observation": self.OBS,
            "typography_execution": self.OBS, "execution_observation": self.OBS,
            "sequence_execution": self.OBS, "ending_execution": self.OBS,
            "color_execution": self.OBS, "realism_execution": self.OBS,
            "composition_execution": self.OBS, "focus_execution": self.OBS,
        }
        base.update(changes)
        return base

    def test_execution_review_cannot_add_a_second_art_verdict(self):
        row = self.row(artistic_scores={"meaning": 9})
        with self.assertRaises(ReviewServiceUnavailable):
            validate_execution_review(row, {}, "", "", "")

    def test_plan_deviation_and_critical_defect_block(self):
        with self.assertRaises(VideoReviewRejected):
            validate_execution_review(self.row(plan_compliance=False, plan_deviation="Пропущен финал"), {}, "", "", "")
        with self.assertRaises(VideoReviewRejected):
            validate_execution_review(self.row(critical_defects=1, issues=["Чужой логотип"]), {}, "", "", "")

    def test_title_mismatch_is_a_typography_defect(self):
        row = self.row(text_visible=True, visible_title="Другой текст")
        with self.assertRaises(VideoTypographyRejected):
            validate_execution_review(row, {}, "Первый свет", "", "")

    def test_valid_execution_review(self):
        self.assertEqual(validate_execution_review(self.row(), {}, "", "", "")[0]["passed"], True)
