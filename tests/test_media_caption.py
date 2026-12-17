import unittest
from types import SimpleNamespace
from agent_runner import compact_media_caption,draft_copy,rewrite_copy
from qa_gate import deterministic_text_checks
class FakeRouter:
    has_text_model=True
    def __init__(self,text):self.text=text;self.calls=[]
    def complete(self,*args,**kwargs):
        self.calls.append((args,kwargs));return SimpleNamespace(text=self.text)
class MediaCaptionTests(unittest.TestCase):
    def test_805_symbols_keeps_finished_sentences(self):
        sentence="В зимнем лесу свет постепенно пробивается между деревьями. "
        text=(sentence*20).strip()
        result=compact_media_caption(text)
        self.assertTrue(text.startswith(result))
        self.assertTrue(result.endswith("."))
        self.assertLessEqual(len(result.encode("utf-16-le"))//2,450)
    def test_long_indivisible_sentence_must_still_fail(self):
        text="непрерывная фраза "*60
        self.assertEqual(compact_media_caption(text),text.strip())
        self.assertTrue(deterministic_text_checks(text,max_chars=600))
    def test_draft_and_rewrite_bound_the_exact_candidate(self):
        sample=("Тихий свет лежит на снегу. "*35).strip()
        router=FakeRouter(sample)
        route={"kind":"photo","complex":False,"concept":"Рассвет между заснеженными деревьями"}
        d=draft_copy("Зимнее утро",route,router)
        w=rewrite_copy("Зимнее утро",sample,"Лимит превышен","photo",router)
        self.assertLessEqual(len(d),450);self.assertLessEqual(len(w),450)
        self.assertEqual(router.calls[0][1]["max_tokens"],220)
        self.assertEqual(router.calls[1][1]["max_tokens"],180)
        self.assertNotIn("650 символов",router.calls[1][0][2])
    def test_astral_utf16_bound(self):
        char="𐐀"
        self.assertTrue(any("601" in x or "602" in x for x in deterministic_text_checks(char*301,max_chars=600)))
    def test_text_mode_unchanged(self):
        router=FakeRouter("Авторский текст. "*50)
        r=draft_copy("Подготовь пост",{"kind":"text","complex":False},router)
        self.assertEqual(r,router.text.strip())
        self.assertIsNone(router.calls[0][1]["max_tokens"])
if __name__=="__main__":unittest.main()
