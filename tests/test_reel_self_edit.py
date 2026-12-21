import json
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from reel_self_edit import self_edit, variants

def result(data):
    return SimpleNamespace(text=json.dumps(data,ensure_ascii=False))

class SelfEditTests(unittest.TestCase):
    def test_repairs_after_editor_rejects_first_draft(self):
        first = [["Как ты?"],["Я думаю о погоде."]]
        good = [["Мне зайти?"],["Только не спрашивай зачем."]]
        router = Mock()
        router.vision_check.side_effect = [
            result({"variants":[{"lines":first}]}),
            result({"choice":-1,"natural":True,"grounded":True,"turn":False,"reason":"Нет бытового поворота."}),
            result({"variants":[{"lines":first},{"lines":good}]}),
            result({"choice":0,"natural":True,"grounded":True,"turn":True,"reason":"Есть ответ и поворот."}),
        ]
        rows, proof = self_edit(router,"Бриф",2,[])
        self.assertEqual(rows,good)
        self.assertEqual(proof["attempt"],2)
        self.assertEqual(router.vision_check.call_count,4)

    def test_requires_cyrillic_count_and_no_speaker_label(self):
        wrong = [[["Он: Привет"],["Да."]],[["Hi"],["Да."]],[["Да."]],[["Да."],["Да."]]]
        self.assertEqual(variants({"variants":[{"lines":x} for x in wrong]},2),[])

    def test_failed_review_never_delivers_bad_lines(self):
        router = Mock()
        router.vision_check.return_value = result({"variants":[]})
        with self.assertRaisesRegex(RuntimeError,"исчерпана"):
            self_edit(router,"Бриф",2,[])
        self.assertEqual(router.vision_check.call_count,2)
