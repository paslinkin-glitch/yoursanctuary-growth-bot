import unittest
from unittest.mock import patch
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock
from PIL import Image
from reel_direction import layout, story, build_video_reel, timed_layout


class DirectionTests(unittest.TestCase):
    def test_contrast(self):
        with patch("reel_direction.FONTS", ("assets/fonts/Inter-Regular.ttf",) * 2):
            for color, dark in (("white", True), ("black", False)):
                _, _, ink, contrast, _ = layout(Image.new("RGB",(540,320),color), ["Снег"])
                self.assertEqual(ink, dark)
                self.assertGreater(contrast, 4.5)

    def test_moves_text_away_from_unstable_exposure(self):
        from PIL import ImageDraw
        strip = Image.new("RGB", (540, 320), "white")
        draw = ImageDraw.Draw(strip)
        draw.rectangle((0, 0, 179, 320), fill="black")
        draw.rectangle((0, 165, 540, 235), fill="#292927")
        with patch("reel_direction.FONTS", ("assets/fonts/Inter-Regular.ttf",) * 2):
            y, _, dark, contrast, _ = layout(strip, ["Здесь"])
        self.assertGreaterEqual(y, 165)
        self.assertFalse(dark)
        self.assertGreater(contrast, 7)

    def test_title_waits_for_a_stable_readable_interval(self):
        strip = Image.new("RGB", (1800, 320), "white")
        for i in (0, 2, 4):
            strip.paste("black", (i * 180, 0, (i + 1) * 180, 320))
        cache = Mock()
        cache.sample.return_value = (strip, 128)
        with patch("reel_direction.FONTS", ("assets/fonts/Inter-Regular.ttf",) * 2):
            _, _, dark, contrast, sizes, begin, end = timed_layout(
                cache, "locked.mp4", 5.0, 5.0, ["Да"], None)
        self.assertTrue(dark)
        self.assertGreater(contrast, 4.5)
        self.assertEqual(sizes, [72])
        self.assertGreater(begin, 2.0)
        self.assertGreater(end - begin, 2.2)

    def test_exact_indexed_lines_bypass_paraphrasing(self):
        router = Mock()
        with TemporaryDirectory() as d:
            result = story(router, "Точная реплика второго плана: «Да. У моря.» "
                           "Точная реплика первого плана: «Ты уже дома?»",
                           [Image.new("RGB", (540, 320))] * 2, Path(d))
        self.assertEqual(result, [["Ты уже дома?"], ["Да. У моря."]])
        router.vision_check.assert_not_called()

    def test_incomplete_story_has_bounded_retry(self):
        router = Mock()
        router.vision_check.return_value.text = '{"lines":[]}'
        with TemporaryDirectory() as d, self.assertRaises(RuntimeError):
            story(router,"Тест",[Image.new("RGB",(540,320))],Path(d))
        self.assertEqual(router.vision_check.call_count,2)
        self.assertIn("согласовал с замечаниями", router.vision_check.call_args.args[1])

    def test_mismatched_timing_rejected_before_generation(self):
        router = Mock()
        with TemporaryDirectory() as d, self.assertRaises(ValueError):
            build_video_reel(["a","b"],None,Path(d),router=router,prompt="",report={},total_seconds=10,
                             locked_timeline=[dict(frames=100)]*2,source_cache=None,title="",subtitle="",brand_line="")
        router.vision_check.assert_not_called()
