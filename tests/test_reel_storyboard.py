import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

import media_pipeline as pipeline


class StoryboardTests(unittest.TestCase):
    def test_proofs(self):
        for count, titled in [(2, True), (3, False), (8, True)]:
            with self.subTest(count=count), tempfile.TemporaryDirectory() as temp:
                times = []
                clips = list(map(str, range(count)))
                cuts = [dict(start=i, frames=60) for i in range(count)]

                def extract(args):
                    times.append(float(args[1]))
                    Image.new("RGB", (1080, 1920), (30 + int(args[3])*20, 60, 90)).save(args[-1])

                def overlay(path, *args, **kwargs):
                    self.assertEqual(len(kwargs["samples"]), 3 * count)
                    Image.new("RGBA", (1080, 1920)).save(path)
                    return path

                with patch.object(pipeline, "_planned_cuts", return_value=cuts), \
                     patch.object(pipeline, "probe_video", return_value={"duration": 12}), \
                     patch.object(pipeline, "_run_ffmpeg", side_effect=extract), \
                     patch.object(pipeline, "_render_title_overlay_png", side_effect=overlay):
                    proof = pipeline.reel_plan_preview(clips, None, Path(temp), title="Море" if titled else "")
                self.assertEqual(times, [round(i + f/30, 3) for i in range(count) for f in (0, 30, 59)])
                with Image.open(proof["storyboard"]) as board:
                    self.assertEqual(board.size, (810, count*480))
                if titled:
                    with Image.open(proof["title"]) as sheet:
                        cols = sheet.width // 360
                        for i in range(count):
                            red = sheet.getpixel((360*(i % cols)+180, 640*(i // cols)+320))[0]
                            self.assertAlmostEqual(red, 30 + i*20, delta=5)
                else:
                    self.assertIsNone(proof["title"])
