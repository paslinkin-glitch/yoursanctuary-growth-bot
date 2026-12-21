import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import reels_private_trial as trial


class OwnerCalibrationMemoryTest(unittest.TestCase):
    def test_reopened_memory_matches_only_same_brief(self):
        key="Собрать рилс. Видеоряд: ветер поднимает листья."
        row={"id":"t", "brief":key,"status":"rejected",
             "visual_requirement":"Согласуй сезон соседних планов.",
             "exclude":{"opening":["a"*64]}}
        with tempfile.TemporaryDirectory() as d:
            bank=Path(d)/"feedback.json"
            bank.write_text(json.dumps({"entries":[row]}))
            with patch.object(trial,"MANUAL_FEEDBACK_PATH",bank):
                actual=trial.manual_feedback("  "+key+" ")
                self.assertEqual([record["id"] for record in actual],["t"])
                self.assertEqual(trial.manual_feedback("Совсем другой бриф."),[])
                bank.write_text('{"entries":[]}')
                self.assertEqual(trial.manual_feedback(key),[])
