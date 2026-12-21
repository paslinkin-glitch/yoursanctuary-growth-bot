import unittest
from reel_visual_requirements import ordered_requirements, preserve_ordered_requirements

class VisualRequirementsTests(unittest.TestCase):
    def test_rain_preserved_on_both_roles_after_broad_plan(self):
        route={"scenes":[dict(role="opening",query="window drops",exclude=[]),
                         dict(role="ending",query="water ripples circle",exclude=["rain"])]}
        out=preserve_ordered_requirements("Сначала дождь на стекле, затем капли дождя оставляют круги на воде.",route)
        a,b=out["scenes"]
        self.assertEqual(a["subjects"],["glass","window"])
        self.assertEqual(b["context"],["rain","raindrops"])
        self.assertTrue(b["query"].startswith("rain water"))
        self.assertNotIn("rain", b["exclude"])

    def test_does_not_require_rain_if_negated_or_only_mood_text(self):
        roles=["opening","ending"]
        self.assertEqual(ordered_requirements("Сначала окно без дождя, затем тишина у воды.",roles),{})
        self.assertEqual(ordered_requirements("Рилс о дожде и воде.",roles),{})
