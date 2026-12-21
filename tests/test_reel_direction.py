import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock
from PIL import Image
from reel_direction import position, story, build_video_reel


class DirectionTests(unittest.TestCase):
    def test_contrast(self):
        for color, dark in (("white", True), ("black", False)):
            self.assertEqual(position(Image.new("RGB",(540,320),color),-100)[1],dark)

    def test_incomplete_story_has_bounded_retry(self):
        router = Mock()
        router.vision_check.return_value.text = '{"lines":[]}'
        with TemporaryDirectory() as d, self.assertRaises(RuntimeError):
            story(router,"Тест",[Image.new("RGB",(540,320))],Path(d))
        self.assertEqual(router.vision_check.call_count,2)

    def test_mismatched_timing_rejected_before_generation(self):
        router = Mock()
        with TemporaryDirectory() as d, self.assertRaises(ValueError):
            build_video_reel(["a","b"],None,Path(d),router=router,prompt="",report={},total_seconds=10,
                             locked_timeline=[dict(frames=100)]*2,source_cache=None,title="",subtitle="",brand_line="")
        router.vision_check.assert_not_called()
