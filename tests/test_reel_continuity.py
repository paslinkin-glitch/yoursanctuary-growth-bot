import unittest
from types import SimpleNamespace
from unittest.mock import Mock
from PIL import Image
from licensed_media import rank_video_candidates
from reel_review import evaluate
from reels_private_trial import related_plans


class ContinuityTests(unittest.TestCase):
    def compare(self, primary, alternate, active=True):
        router = Mock(check_object_continuity=active)
        rows = [dict(role=str(i), query=q, cue=q, exclude=[]) for i,q in enumerate(
            ["coffee beans","pour coffee into cup","steaming coffee cup"])]
        image = Image.new("RGB",(540,320))
        scores = dict.fromkeys(["plan","story","query_1","query_2","query_3","shot_1","shot_2",
                               "shot_3","alt_story","alt_shot"], 2.7)
        answers = {k:dict(type="score",score=v) for k,v in scores.items()}
        answers.update({k:dict(type="choice",choice=v) for k,v in dict(
            brief="match",outlier="none",alt_brief="match",palette="alternate",
            continuity=primary,alt_continuity=alternate).items()})
        response = router.session.post.return_value
        response.status_code = 200
        response.json.return_value = dict(answers=answers,usage=dict(input_tokens=1200))
        result = evaluate(router,"кофе",rows,[image]*3,1,(2,image))
        router.session.post.assert_called_once()
        self.assertEqual("continuity" in router.session.post.call_args.kwargs["json"]["questions"],active)
        return result

    def test_changed_mug_loses_despite_palette(self):
        self.assertFalse(self.compare("consistent","shot_3")["comparison"]["selected"])

    def test_spare_fixes_mug(self):
        r=self.compare("shot_3","consistent")
        self.assertTrue(r["comparison"]["selected"])
        self.assertEqual(r["rejected"],[])

    def test_both_incompatible(self):
        self.assertEqual(self.compare("shot_3","shot_3")["rejected"],[3])

    def test_invalid_answer(self):
        self.assertEqual(self.compare("bad",[])["continuity"],"unclear")

    def test_legacy(self):
        self.assertNotIn("continuity",self.compare("shot_3","shot_3",False))

    def test_nature_not_linked_by_background(self):
        self.assertFalse(related_plans([dict(query=q,fallback_query=q,subjects=[],context=[])
                                       for q in ["sea sunset","sea waves","sea foam"]]))

    def test_author_only_breaks_metadata_tie(self):
        def clip(author,title):
            return SimpleNamespace(author=author,title=title,description="",width=1080,height=1920,
                                   series_id="",provider="pexels")
        a,b,c=clip("a","steaming cup"),clip("b","steaming cup"),clip("b","cup")
        self.assertEqual(rank_video_candidates([a,c,b],"steaming cup",scene=True,
                                               preferred_author="b"),[b,a,c])
