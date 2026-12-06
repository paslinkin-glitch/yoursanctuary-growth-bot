import unittest
from unittest.mock import patch
from test_production_v2 import ProductionTests
from quality_gate_v2 import CRITERIA, review_gate

class QualityTests(unittest.TestCase):
    def test_review(self):
        technical = {"ok": True, "hashes": {"photo":"a","video":"b","copy":"c"}}
        review = {"reviewer":"test", "hashes":technical["hashes"], "inspected_actual_media":True, "rights_verified":True, "scores":dict.fromkeys(CRITERIA,8), "notes":dict.fromkeys(CRITERIA,"fixture")}
        self.assertTrue(review_gate(technical,review))
        review["scores"]["motion"]=7
        self.assertFalse(review_gate(technical,review))
        review["scores"]["motion"]=8
        review["hashes"]={}
        self.assertFalse(review_gate(technical,review))

if __name__ == "__main__":
    unittest.main()
