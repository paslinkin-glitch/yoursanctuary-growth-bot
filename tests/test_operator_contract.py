import unittest
from types import SimpleNamespace
from operator_contract import load_contract, media_blocker, text_gate_passed

class OperatorContractTest(unittest.TestCase):
    def test_original_instructions_loaded(self):
        contract = load_contract()
        self.assertIn("Публичное название только", contract.prompt("base", "3"))
        self.assertIn("8,5", contract.sections["6.1"])
        self.assertEqual(len(contract.sha256), 64)

    def test_text_gate_requires_actual_review(self):
        for review in ({}, {"status": "error"}, {"status": "skipped"}, {"status": "pass", "issues": ["bad"]}):
            with self.subTest(review=review):
                self.assertFalse(text_gate_passed(SimpleNamespace(passed=True, checks={"ai_qa": review})))
        self.assertTrue(text_gate_passed(SimpleNamespace(passed=True, checks={"ai_qa": {"status": "pass", "issues": []}})))

    def test_missing_visual_review_blocks_delivery(self):
        self.assertIn("не видит медиа", media_blocker(SimpleNamespace(has_vision_model=False)))
        self.assertIn("не поддерживает полный", media_blocker(SimpleNamespace(has_vision_model=True)))

if __name__ == "__main__":
    unittest.main()
