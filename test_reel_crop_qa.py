"""Offline integration checks. No credentials, live provider, delivery or publishing."""
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import cloud_visual_qa as qa
import media_pipeline as pipeline
import stock_media as stock
from media_production import source_view


def rows(n):
    return {"frames":[{"frame":i+1,"status":"clear","observation":"Контрольный тестовый кадр с цветными полосами"}
                      for i in range(n)]}


class CropQA(unittest.TestCase):
    def test_unknown_does_not_pass(self):
        reviewer=MagicMock(photo_details={})
        unknown=rows(1)
        unknown["frames"][0]["status"]="unknown"
        reviewer.request.return_value=(unknown,{})
        with self.assertRaises(qa.ReviewServiceUnavailable):
            qa.photo_region_reviews(reviewer,"",[("top","data",(0,0,1,1))],(2,2))
        self.assertEqual(reviewer.request.call_count,2)

    def test_photo_flow(self):
        reviewer=MagicMock(photo_details={})
        note="Наблюдение о тестовом изображении для проверки логики"
        art=dict(public_name_visible=False,people_visible=False,hands_visible=False,fingers_visible=False,
                 object_contact_visible=False,text_visible=True,forbidden_slogan_absent=True,legacy_logo_absent=True,
                 anatomy_observation=note,brand_observation=note,story_key=note,scene_key=note)
        mobile=dict(inspected=True,passed=True,critical_defects=0,issues=[],observation=note,
                    title_readable=True,visible_title="Тест")
        reviewer.request.side_effect=[(art,{}),(mobile,{}),(rows(4),{})]
        with tempfile.TemporaryDirectory() as tmp, patch.object(qa,"weighted_review",return_value=9), \
                patch.object(qa,"artistic_prompt",return_value=""):
            path=Path(tmp)/"test.png"
            qa.Image.new("RGB",(1080,1350)).save(path)
            result=qa.review_photo(path,reviewer,"","","","",title_expected=True,expected_title="Тест")
            self.assertEqual(len(result["detail_inspections"]),5)
            self.assertEqual([len(c.args[1]) for c in reviewer.request.call_args_list],[1,1,4])

    def test_resolution(self):
        for w,h,ok in [(1920,1080,True),(3840,2160,True),(1280,720,False),(1080,1920,True)]:
            self.assertEqual(not stock.video_file_quality_issues(dict(width=w,height=h,duration=5)),ok)

    def test_photo_repair(self):
        reviewer=MagicMock(photo_details={})
        regions=[(str(i),"data"+str(i),(0,i,100,100)) for i in range(4)]
        reviewer.request.side_effect=[(rows(3),{}),(rows(1),{})]
        result=qa.photo_region_reviews(reviewer,"",regions,(100,100))
        self.assertEqual(len(result),4)
        self.assertEqual([len(c.args[1]) for c in reviewer.request.call_args_list],[4,1])
        self.assertEqual(qa.photo_region_reviews(reviewer,"",regions,(100,100)),result)

    def test_photo_defect(self):
        reviewer=MagicMock(photo_details={})
        defect=rows(1)
        defect["frames"][0]["status"]="defect"
        reviewer.request.return_value=(defect,{})
        with self.assertRaises(qa.PhotoReviewRejected):
            qa.photo_region_reviews(reviewer,"",[("top","data",(0,0,1,1))],(2,2))

    def test_landscape_pipeline(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            src=root/"original.mp4"
            subprocess.run(["ffmpeg","-v","error","-f","lavfi","-i","testsrc2=size=1920x1080:rate=30",
                            "-t","5","-c:v","libx264","-threads","3","-preset","ultrafast",str(src)],check=True)
            api=MagicMock(pexels_key="mock",used_urls=set())
            api._is_excluded.return_value=False
            response=api.session.get.return_value
            response.status_code=200
            url="https://videos.pexels.com/video-files/1/test.mp4"
            response.json.return_value={"videos":[{"url":"https://www.pexels.com/video/1/","duration":5,
                "video_files":[{"link":url,"width":1920,"height":1080,"file_type":"video/mp4"}]}]}
            candidate,=stock.StockAggregator._search_pexels(api,"forest","video")
            self.assertNotIn("orientation",api.session.get.call_args.kwargs["params"])
            self.assertEqual(candidate.orientation,"landscape")
            self.assertFalse(stock.video_pre_download_issues(candidate))
            response.url=url
            response.headers={}
            response.iter_content.return_value=[src.read_bytes()]
            path,candidate.sha256,_=stock.download_stock_file(candidate.download_url,"video",root,"clip",
                session=api.session,allowed_hosts={"videos.pexels.com"})
            candidate.local_path=str(path)
            source_view(candidate,root)
            with qa.Image.open(next(root.glob("source-*.jpg"))) as preview:
                self.assertEqual(preview.size,(1080,1920))
            out=root/"out.mp4"
            meta=pipeline.build_video_reel([path,path],out,root/"edit",total_seconds=8,brand_line="")
            self.assertEqual((meta["width"],meta["height"]),(1080,1920))
            reviewer=MagicMock(temporal_journal={})
            reviewer.request.side_effect=lambda prompt,images:(rows(len(images)),{"reviewer_ref":"test"})
            with patch.object(qa,"final_execution_review",return_value=({},{"reviewer_ref":"test"})) as final:
                result=qa.review_video(out,root/"check",reviewer,"","","","",critical_times=[4],
                    edit_cuts=[4],plan_art_review={"decision_stage":"plan"})
                final.assert_called_once()
            seen=[n for group in result["frame_groups"] for n in group["frame_numbers"]]
            critical=[0,1,2,118,119,120,121,122,237,238,239]
            self.assertEqual(result["critical_frame_numbers"],critical)
            self.assertEqual(seen,sorted(set(range(0,240,15))|set(critical)))
            self.assertEqual(result["reviewed_sha256"],qa.exact_hash(out))


if __name__=="__main__":
    unittest.main()
