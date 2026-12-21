"""Calibration gate: a rendered cut cannot self-certify."""
import hashlib
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from PIL import Image

from reel_reference_gate import RUBRIC, review_export


class ExportGateTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.video = self.root / "reel.mp4"
        self.video.write_bytes(b"exact artifact")
        frame = self.root / "frame.jpg"
        Image.new("RGB", (180, 320), "#628384").save(frame)
        self.sample = patch("reel_reference_gate.video_frames", return_value=([frame] * 17, 8))
        self.addCleanup(self.sample.stop)
        self.sample.start()
        self.router = Mock()
        self.response = self.router.session.post.return_value
        self.response.status_code = 200
        self.answers = {name: {"type": "choice", "choice": "match"} for name in RUBRIC}
        self.response.json.return_value = {"usage": {"input_tokens": 100}, "answers": self.answers}

    def review(self):
        return review_export(self.video, self.root, self.router, "Две сестры. Без титров.")

    def test_independent_result_is_bound_to_final_file(self):
        result = self.review()
        self.assertEqual(result["status"], "match")
        self.assertEqual(result["sha256"], hashlib.sha256(self.video.read_bytes()).hexdigest())
        self.assertEqual(result["frames"], 17)
        self.router.session.post.assert_called_once()
        first = self.router.session.post.call_args.kwargs["json"]["state"][0]
        self.assertIn("Ты мог успеть", first)
        self.assertIn("Без титров.", first)
        self.router.tracker.record.assert_called_once()

    def test_bad_dramaturgy_blocks_release_even_if_everything_else_matches(self):
        self.answers["dramaturgy"]["choice"] = "mismatch"
        self.assertEqual(self.review()["status"], "draft")

    def test_unreadable_title_or_uncertain_continuity_blocks_release(self):
        for criterion in ("type", "continuity"):
            with self.subTest(criterion=criterion):
                self.answers[criterion]["choice"] = "unclear"
                self.assertEqual(self.review()["status"], "draft")
                self.answers[criterion]["choice"] = "match"

    def test_partial_result_is_unavailable_and_charged_tokens_are_counted(self):
        del self.answers["image"]
        self.assertEqual(self.review()["status"], "unavailable")
        self.router.tracker.record.assert_called_once()

    def test_change_after_sampling_never_certifies_different_bytes(self):
        data = self.response.json.return_value

        def tamper():
            self.video.write_bytes(b"new bytes")
            return data

        self.response.json.side_effect = tamper
        self.assertEqual(self.review()["status"], "unavailable")
