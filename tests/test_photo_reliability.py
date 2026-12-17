"""Regression/fault-injection only. Never creates or sends owner content."""
import tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock,patch
from PIL import Image,ImageDraw
from media_pipeline import render_editorial_photo
from cloud_visual_qa import PhotoReviewRejected,ReviewServiceUnavailable,exact_hash,review_photo,photo_detail_boxes
from media_production import prepare_media,resolve_photo_typography
from stock_media import StockCandidate
from licensed_media import SourceExhausted
from photo_validation import CASES

OBS="Test fixture observation, not a production visual decision."

class ReliabilityTests(unittest.TestCase):
    def test_ten_distinct_layout_fixtures(self):
        colors=[(20,22,25),(238,235,222),(140,150,160),(200,170,110),(15,95,75),(70,80,130),(185,185,185),(200,225,245),(45,26,15),(140,135,120)]
        titles=["Первый свет","Между ветвями","Пауза у окна","На другом берегу","Зимняя тишина","Свет вдалеке","Время выдохнуть","За поворотом","Тише обычного","Путь к горизонту"]
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            for i,(color,title) in enumerate(zip(colors,titles)):
                with self.subTest(case=i):
                    im=Image.new("RGB",(1100,1400),color);d=ImageDraw.Draw(im)
                    # Hard/soft contrasting structures challenge local contrast and safe placement.
                    for j in range(0,1100,120):
                        if i%3==0:d.rectangle((j,0,j+60,1400),fill=tuple(255-v for v in color))
                        elif i%3==1:d.ellipse((j,180+j//3,j+280,440+j//3),fill=tuple(255-v for v in color))
                    src=root/f"src{i}.png";dst=root/f"out{i}.png";im.save(src)
                    size=(1080,1920) if i%2 else (1080,1350)
                    m=render_editorial_photo(src,dst,size=size,title=title,subtitle="Зимнее утро" if i==4 else "",brand_line="Твое пространство" if i%2 else "",layout_revision=i%2)
                    self.assertEqual(m["authored_title"],title);self.assertEqual(m["sha256"],exact_hash(dst))
                    self.assertTrue(m["text_contrast_p10"]);self.assertTrue(all(x>=3 for x in m["text_contrast_p10"]))
                    if i%2:self.assertGreaterEqual(m["text_contrast_p10"][-1],4.5)
                    boxes=m["text_boxes_px"]
                    self.assertTrue(all(0<=x0<x1<=size[0] and 0<=y0<y1<=size[1] for x0,y0,x1,y1 in boxes))
                    for j,a in enumerate(boxes):
                        for b in boxes[j+1:]:self.assertFalse(a[0]<b[2] and a[2]>b[0] and a[1]<b[3] and a[3]>b[1])
                    # Every intersected authored line is fully included in the
                    # exact detail view. No cropped text can trigger false QA.
                    crops=photo_detail_boxes(*size,boxes)
                    for a in crops:
                        for b in boxes:
                            if a[0]<b[2] and a[2]>b[0] and a[1]<b[3] and a[3]>b[1]:
                                self.assertTrue(a[0]<=b[0] and a[1]<=b[1] and a[2]>=b[2] and a[3]>=b[3])
                    with Image.open(dst) as output:self.assertEqual(output.size,size)
    def test_optional_subtitle_only_when_requested(self):
        route={"visual_title":"Первый свет","visual_subtitle":"Мягкое утро"}
        self.assertEqual(resolve_photo_typography(None,"Рекламное фото",route)[:2],("Первый свет",""))
        self.assertEqual(resolve_photo_typography(None,"Фото с подзаголовком",route)[:2],("Первый свет","Мягкое утро"))
        self.assertEqual(resolve_photo_typography(None,"Фото без текста",route)[:2],("",""))
    def run_failure(self,error):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);src=root/"source.png";Image.new("RGB",(1100,1400),"#123456").save(src)
            candidates=[StockCandidate("pexels","photo","fixture",f"https://www.pexels.com/photo/fixture-{i}/",f"https://images.pexels.com/{i}","Pexels","Fixture Author",local_path=str(src),sha256=exact_hash(src)) for i in (1,2)]
            pre={"crop_anchor":"center","color_grade":"neutral"}
            by={i:{"source_sha256":c.sha256} for i,c in enumerate(candidates)}
            tracker=Mock();tracker.remaining_run_tokens.return_value=20000
            runner=SimpleNamespace(stock=Mock(),d1=Mock(),router=SimpleNamespace(tracker=tracker))
            route={"kind":"photo","stock_queries":["winter forest"],"concept":OBS,"brand_connection":OBS,"visual_title":"Первый свет"}
            acquire=Mock(return_value=(candidates,[]));choose=Mock(return_value=(pre,{},by,[0,1],[0]));render=Mock(wraps=render_editorial_photo)
            vision=Mock(side_effect=[error,RuntimeError("FIXTURE_STOP_AFTER_SECOND_GATE")]);lookup=lambda key,*_: {"GITHUB_ACTIONS":"true","GITHUB_REF_NAME":"main"}.get(key,"")
            with patch.multiple("media_production",env=lookup,checkpoint=Mock(),run_cli=Mock(),benchmark=Mock(return_value={}),CloudVisualReviewer=Mock(),acquire_verified=acquire,preflight=choose,render_editorial_photo=render,audit_photo=Mock(return_value=SimpleNamespace(passed=True,issues=[])),review_photo=vision):
                with self.assertRaises(RuntimeError):prepare_media(runner,987654321,"d987654321_deadbeef","Подготовь рекламное изображение",route,"Caption",None,root/"out",validate_only=True)
            return acquire,choose,render,vision
    def test_design_rejection_rerenders_same_verified_source(self):
        acquire,choose,render,vision=self.run_failure(PhotoReviewRejected("Ошибка типографики",design=True))
        self.assertEqual(acquire.call_count,1);self.assertEqual(choose.call_count,1);self.assertEqual(render.call_count,2);self.assertEqual(vision.call_count,2)
        a,b=render.call_args_list
        self.assertEqual(a.args[0],b.args[0]);self.assertEqual(a.kwargs["layout_revision"],0);self.assertEqual(b.kwargs["layout_revision"],1)
    def test_unavailable_review_never_wastes_sources_or_delivers(self):
        acquire,choose,render,vision=self.run_failure(ReviewServiceUnavailable("Нет независимого ответа"))
        self.assertEqual(acquire.call_count,1);self.assertEqual(choose.call_count,1);self.assertEqual(render.call_count,1);self.assertEqual(vision.call_count,1)
    def test_qualification_cases_unique_and_ten(self):
        self.assertEqual(len(CASES),10);self.assertEqual(len(set(x[0] for x in CASES)),10);self.assertEqual(len(set(x[1] for x in CASES)),10)

if __name__=="__main__":unittest.main()
