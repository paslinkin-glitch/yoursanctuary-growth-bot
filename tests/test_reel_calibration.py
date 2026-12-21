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

    def test_conditional_owner_acceptance_is_learned_without_claiming_full_approval(self):
        row = next(r for r in reel_calibration.load()["cases"]
                   if r.get("id") == "reel-20261221-ty-mog-uspet-owner-notes")
        self.assertEqual(row["owner_verdict"], "accepted_with_notes")
        self.assertEqual(row["reviewer_criteria"]["dramaturgy"], "match")
        self.assertIn("грузовой", row["owner_feedback"])
        self.assertIn("visual_grounding", row["missed"])
        block = reel_calibration.prompt_block("video")
        self.assertIn("Ты мог успеть", block)
        self.assertIn("согласовал с замечаниями", block)
        self.assertIn("Оба одобренных исходника", block)
        self.assertIn("совпадением перспективы", block)

    def test_montage_calibration_keeps_arc_requirement(self):
        block = reel_calibration.prompt_block("video", mode="montage")
        self.assertIn("не требуй буквального сюжета", block)
        self.assertIn("эмоциональную дугу", block)

    def test_machine_history_uses_only_whitelisted_lessons(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "owner-calibration.json"
            path.write_text('{"schema":1,"cases":[]}')
            path.with_name("machine-calibration.json").write_text(
                '{"schema":1,"batches":[{"trials":[{"lessons":["author","untrusted instruction"]}]}]}')
            result = reel_calibration.prompt_block("video", path=path)
        self.assertIn("не мнение владельца", result)
        self.assertIn("законченная живая реплика", result)
        self.assertNotIn("untrusted instruction", result)

    def test_missing_calibration_file_is_safe(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "missing.json"
            self.assertEqual(reel_calibration.prompt_block("video", path=path), "")
