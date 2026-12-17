import copy
import tempfile
import unittest
from pathlib import Path
from PIL import Image
from cloud_visual_qa import WEIGHTS, weighted_review, review_photo, exact_hash

def valid(kind="photo"):
    scores={k:9 for k in WEIGHTS[kind]}
    scores["typography"]=None
    return {"artifact_inspected":True,"critical_defects":0,"passed":True,"issues":[],
            "artistic_scores":scores,"text_visible":False,
            "individual_observations":{k:"Concrete observation of the visible composition." for k in [*WEIGHTS[kind],"style"]}}

class VisualGateTests(unittest.TestCase):
    def test_pass(self):
        self.assertEqual(weighted_review(valid(),"photo"),9)
    def test_unknown_is_blocked(self):
        for edit in ({"artifact_inspected":False},{"critical_defects":1},{"passed":False},{"issues":["visible flaw"]},{"text_visible":None}):
            with self.subTest(edit=edit), self.assertRaises(RuntimeError):
                weighted_review({**valid(),**edit},"photo")
    def test_weighted_threshold(self):
        v=valid()
        v["artistic_scores"]["meaning"]=6
        with self.assertRaises(RuntimeError):weighted_review(v,"photo")
    def test_fatal_score_cannot_be_compensated(self):
        v=valid()
        v["artistic_scores"]={k:10 for k in WEIGHTS["photo"]}
        v["artistic_scores"]["typography"]=4
        v["text_visible"]=True
        with self.assertRaises(RuntimeError):weighted_review(v,"photo")
    def test_missing_observation(self):
        v=valid()
        del v["individual_observations"]["style"]
        with self.assertRaises(RuntimeError):weighted_review(v,"photo")
    def test_no_text_requires_null(self):
        v=valid()
        v["artistic_scores"]["typography"]=9
        with self.assertRaises(RuntimeError):weighted_review(v,"photo")
    def test_output_evidence_is_not_model_controlled(self):
        v=valid()
        v.update({"public_name_visible":False,"people_visible":False,"hands_visible":False,
                  "fingers_visible":False,"object_contact_visible":False,"forbidden_slogan_absent":True,
                  "legacy_logo_absent":True,"anatomy_observation":"No person visible in the frame.",
                  "brand_observation":"No lettering or mark in the frame.","story_key":"A quiet abstract scene",
                  "scene_key":"An entirely red rectangular scene","reviewed_sha256":"bad","reviewer_ref":"fake"})
        class Reviewer:
            def request(self,prompt,images):
                assert len(images)==1
                if "artistic_scores" in prompt:
                    return v,{"reviewer_ref":"confirmed","model":"test","usage":{}}
                return {"inspected":True,"passed":True,"critical_defects":0,"issues":[],"observation":"Visible red surface with no mark or person."},{"reviewer_ref":"detail-confirmed","model":"test","usage":{}}
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"fixture.jpg"
            Image.new("RGB",(1080,1350),"red").save(p)
            result=review_photo(p,Reviewer(),"test","","","")
            self.assertEqual(result["reviewed_sha256"],exact_hash(p))
            self.assertEqual(result["reviewer_ref"],"confirmed")
            self.assertEqual(len(result["detail_inspections"]),5)
            self.assertTrue(all(x["reviewer_ref"]=="detail-confirmed" for x in result["detail_inspections"]))
    def test_catalog_collision_blocks_before_detail_requests(self):
        v=valid()
        v.update({"story_key":"Winter Bench","scene_key":"Quiet Snow"})
        class Reviewer:
            def __init__(self):self.calls=0
            def request(self,prompt,images):
                self.calls+=1
                return v,{"reviewer_ref":"confirmed","model":"test","usage":{}}
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"fixture.jpg";Image.new("RGB",(1080,1350),"red").save(p)
            reviewer=Reviewer()
            with self.assertRaisesRegex(RuntimeError,"Повтор ранее принятого"):
                review_photo(p,reviewer,"test","","","",accepted_catalog=[{"id":"prior","story_key":"winter-bench","scene_key":"other"}])
            self.assertEqual(reviewer.calls,1)
    def test_expected_title_must_be_read_on_mobile(self):
        v=valid()
        v["text_visible"]=True;v["artistic_scores"]["typography"]=9
        v.update(public_name_visible=False,people_visible=False,hands_visible=False,fingers_visible=False,object_contact_visible=False,
                 forbidden_slogan_absent=True,legacy_logo_absent=True,anatomy_observation="No person visible in the natural image.",
                 brand_observation="Title readable with no external logo.",story_key="A quiet abstract winter scene",scene_key="An entirely blue snow field")
        class Reviewer:
            def __init__(self,title):self.title=title
            def request(self,prompt,images):
                if "artistic_scores" in prompt:return v,{"reviewer_ref":"art","model":"test"}
                return {"inspected":True,"passed":True,"critical_defects":0,"issues":[],"observation":"Clearly visible lettering and quiet natural background.","visible_title":self.title,"title_readable":True},{"reviewer_ref":"detail","model":"test"}
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"fixture.jpg";Image.new("RGB",(1080,1350),"blue").save(p)
            with self.assertRaisesRegex(RuntimeError,"Авторский титр не прочитан"):
                review_photo(p,Reviewer("Другой текст"),"test","","","",title_expected=True,expected_title="Первый свет")
            result=review_photo(p,Reviewer("Первый свет"),"test","","","",title_expected=True,expected_title="Первый свет")
            self.assertTrue(result["mobile_title_matches"])
    def test_crops_have_explicit_real_edges_and_real_defect_still_fails(self):
        v=valid();v.update(public_name_visible=False,people_visible=False,hands_visible=False,fingers_visible=False,object_contact_visible=False,forbidden_slogan_absent=True,legacy_logo_absent=True,anatomy_observation="Concrete observation of no person in the scene.",brand_observation="Concrete observation of no text in the scene.",story_key="Different visible scene",scene_key="Different composition")
        class Reviewer:
            def __init__(self):self.prompts=[]
            def request(self,prompt,images):
                self.prompts.append(prompt)
                if "artistic_scores" in prompt:return v,{"reviewer_ref":"fixture","model":"test"}
                if "нижний правый" in prompt:
                    return {"inspected":True,"passed":False,"critical_defects":1,"issues":["Брак у реального правого края"],"observation":"Concrete fixture observation of actual edge."},{"reviewer_ref":"fixture","model":"test"}
                return {"inspected":True,"passed":True,"critical_defects":0,"issues":[],"observation":"Concrete fixture inspection of a visible region."},{"reviewer_ref":"fixture","model":"test"}
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"fixture.png";Image.new("RGB",(1080,1350),"green").save(p);r=Reviewer()
            with self.assertRaisesRegex(RuntimeError,"реального правого края"):review_photo(p,r,"test","","","")
            self.assertIn("Только нижний и правый края",r.prompts[-1]);self.assertIn("искусственная граница",r.prompts[-1])
if __name__=="__main__":unittest.main()
