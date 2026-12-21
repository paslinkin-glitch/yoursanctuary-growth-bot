import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
from PIL import Image

import reel_direction as edit
import reel_brief_review as judge


class CalibratedReelContractTests(unittest.TestCase):
    def test_editor_retries_service_text_and_exact_duplicate_beats(self):
        router = Mock()
        router.vision_check.side_effect = [
            Mock(text='{"lines":["Титр: Ты дома?","Титр: Ты дома?"]}'),
            Mock(text='{"lines":["Ты уже дома?","Да, оставил тебе свет."]}'),
        ]
        with TemporaryDirectory() as d:
            rows = edit.story(router, "История дома.", [Image.new("RGB", (540,320))]*2, Path(d))
        self.assertEqual(router.vision_check.call_count,2)
        self.assertNotIn("Титр:", " ".join(map(" ".join, rows)))

    def test_uniform_light_or_dark_prefers_contrast_without_masking(self):
        for name, dark in [("white",True),("black",False)]:
            y, ink_dark, contrast = edit.position(Image.new("RGB",(540,320),name), -100)
            self.assertEqual(ink_dark,dark)
            self.assertGreaterEqual(contrast,4.5)
            self.assertGreaterEqual(y * 6,270)
            self.assertLessEqual(y * 6,1370)

    def test_final_judge_uses_third_frame_and_checks_exact_export(self):
        router=Mock()
        router.vision_check.return_value.text='{"brief":"pass","story":"pass","color":"pass","typography":"pass","sequence":"pass"}'
        def sample(path,*args):
            im=Image.new("RGB",(540,320),(255,0,0))
            return im,55
        with TemporaryDirectory() as d, patch.object(judge,"sample_reel_shot",side_effect=sample):
            work=Path(d)
            file=work/"out.mp4"
            file.write_bytes(b"exact export")
            report=judge.final_review(router,file,[{"frames":180}]*2,"Бриф",[],work)
            paths=router.vision_check.call_args.args[2]
            with Image.open(paths[0]) as frame:
                self.assertEqual(frame.width,540)
            self.assertEqual(report["status"],"pass")
            self.assertEqual(report["artifact_sha256"],judge.file_sha256(file))

    def test_final_verdict_does_not_survive_a_replaced_file(self):
        router = Mock()
        with TemporaryDirectory() as d:
            work = Path(d)
            video = work/"preview.mp4"
            video.write_bytes(b"initial")
            def changed(*args, **kw):
                video.write_bytes(b"replacement")
                return Mock(text='{"brief":"pass","story":"pass","color":"pass","typography":"pass","sequence":"pass"}')
            router.vision_check.side_effect = changed
            with patch.object(judge,"sample_reel_shot",return_value=(Image.new("RGB",(540,320)),30)):
                review = judge.final_review(router,video,[{"frames":120}]*2,"Бриф",[],work)
        self.assertEqual(review["status"],"unavailable")

    def test_bright_middle_frame_breaks_white_contrast(self):
        strip=Image.new("RGB",(540,320),"black")
        strip.paste(Image.new("RGB",(180,320),"white"),(180,0))
        self.assertLess(edit.position(strip,-100,["Короткая реплика."])[2],4.5)
