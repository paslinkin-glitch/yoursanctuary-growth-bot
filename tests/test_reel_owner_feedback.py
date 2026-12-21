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

    def test_shared_conditions_are_literal_for_both_roles(self):
        bank=[{"search_shared_conditions":[["overcast","cloudy","cinematic"],["overcast","cloudy"],["unreal word"]]}]
        groups=trial.feedback_search_conditions(bank)
        self.assertEqual(groups,[["overcast","cloudy"]])
        for query,subjects in [("wind dry leaves path",["leaves"]),("wind bare branches",["branches"])]:
            scene={"setting":[],"context":["wind"],"subjects":subjects}
            words=trial.protect_query(query,scene,groups).split()
            self.assertIn("overcast",words)
            self.assertIn(subjects[0],words)
            self.assertNotIn("cinematic",words)
