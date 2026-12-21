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

    def test_wind_search_fallback_keeps_action_and_shared_concrete_conditions(self):
        groups=trial.feedback_search_conditions([{"search_shared_conditions":[["overcast","cloudy"],["autumn","fall"]]}])
        for original, fallback, subjects, context, action in [
            ("leaves blowing path","leaves path",["leaves"],["path"],"blowing"),
            ("bare branches swaying","branches wind",["branches"],["wind"],"swaying")
        ]:
            scene={"setting":[],"context":context,"subjects":subjects}
            query=trial.protect_query(trial.preserve_action(original,fallback),scene,groups).split()
            self.assertEqual(set(query),{subjects[0], context[0], action, "overcast", "autumn"})

    def test_season_prompt_compares_leaf_canopy_not_just_leaves_on_ground(self):
        from reel_review import _season_questions
        payload={"questions":{}}
        _season_questions(payload,2,(0,None))
        for key in ("season_continuity","alt_season_continuity"):
            instr=payload["questions"][key]["instructions"]
            self.assertIn("сухие листья на земле не отменяют зелёную крону",instr.lower())
            self.assertIn("зелёный полог и голый полог",instr.lower())

    def test_role_requirements_survive_fallback_truncation(self):
        data=[{"search_role_conditions":{"opening":[["wet"],["pavement","asphalt"]],"ending":[["reflection"]]}}]
        shared=[["night","nighttime"]]
        for role,query,subjects,context,expected in [
            ("opening","lamp shining sidewalk bokeh",["lamp"],["sidewalk"],{"lamp","shining","night","wet","pavement"}),
            ("ending","falling raindrops puddle",["raindrops"],["puddle"],{"raindrops","falling","night","reflection","puddle"})
        ]:
            groups=trial.feedback_role_conditions(data,role)
            scene={"setting":[],"context":context,"subjects":subjects}
            result=trial.protect_query(query,scene,shared,role_groups=groups)
            self.assertEqual(set(result.split()),expected)
        self.assertEqual(trial.feedback_role_conditions(data,"unrelated"),[])

    def test_fourth_role_condition_retains_material_on_fallback(self):
        data=[{"search_role_conditions":{"opening":[["tea"],["white"],["cup","mug"]]}},
              {"search_role_conditions":{"opening":[["ceramic","porcelain"]]},
               "search_role_exclusions":{"opening":["espresso","glass cup","invalid !"]}}]
        scene={"setting":[],"context":["teapot"],"subjects":["tea","cup"]}
        groups=trial.feedback_role_conditions(data,"opening")
        q=trial.protect_query("tea pouring cup teapot",scene,[],role_groups=groups)
        self.assertTrue({"tea","pouring","cup","white","ceramic"}.issubset(q.split()))
        self.assertEqual(trial.feedback_role_exclusions(data,"opening"),["espresso","glass cup"])
        self.assertEqual(trial.feedback_role_exclusions(data,"ending"),[])

    def test_required_identity_is_fail_closed_for_primary_and_replacement(self):
        from reel_review import _continuity_questions, _continuity
        payload={"questions":{}}
        _continuity_questions(payload,2,(1,None),required_object="белая керамическая чашка")
        for key in ("continuity","alt_continuity"):
            rule=payload["questions"][key]
            self.assertIn("белая керамическая чашка",rule["instructions"])
            self.assertNotIn("не требуется",rule["criteria"]["consistent"])
            self.assertIn("shot_1",rule["criteria"])
            for answer, expected in [(None,[1,2]),("unclear",[1,2]),("shot_2",[2]),("consistent",[])]:
                review={"rejected":[]}
                answers={} if answer is None else {key:{"type":"choice","choice":answer}}
                _continuity(review,answers,payload["questions"],key,require_match=True,count=2)
                self.assertEqual(review["rejected"],expected)
        loose={"questions":{}}
        _continuity_questions(loose,2,None)
        review={"rejected":[]}
        _continuity(review,{},loose["questions"],"continuity")
        self.assertEqual(review["rejected"],[])
