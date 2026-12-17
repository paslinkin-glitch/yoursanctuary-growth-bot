"""Local-only tests: no generation, external data, queue, or Telegram."""
import hashlib,io,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch,Mock
from PIL import Image
from imagegen_bridge import validate_and_materialize, request_imagegen
from media_production import exhaustion_receipt,prepare_media
from licensed_media import SourceExhausted
from stock_media import StockCandidate

OBS="Fixture: mismatched summer subject versus winter requested."
def stock():
    return StockCandidate("pexels","photo","fixture","https://www.pexels.com/photo/fixture","https://images.pexels.com/fixture","Pexels","Fixture Author",sha256="a"*64,license_url="https://www.pexels.com/license/")
def record(c,provider="pexels"):
    return {"provider":provider,"query":"winter","search_url":"https://www.pexels.com/search/winter/" if provider=="pexels" else "https://commons.wikimedia.org/w/index.php",
      "completed":True,"observation":"Actual fixture search (not a production receipt).","candidates":[{"url":c.page_url,"downloaded_sha256":c.sha256,"disposition":"rejected","reason":"Awaiting inspection."}] if c else []}
def inspection(c,usable=False):
    return {"inspected":True,"usable":usable,"real_camera":True,"third_party_rights_risk":False,"source_sha256":c.sha256,"observation":OBS}

class BridgeTests(unittest.TestCase):
    def test_no_uninspected_candidate_can_authorize(self):
        c=stock()
        with self.assertRaises(RuntimeError):exhaustion_receipt([record(c)],[c],{})
        rows,eligible=exhaustion_receipt([record(c)],[c],{0:inspection(c)})
        self.assertFalse(eligible);self.assertEqual(rows[0]["candidates"][0]["source_inspection"]["source_sha256"],c.sha256)
        rows,eligible=exhaustion_receipt([record(c)],[c],{0:inspection(c,True)})
        self.assertTrue(eligible);self.assertEqual(rows[0]["candidates"][0]["disposition"],"eligible")
    def test_exact_file_handoff_and_mismatch(self):
        req={"task_ref":"123","draft_id":"d123_deadbeef"}
        files={}
        for i,color in enumerate(("red","blue"),1):
            b=io.BytesIO();Image.new("RGB",(800,1000),color).save(b,format="PNG");files[f"source-{i}.bin"]=b.getvalue()
        result={"schema":1,"task_ref":"123","draft_id":"d123_deadbeef","request_blob_sha":"a"*40,"generator":"chatgpt_imagegen","images":[{"path":name,"blob_sha":hashlib.sha1(b"blob "+str(len(raw)).encode()+b"\0"+raw).hexdigest()} for name,raw in files.items()]}
        def git_show(args,**kwargs):
            kwargs["stdout"].write(files[args[-1].rsplit("/",1)[-1]])
        with tempfile.TemporaryDirectory() as td,patch("imagegen_bridge.subprocess.run",side_effect=git_show):
            candidates=validate_and_materialize(result,"a"*40,req,Path(td),"b"*40)
            self.assertEqual(len(candidates),2)
            self.assertTrue(all(c.provider=="chatgpt_imagegen" for c in candidates))
            result["images"][0]["blob_sha"]="0"*40
            with self.assertRaisesRegex(RuntimeError,"SHA"):validate_and_materialize(result,"a"*40,req,Path(td),"b"*40)
            result["images"][0]["path"]="../file"
            with self.assertRaises(RuntimeError):validate_and_materialize(result,"a"*40,req,Path(td),"b"*40)
    def test_only_three_exhausted_rounds_dispatch_no_manual_substitute(self):
        for eligible in (True,False):
            tracker=Mock();tracker.remaining_run_tokens.return_value=9000
            runner=SimpleNamespace(stock=Mock(),d1=Mock(),router=SimpleNamespace(tracker=tracker))
            c=stock()
            route={"kind":"photo","concept":"Detailed concept fixture","brand_connection":"Specific product link fixture","visual_title":"Первый свет","stock_queries":["winter forest","winter fog"]}
            exceptions=[SourceExhausted("Fixture independent search", [c],[record(c),record(None,"wikimedia")],inspections={0:inspection(c,eligible)}) for _ in range(3)]
            acquire=Mock(side_effect=exceptions);request=Mock(side_effect=RuntimeError("FIXTURE_EVENT_DISPATCH"))
            lookup=lambda k,*_:{"GITHUB_ACTIONS":"true","GITHUB_REF_NAME":"main","YS_IMAGEGEN_BRIDGE_ENABLED":"1"}.get(k,"")
            with tempfile.TemporaryDirectory() as td,patch.multiple("media_production",env=lookup,checkpoint=Mock(),run_cli=Mock(),benchmark=Mock(return_value={}),CloudVisualReviewer=Mock(),acquire_verified=acquire,request_imagegen=request):
                with self.assertRaises(RuntimeError) as err:
                    prepare_media(runner,987654321,"d987654321_deadbeef","Подготовь рекламное изображение",route,"Fixture caption",None,Path(td))
                self.assertEqual(acquire.call_count,3)
                self.assertEqual(request.call_count,0 if eligible else 1)
                if not eligible:
                    self.assertIn("FIXTURE_EVENT_DISPATCH",str(err.exception))
                    authorization=request.call_args.args[4]
                    self.assertEqual(authorization["search_rounds"],3)
                    self.assertEqual({s["search_round"] for s in authorization["searches"]},{1,2,3})
    def test_not_allowed_in_ordinary_executor(self):
        with patch.dict("os.environ",{"YS_IMAGEGEN_BRIDGE_ENABLED":"0"},clear=True):
            with self.assertRaises(RuntimeError):request_imagegen(1,"d1_deadbeef","brief","4:5",{},Path("."),Mock())

if __name__=="__main__":unittest.main()

class StockSelectionRegressionTests(unittest.TestCase):
    def test_metadata_ranking_prioritizes_subject_without_rejecting_landscape(self):
        from licensed_media import rank_photo_candidates
        a=stock();a.title="summer beach sun";a.width=3000;a.height=4000
        b=stock();b.title="snowy forest path";b.width=4000;b.height=3000
        c=stock();c.title="snowy forest path";c.width=3000;c.height=4000
        self.assertEqual(rank_photo_candidates([a,b,c],"quiet snow forest path"),[c,b,a])

class VisualTransportRegressionTests(unittest.TestCase):
    def test_retry_exact_packet_once_and_fail_closed(self):
        from cloud_visual_qa import CloudVisualReviewer,MODEL
        from requests.exceptions import ReadTimeout
        tracker=Mock();tracker.remaining_run_tokens.return_value=5000;tracker.remaining_daily_tokens.return_value=5000
        bridge=Mock()
        response={"ok":True,"model":MODEL,"request_id":"test-fixture","usage":{"total_tokens":100},"review":{"inspected":True}}
        bridge.fetch_pending_tasks.return_value={"paused":0}
        bridge.vision_review.side_effect=[ReadTimeout("fixture"),response]
        reviewer=CloudVisualReviewer(bridge,tracker)
        row,evidence=reviewer.request("fixture",["data"])
        self.assertEqual(row,{"inspected":True});self.assertEqual(evidence["reviewer_ref"],"test-fixture")
        self.assertEqual(bridge.vision_review.call_count,2)
        self.assertEqual(bridge.vision_review.call_args_list[0],bridge.vision_review.call_args_list[1])
        bridge.vision_review.reset_mock();bridge.vision_review.side_effect=ReadTimeout("fixture")
        with self.assertRaisesRegex(RuntimeError,"после двух попыток"):reviewer.request("fixture",["data"])
        self.assertEqual(bridge.vision_review.call_count,2)
        bridge.vision_review.reset_mock();bridge.fetch_pending_tasks.return_value={"paused":1}
        with self.assertRaisesRegex(RuntimeError,"Пауза"):reviewer.request("fixture",["data"])
        self.assertEqual(bridge.vision_review.call_count,1)
