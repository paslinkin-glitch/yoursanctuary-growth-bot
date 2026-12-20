"""Offline regression checks for the owner's individual color policy."""
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from color_correction import adaptive_grade, color_stats
from media_pipeline import build_video_reel, render_editorial_photo, probe_video


class ColorPolicyTest(unittest.TestCase):
    def test_muted_source_is_not_forced_into_a_preset(self):
        neutral = color_stats(Image.new("RGB", (80, 80), (100, 105, 110)))
        vivid = color_stats(Image.new("RGB", (80, 80), (210, 80, 55)))
        first = adaptive_grade(neutral, (1.04, .92, -.02))
        second = adaptive_grade(vivid, (1.04, .92, -.02))
        self.assertEqual(first, (1.0, 1.0, 0.0))
        self.assertLess(second[1], first[1])
        self.assertGreaterEqual(second[1], .89)
        self.assertLessEqual(second[0], 1.0)

    def test_shadow_highlight_and_story_exposure_guard(self):
        dark = {"mean": .1, "shadow": .03, "highlight": .5, "saturation": .4}
        bright = {"mean": .85, "shadow": .4, "highlight": .99, "saturation": .3}
        self.assertGreaterEqual(adaptive_grade(dark, previous=.6)[2], 0)
        self.assertLessEqual(adaptive_grade(bright, previous=.3)[2], 0)
        first = {"mean": .5, "shadow": .2, "highlight": .8, "saturation": .4}
        self.assertGreater(adaptive_grade(first, previous=.6)[2], 0)
        self.assertEqual(adaptive_grade(first, previous=.75)[2], 0)
        
    def test_exact_photo_renderer_uses_individual_recipe(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            recipes = []
            for index, color in enumerate(((100, 105, 110), (210, 80, 55))):
                src = base / f"source-{index}.png"
                out = base / f"result-{index}.png"
                Image.new("RGB", (480, 600), color).save(src)
                result = render_editorial_photo(src, out, size=(480, 600))
                self.assertTrue(out.is_file())
                recipes.append(result["color_correction"])
            self.assertNotEqual(recipes[0]["saturation"], recipes[1]["saturation"])


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required")
class ReelColorPolicyTest(unittest.TestCase):
    def test_real_render_has_per_shot_recipe_and_preserves_revision(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            clips = []
            for index, color in enumerate(("0x646970", "0xd25037")):
                clip = base / f"clip-{index}.mp4"
                subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
                                f"color=c={color}:s=270x480:r=30:d=5", "-an", "-c:v",
                                "libx264", str(clip)], check=True)
                clips.append(clip)
            output = base / "reel.mp4"
            result = build_video_reel(clips, output, base/"edit", total_seconds=8,
                                      title="", subtitle="", brand_line="")
            timeline = result["editorial_timeline"]
            self.assertEqual(len(timeline), 2)
            self.assertNotEqual(timeline[0]["color_correction"]["saturation"],
                                timeline[1]["color_correction"]["saturation"])
            self.assertTrue(all(row["color_correction"]["policy"] == "adaptive-v1" for row in timeline))
            info = probe_video(output)
            self.assertEqual((info["width"], info["height"], info["codec"]), (1080, 1920, "h264"))
            self.assertAlmostEqual(info["duration"], 8, delta=.1)
            revision = build_video_reel(clips, base/"revision.mp4", base/"revision-edit",
                                        total_seconds=8, title="", subtitle="", brand_line="",
                                        locked_timeline=timeline, preserve_color=True)
            self.assertEqual(revision["cut_times"], result["cut_times"])
            self.assertEqual([row["color_correction"] for row in revision["editorial_timeline"]],
                             [row["color_correction"] for row in timeline])


if __name__ == "__main__":
    unittest.main()
