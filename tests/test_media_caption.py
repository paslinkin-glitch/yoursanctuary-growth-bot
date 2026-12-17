import unittest,json
from types import SimpleNamespace
from agent_runner import compact_media_caption,draft_copy,rewrite_copy
from qa_gate import deterministic_text_checks,audit_text,media_caption_policy,caption_scope_valid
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
    def test_ad_caption_scope_isolated_and_cta_concrete(self):
        prompt="Подготовь рекламное изображение согласно манифесту"
        policy=media_caption_policy(prompt,"photo")
        self.assertEqual(policy["cta"],"official_site")
        self.assertNotEqual(media_caption_policy("Фото зимнего утра","photo")["cta"],"official_site")
        self.assertNotEqual(media_caption_policy("Рекламное фото без ссылок","photo")["cta"],"official_site")
        class QA:
            has_text_model=True
            def __init__(self):self.calls=[]
            def complete(self,*args,**kwargs):
                self.calls.append(args)
                if len(self.calls)==1:
                    data={"review_scope":"media_caption","passed":False,"score":5,"issues":["Сам рекламный визуал не представлен."],"fix_hint":"представить картинку"}
                else:
                    data={"review_scope":"media_caption","passed":True,"score":9,"issues":[],"fix_hint":""}
                return SimpleNamespace(text=json.dumps(data,ensure_ascii=False),usage=SimpleNamespace(model="mock",provider="mock",total_tokens=1))
        router=QA()
        failed=audit_text(prompt,"Откройте новое пространство.",router,max_chars=600,media_policy=policy)
        self.assertFalse(failed.passed);self.assertEqual(len(router.calls),0)
        passed=audit_text(prompt,"Утренний свет меняет привычный вид. Откройте https://yoursanctuary.ru/.",router,max_chars=600,media_policy=policy)
        self.assertTrue(passed.passed);self.assertEqual(len(router.calls),2)
        self.assertIn("только поле caption",router.calls[0][2])
        self.assertEqual(passed.checks["ai_qa"]["review_scope"],"media_caption")
    def test_approved_domain_not_legacy_public_name(self):
        self.assertFalse(deterministic_text_checks("Откройте https://yoursanctuary.ru/."))
        self.assertTrue(deterministic_text_checks("YOURSANCTUARY"))
        self.assertTrue(deterministic_text_checks("https://yoursanctuary.ru.fake/"))
    def test_ad_writer_and_rewriter_receive_cta_rule(self):
        router=FakeRouter("Посмотрите на мир иначе. Откройте https://yoursanctuary.ru/.")
        prompt="Подготовь рекламное изображение согласно манифесту"
        draft_copy(prompt,{"kind":"photo","concept":"Снежное утро"},router)
        rewrite_copy(prompt,"Посмотрите на мир иначе.","Нет адреса","photo",router)
        self.assertIn("https://yoursanctuary.ru/",router.calls[0][0][2])
        self.assertIn("https://yoursanctuary.ru/",router.calls[1][0][1])
    def test_astral_utf16_bound(self):
        char="𐐀"
        self.assertTrue(any("601" in x or "602" in x for x in deterministic_text_checks(char*301,max_chars=600)))
    def test_text_mode_unchanged(self):
        router=FakeRouter("Авторский текст. "*50)
        r=draft_copy("Подготовь пост",{"kind":"text","complex":False},router)
        self.assertEqual(r,router.text.strip())
        self.assertIsNone(router.calls[0][1]["max_tokens"])
if __name__=="__main__":unittest.main()
