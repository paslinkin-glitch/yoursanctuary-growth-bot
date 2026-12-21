import unittest
from reels_private_trial import protect_query, shared_settings
from reel_scenario import scene_search


class Conditions(unittest.TestCase):
    def setUp(self):
        self.scene = dict(query="waves breaking on shore", fallback_query="waves beach",
                          role="opening", subjects=["waves"], context=["shore"], setting=[])

    def test_every_round(self):
        self.scene["setting"] = ["overcast", "cloudy"]
        seen = set()
        for i in range(3):
            raw = scene_search([self.scene],i,[],seen)[0][0]
            q = protect_query(raw,self.scene,[])
            self.assertIn("overcast",q.split())
            seen.add(q)

    def test_omitted_by_planner(self):
        groups = shared_settings("Только море и берег на закате, без людей и телефона в кадре. В титрах утро.")
        for q in ("waves crashing on shore","waves beach","sunlight reflecting on sea","sunlight ocean",
                  "sunlight sea","sand on shore","sand beach shore","sea view","ocean view shore","sea shore"):
            self.assertEqual(protect_query(q,self.scene,groups)," ".join(w for w in q.split() if w!="on")+" sunset")

    def test_synonyms(self):
        self.scene["setting"] = ["dusk","sunset"]
        self.assertEqual(protect_query("waves sunset",self.scene,shared_settings("на закате")), "waves sunset")

    def test_change_or_negation(self):
        for prompt in ("Без тумана", "Сначала утро, затем закат", "Море", "После дождя", "Титр «Утро»"):
            self.assertEqual(shared_settings(prompt),[])
        self.assertEqual(protect_query("waves shore",self.scene,[]),"waves shore")

    def test_long_replacement(self):
        q = protect_query("waves breaking on the shore white rocky beach", self.scene,
                          shared_settings("зимнее утро в тумане"))
        self.assertLessEqual(len(q.split()),5)
        self.assertTrue({"winter","morning","waves","breaking","shore"} <= set(q.split()))

    def test_provider_boundary(self):
        import os
        from unittest.mock import patch
        import test_private_trial
        case = test_private_trial.TrialTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        def choose(pools, *args):
            return [g[0] for g in pools], [[] for g in pools]
        with patch.dict(os.environ, REELS_BRIEF="Море на закате", REELS_COLLECTION="1"), \
                patch("reel_collection.shortlist",side_effect=choose):
            case.run_trial(case.verdict([2],"conflict"),case.verdict())
        calls = case.acquire_verified.call_args_list
        self.assertGreater(len(calls),9)
        for call in calls:
            query = call.args[1][0]
            self.assertIn("sunset", query.split())
            self.assertIn(query,call.kwargs["scenes"])

    def test_style_is_not_a_stock_requirement(self):
        from reels_private_trial import stock_scene
        scene = dict(self.scene,subjects=["glass"],context=["diffused"],setting=["light","soft"])
        self.assertEqual(protect_query("diffused light through wet glass",scene,[]),"wet glass")
        self.assertEqual(stock_scene(scene)["setting"],[])
        self.assertEqual(stock_scene(scene)["context"],[])
        self.assertEqual(scene["setting"],["light","soft"])

    def test_simple_action_and_time(self):
        scene = dict(self.scene,subjects=["train"],context=["arriving"])
        self.assertEqual(protect_query("cinematic train arriving at station",scene,[["sunset"]]),
                         "train arriving station sunset")

    def test_plan_before_search(self):
        from reels_private_trial import literal_plan
        raw = dict(self.scene,cue="Атмосферное море на закате",subjects=["sea"],
                   query="atmospheric sea sunset",fallback_query="sea sunset",context=[])
        plan = literal_plan(dict(scenes=[raw],concept="Настроение"))
        self.assertEqual(plan["concept"],"море на закате")
        self.assertEqual(plan["stock_queries"],["sea sunset"])
        self.assertEqual(raw["cue"],"Атмосферное море на закате")

    def test_light_and_visible_details(self):
        from reels_private_trial import literal_text
        self.assertEqual(literal_text("Рассеянный свет из окна"),"свет из окна")
        self.assertEqual(literal_text("мокрое стекло, мягкий свет, без людей"),"мокрое стекло, свет, без людей")
        self.assertEqual(literal_text("мягкий плед, 3 плана, без титров"),"мягкий плед, 3 плана, без титров")

    def test_plain_light_keeps_object(self):
        scene = dict(self.scene,subjects=["window"],context=[])
        self.assertEqual(protect_query("diffused window light",scene,[]),"window light")
