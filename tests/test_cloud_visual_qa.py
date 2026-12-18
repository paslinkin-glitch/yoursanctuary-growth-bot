import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from PIL import Image
from cloud_visual_qa import WEIGHTS, weighted_review, review_photo, exact_hash, review_temporal_packet, ReviewServiceUnavailable, VideoReviewRejected

def valid(kind="photo"):
    scores={k:9 for k in WEIGHTS[kind]}
    scores["typography"]=None
    return {"design_verdict":"pass","artifact_inspected":True,"critical_defects":0,"passed":True,"issues":[],
            "artistic_scores":scores,"text_visible":False,
            "individual_observations":{k:"Concrete observation of the visible composition." for k in [*WEIGHTS[kind],"style"]}}

class VisualGateTests(unittest.TestCase):
    def test_pass(self):
        self.assertEqual(weighted_review(valid(),"photo"),9)
    def test_design_required_despite_perfect_score(self):
        for kind in ("photo","video"):
            for verdict in ("fail","unknown",None,True):
                review=valid(kind)
                review["artistic_scores"]={k:10 if k!="typography" else None for k in WEIGHTS[kind]}
                review["design_verdict"]=verdict
                with self.assertRaises(RuntimeError):
                    weighted_review(review,kind)

    def test_unknown_is_blocked(self):
        for edit in ({"artifact_inspected":False},{"critical_defects":1},{"passed":False},{"issues":["visible flaw"]},{"text_visible":None}):
            with self.subTest(edit=edit), self.assertRaises(RuntimeError):
                weighted_review({**valid(),**edit},"photo")
    def test_weighted_threshold(self):
        v=valid()
        v["artistic_scores"]["meaning"]=6
        with patch("cloud_visual_qa.has_owner_reference",return_value=False):
            self.assertAlmostEqual(weighted_review(v,"photo"),690/85)
        with patch("cloud_visual_qa.has_owner_reference",return_value=True):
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
class TemporalPacketTests(unittest.TestCase):
    @staticmethod
    def row(i,status="clear",observation="Виден конкретный предмет на светлом фоне."):
        return {"frame":i,"status":status,"observation":observation}

    class Reviewer:
        def __init__(self,*responses):
            self.responses=iter(responses);self.calls=[]
        def request(self,prompt,images):
            self.calls.append((prompt,list(images)))
            return next(self.responses),{"reviewer_ref":"test-fixture"}

    def test_complete_ordered_evidence(self):
        r=self.Reviewer({"frames":[self.row(i) for i in (3,1,2)]})
        result,proof=review_temporal_packet(r,"check",["a","b","c"],label="group")
        self.assertEqual(result["inspected_frames"],3)
        self.assertTrue(result["passed"])
        self.assertEqual([x["frame"] for x in result["frames"]],[1,2,3])
        self.assertEqual(len(proof["packet_sha256"]),64)
        self.assertIn("1, 2, 3",r.calls[0][0])

    def test_retry_only_missing_frame_and_targeted_diagnostic(self):
        r=self.Reviewer({"frames":[self.row(1)]},{"frames":[self.row(1)]})
        with self.assertLogs("cloud_visual_qa","WARNING") as log:
            result,proof=review_temporal_packet(r,"check",["a","b"],label="group")
        self.assertTrue(result["passed"])
        self.assertEqual(proof["packet_attempt"],2)
        self.assertEqual(r.calls[1][1],["b"])
        self.assertEqual([r["frame"] for r in result["frames"]],[1,2])
        self.assertIn("frame_coverage_incomplete",r.calls[1][0])
        self.assertIn("frame_coverage_incomplete",log.output[0])

    def test_malformed_unknown_and_contradictory_evidence_fail_closed(self):
        cases=[
          {"inspected_frames":2,"passed":True,"issues":[],"observation":"Generic observation"},
          {"frames":[self.row(1),self.row(1)]},
          {"frames":[self.row(1),self.row(2,"unknown")]},
          {"frames":[self.row(1),self.row(2,observation="")]},
          {"frames":[self.row(1),self.row(3)]},
          {"frames":[self.row(True),self.row(2)]},
          {"frames":[self.row(1),self.row(2)],"passed":False},
        ]
        for case in cases:
            with self.subTest(case=case),self.assertLogs("cloud_visual_qa","WARNING"):
                r=self.Reviewer(case,case)
                with self.assertRaises(ReviewServiceUnavailable):
                    review_temporal_packet(r,"check",["a","b"],label="group")
                self.assertEqual(len(r.calls),2)

    def test_video_artistic_threshold(self):
        v=valid("video");v["text_visible"]=True;v["artistic_scores"]["typography"]=9
        self.assertEqual(weighted_review(v,"video"),9)
        v["artistic_scores"]["meaning"]=5
        self.assertAlmostEqual(weighted_review(v,"video"),8.2)
        v["artistic_scores"]={k:8 for k in WEIGHTS["video"]}
        self.assertEqual(weighted_review(v,"video"),8)
        v["artistic_scores"]["ending"]=7
        with patch("cloud_visual_qa.has_owner_reference",return_value=False):
            self.assertGreater(weighted_review(v,"video"),0)
        with patch("cloud_visual_qa.has_owner_reference",return_value=True):
            with self.assertRaisesRegex(RuntimeError,"ниже 8,0"):
                weighted_review(v,"video")
        v["artistic_scores"]["meaning"]=10;v["artistic_scores"]["ending"]=4
        with self.assertRaisesRegex(RuntimeError,"не прошёл"):
            weighted_review(v,"video")

    def test_actual_defect_cannot_be_overridden(self):
        r=self.Reviewer({"frames":[self.row(1),self.row(2,"defect","Виден чужой логотип в углу кадра.")]})
        with self.assertRaises(VideoReviewRejected):
            review_temporal_packet(r,"check",["a","b"],label="group")
        self.assertEqual(len(r.calls),1)

    def test_black_disagreement_requires_new_independent_answer(self):
        bad={"frames":[self.row(1,"defect","Полностью черный кадр без деталей.")]}
        r=self.Reviewer(bad,bad)
        with self.assertRaises(VideoReviewRejected):
            review_temporal_packet(r,"check",["a"],label="group",continuity={"black_intervals":[]})
        self.assertEqual(len(r.calls),2)



class FinalReviewTests(unittest.TestCase):
    def test_missing_reading_retries_once_but_a_typo_is_not_retried(self):
        from unittest.mock import Mock
        from cloud_visual_qa import final_reel_review, VideoTypographyRejected
        r=valid("video")
        r.update(text_visible=True,public_name_visible=False,forbidden_slogan_absent=True,legacy_logo_absent=True,
                 story_key="An open skylight",scene_key="A bird behind a tree",brand_observation="No brand visible",
                 anatomy_observation="There are no people")
        r["artistic_scores"]["typography"]=9
        reviewer=Mock()
        reviewer.request.side_effect=[(r,{}),({**r,"visible_title":"Первый свет"},{})]
        args=(reviewer,"prompt",["overview","mobile"],"Первый свет","","")
        self.assertEqual(final_reel_review(*args)[2],9)
        self.assertEqual(reviewer.request.call_count,2)
        reviewer.request=Mock(return_value=({**r,"visible_title":"Первый след"},{}))
        with self.assertRaises(VideoTypographyRejected):final_reel_review(*args)
        reviewer.request.assert_called_once()

    def test_low_score_is_not_a_service_failure(self):
        from cloud_visual_qa import validate_reel_review
        r=valid("video")
        r["artistic_scores"]["ending"]=4
        with self.assertRaises(VideoReviewRejected) as ctx:
            validate_reel_review(r,{"reviewer_ref":"fixture"},"","","",stage="plan_art")
        exc=ctx.exception
        self.assertIs(exc.review,r)
        self.assertEqual(exc.evidence,{"reviewer_ref":"fixture"})
        self.assertEqual(exc.low,["ending"])
        self.assertEqual(exc.stage,"plan_art")
        self.assertEqual(exc.scope,"plan_art")

    def test_unchanged_details_only(self):
        from unittest.mock import Mock
        r=valid()
        r.update(public_name_visible=False,people_visible=False,hands_visible=False,fingers_visible=False,
                 object_contact_visible=False,forbidden_slogan_absent=True,legacy_logo_absent=True,
                 anatomy_observation="No human figures visible",brand_observation="No brand visible",
                 story_key="The first soft light",scene_key="An open window at dawn")
        def answer(prompt,images):
            if "artistic_scores" in prompt:return r,{"reviewer_ref":"test"}
            return dict(inspected=True,passed=True,issues=[],critical_defects=0,
                        observation="A clear surface without any marks."),{"reviewer_ref":"test"}
        reviewer=Mock(photo_details={})
        reviewer.request.side_effect=answer
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"plate.png"
            Image.new("RGB",(1080,1350),"green").save(p)
            for _ in range(2):review_photo(p,reviewer,"test","","","")
            self.assertEqual(reviewer.request.call_count,8)
            Image.new("RGB",(1080,1350),"blue").save(p)
            review_photo(p,reviewer,"test","","","")
            self.assertEqual(reviewer.request.call_count,14)

if __name__=="__main__":unittest.main()
