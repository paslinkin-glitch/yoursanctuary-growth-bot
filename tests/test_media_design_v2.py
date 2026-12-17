"""Offline layout fixtures. No footage, inference, publishing or agent calls."""
import tempfile
import unittest
from pathlib import Path
from PIL import Image
import media_pipeline as m


class DesignCurrent(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_families(self):
        for key, family in (("display","Cormorant Garamond"),("support","Manrope")):
            path = m.FONTS_DIR / m.FONTS[key]
            self.assertTrue(path.is_file())
            self.assertIn(family, m._load_font(path.name, 44).getname()[0])

    def photo(self, tone, **kwargs):
        path = self.root / "fixture.png"
        Image.new("RGB", (1080, 1350), tone).save(path)
        return m.render_editorial_photo(path, self.root/"plate.png", **kwargs)

    def test_photo(self):
        for tone in ("white","black","#888888"):
            info = self.photo(tone, title="Вечер у окна", subtitle="За стеклом идёт снег",
                              brand_line="Твое пространство")
            self.assertEqual(info["design_version"],"3.0")
            self.assertEqual(len(info["text_boxes_px"]),3)
            for x,y,r,b in info["text_boxes_px"]:
                self.assertTrue(80 <= x < r <= 1000 and 80 <= y < b <= 1270)
            for score, target in zip(info["text_contrast_p10"],(3,4.5,4.5)):
                self.assertGreaterEqual(score, target)

    def test_text_free(self):
        self.assertIsNone(self.photo("white")["title_bbox_pct"])
        path = m._render_title_overlay_png(self.root/"empty.png","")
        with Image.open(path) as overlay:
            self.assertIsNone(overlay.getbbox())

    def test_video_safe_area(self):
        path = m._render_title_overlay_png(self.root/"overlay.png","Вечер ложится на воду",
                                           "Свет на другом берегу","Твое пространство")
        with Image.open(path) as overlay:
            x,y,r,b = overlay.getchannel("A").point(lambda a:255 if a>160 else 0).getbbox()
            self.assertTrue(92 <= x < r <= 910 and 270 <= y < b <= 1520)

    def test_repaired_reel_brand_within_safe_area(self):
        widths=[]
        for revision in range(3):
            path=m._render_title_overlay_png(self.root/f"brand-{revision}.png","",
                brand_line="Твое пространство",samples=[Image.new("L",(90,160),255)],
                typography_revision=revision)
            with Image.open(path) as overlay:
                x,y,r,b=overlay.getchannel("A").point(lambda a:255 if a>160 else 0).getbbox()
                self.assertTrue(92<=x<r<=910 and 270<=y<b<=1520)
                widths.append(r-x)
        self.assertLess(widths[0],widths[1])
        self.assertLess(widths[1],widths[2])

    def test_clear_background_preserved(self):
        info = self.photo("#c7c3b9",title="Свет")
        x,y,_,_ = info["text_boxes_px"][0]
        with Image.open(info["path"]) as plate:
            self.assertEqual(plate.getpixel((x-12,y)),plate.getpixel((2,2)))

    def test_brief(self):
        from cloud_visual_qa import artistic_prompt
        for kind in ("video","photo"):
            self.assertIn(m.DESIGN["direction"], artistic_prompt(kind,"Тест","","",""))

    def test_overflow(self):
        for line in ("Вечер "*60, "Ш"*100):
            with self.assertRaises(RuntimeError):
                m._render_title_overlay_png(self.root/"overflow.png","Свет",line)
            with self.assertRaises(RuntimeError):
                self.photo("white", title="Свет", subtitle=line)
