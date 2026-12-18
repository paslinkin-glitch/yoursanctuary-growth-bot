import tempfile
import unittest
from pathlib import Path

import reel_calibration


class OwnerCalibrationTests(unittest.TestCase):
    def test_owner_rejection_318525818_is_loaded_and_injected(self):
        case = next(row for row in reel_calibration.load()["cases"] if row.get("task_id") == 318525818)
        self.assertEqual(case["owner_verdict"], "rejected")
        self.assertEqual(case["reviewer_scores"]["dramaturgy"], 9)
        block = reel_calibration.prompt_block("video")
        self.assertIn("318525818", block)
        self.assertIn("dramaturgy 9", block)
        self.assertIn("causality_links", block)
        self.assertEqual(reel_calibration.prompt_block("photo"), "")

    def test_montage_calibration_keeps_arc_requirement(self):
        block = reel_calibration.prompt_block("video", mode="montage")
        self.assertIn("не требуй буквального сюжета", block)
        self.assertIn("эмоциональную дугу", block)

    def test_missing_calibration_file_is_safe(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "missing.json"
            self.assertEqual(reel_calibration.prompt_block("video", path=path), "")
