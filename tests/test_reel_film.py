import shutil
import subprocess
import unittest

import media_pipeline as mp


class FilmTests(unittest.TestCase):
    def test_cards(self):
        cards = mp.REEL_STYLE["cards"]
        self.assertEqual(len(cards), 12)
        self.assertEqual({c["grade"] for c in cards}, set(mp._FILM))
        for name in mp._FILM:
            self.assertEqual(mp._reel_look(name)[1], name)
        self.assertEqual(mp._video_filters(*mp._reel_look("original")), "")
        self.assertNotIn("curves", mp._video_filters(*mp._reel_look("mist")))

    @unittest.skipUnless(shutil.which("ffmpeg"), "requires ffmpeg")
    def test_film_recipes(self):
        outputs = set()
        for name in mp._FILM:
            grade, resolved = mp._reel_look(name)
            chain = mp._video_filters(grade, resolved)
            self.assertEqual(chain, mp._video_filters(grade, resolved, grade[2]))
            out = subprocess.check_output([
                "ffmpeg", "-v", "error", "-filter_threads", "1", "-f", "lavfi",
                "-i", "testsrc2=size=180x320:rate=30", "-frames:v", "3",
                "-vf", chain + "format=yuv420p", "-f", "rawvideo", "-"
            ], timeout=15)
            self.assertEqual(len(out), 180*320*3*3//2)
            outputs.add(out)
        self.assertEqual(len(outputs), 5)
