"""Local regression fixtures only; no production, no Telegram and no AI calls."""
import hashlib,json,tempfile,subprocess,unittest
from pathlib import Path
from types import SimpleNamespace
from PIL import Image
from config import BASE_DIR
from cloud_visual_qa import WEIGHTS,review_video,review_photo,exact_hash,review_temporal_packet,ReviewServiceUnavailable,VideoReviewRejected
from media_pipeline import render_editorial_photo,build_video_reel
from stock_media import StockCandidate
from media_production import construct_receipt,benchmark,luma_metrics,run_cli,CAT,dump,preflight,resolve_photo_typography,resolve_video_typography,video_sequences,inspect_source,next_video_queries,video_plan_result,choose_video_plan,review_reel_plan_art,PlanReviewRejected,source_view,SourceQualityRejected,quality_rejection_row
from operator_contract import photo_no_text_exception
from licensed_media import select_license, SourceExhausted, acquire_verified

OBS="Concrete test fixture observation of different geometry and natural light."
PLAN_HASH="c"*64

def execution(*,text_visible=False,title="",subtitle="",brand="",public_name_visible=False,public_name=""):
    return {"artifact_inspected":True,"passed":True,"critical_defects":0,"issues":[],
            "plan_compliance":True,"plan_deviation":"","text_visible":text_visible,
            "visible_title":title,"visible_subtitle":subtitle,"public_name":public_name,
            "public_name_visible":public_name_visible,"forbidden_slogan_absent":True,
            "legacy_logo_absent":True,"brand_observation":OBS,"typography_execution":OBS,
            "execution_observation":OBS,"sequence_execution":OBS,"ending_execution":OBS,
            "color_execution":OBS,"realism_execution":OBS,"composition_execution":OBS,
            "focus_execution":OBS}

def plan_art(text_visible=False,title="",subtitle="",brand="",public_name_visible=False,public_name=""):
    row=art("video")
    row.update({"decision_stage":"plan","reviewed_plan_sha256":PLAN_HASH,
                "reviewer_ref":"plan-fixture","plan_preview":{"plan_sha256":PLAN_HASH},
                "text_visible":text_visible,"visible_title":title,"visible_subtitle":subtitle,
                "public_name":public_name,"public_name_visible":public_name_visible})
    if text_visible:
        row["artistic_scores"]["typography"]=9
    return row

def art(kind):
    scores={k:9 for k in WEIGHTS[kind]};scores["typography"]=None
    return {"design_verdict":"pass","status":"pass","artifact_inspected":True,"passed":True,"critical_defects":0,"issues":[],
      "text_visible":False,"artistic_scores":scores,"individual_observations":{k:OBS for k in [*WEIGHTS[kind],"style"]},
      "story_key":"unique test fixture snow valley","scene_key":"unique fixture wide green blue abstraction","public_name_visible":False,"public_name":None,
      "forbidden_slogan_absent":True,"legacy_logo_absent":True,"people_visible":False,"hands_visible":False,"fingers_visible":False,
      "object_contact_visible":False,"anatomy_observation":OBS,"brand_observation":OBS,"reference_comparison":OBS,"catalog_comparison":OBS,
      "adaptation_reason":OBS,"reviewer_kind":"separate_agent","reviewer_ref":"TEST_ONLY","full_and_detail_inspected":True}
class MockReviewer:
    def request(self,prompt,images):
        if "проверяешь ТОЛЬКО исполнение" in prompt:
            return execution(),{"reviewer_ref":"TEST_EXECUTION","model":"mock","usage":{}}
        if "artistic_scores" in prompt:return art("video"),{"reviewer_ref":"TEST_FIXTURE","model":"mock"}
        return {"frames":[{"frame":i,"status":"clear","observation":OBS} for i in range(1,len(images)+1)]},{"reviewer_ref":"TEST_FIXTURE","model":"mock"}
class ProductionTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.work=Path(self.tmp.name)
    def tearDown(self):self.tmp.cleanup()
    def sources(self,kind):
        return [StockCandidate("pexels",kind,"fixture","https://www.pexels.com/"+("photo" if kind=="photo" else "video")+"/fixture-"+str(i)+"/",
                     "https://images.pexels.com/fixture"+str(i),"Pexels License","TEST AUTHOR",
                     sha256=str(i+1)*64,license_url="https://www.pexels.com/license/") for i in range(2)]
    def test_video_title_feedback_requires_title(self):
        from unittest.mock import Mock
        runner=SimpleNamespace(router=SimpleNamespace(complete=Mock(side_effect=AssertionError("model must not be called"))))
        title,subtitle,policy=resolve_video_typography(runner,
            "Не согласовано. 3. Нет текста и типографики.",{"visual_title":"Тихое утро"})
        self.assertEqual(title,"Тихое утро")
        self.assertTrue(policy["required"])
        self.assertFalse(policy["owner_no_text"])
    def test_video_title_explicit_no_text_is_exception(self):
        from unittest.mock import Mock
        runner=SimpleNamespace(router=SimpleNamespace(complete=Mock(side_effect=AssertionError("model must not be called"))))
        title,subtitle,policy=resolve_video_typography(runner,"Сделай рилс без текста.",{"visual_title":"Тихое утро"})
        self.assertEqual(title,"")
        self.assertEqual(subtitle,"")
        self.assertFalse(policy["required"])
        self.assertTrue(policy["owner_no_text"])
    def test_video_title_generated_when_route_has_no_title(self):
        runner=SimpleNamespace(
            d1=SimpleNamespace(pause_state=lambda:{"paused":0}),
            router=SimpleNamespace(tracker=SimpleNamespace(ensure_available=lambda *_:None),
                complete=lambda *a,**k:SimpleNamespace(text=json.dumps({"visual_title":"Тихое утро","visual_subtitle":""}))))
        title,subtitle,policy=resolve_video_typography(runner,"Сделай атмосферный рилс.",{"concept":"Тишина и мягкий утренний свет"})
        self.assertEqual(title,"Тихое утро")
        self.assertTrue(policy["required"])
    def test_montage_fallback_is_only_for_story_failures(self):
        from media_production import story_plan_failed
        self.assertTrue(story_plan_failed(PlanReviewRejected("fixture",stage="plan_review")))
        self.assertTrue(story_plan_failed(PlanReviewRejected("fixture",stage="plan_art",low=["dramaturgy"])))
        self.assertFalse(story_plan_failed(PlanReviewRejected("fixture",stage="plan_art",low=["typography"])))

    def test_plan_art_without_required_title_is_not_sent_to_reviewer(self):
        from unittest.mock import Mock
        reviewer=Mock()
        reviewer.request.side_effect=AssertionError("art reviewer must not be called")
        with self.assertRaisesRegex(RuntimeError,"обязательного титра"):
            review_reel_plan_art(reviewer,{},[], [], self.work,"brief","caption","history","reference","","","")
    def verify_receipt(self,kind,path,review,meta,*,single=False):
        candidates=self.sources(kind)[:1 if single else 2]
        inspections={i:dict(observation=OBS,inspected=True,usable=True,real_camera=True,third_party_rights_risk=False,
                            source_url=c.page_url,source_sha256=c.sha256,reviewer_ref="mock") for i,c in enumerate(candidates)}
        search=[{"provider":"pexels","query":"fixture test","search_url":"https://www.pexels.com/search/fixture/","completed":True,"observation":OBS,
                 "candidates":[{"url":c.page_url,"reason":OBS,"disposition":"eligible","downloaded_sha256":c.sha256} for c in candidates]},
                {"provider":"wikimedia","query":"fixture test","search_url":"https://commons.wikimedia.org/w/index.php","completed":True,"observation":OBS,"candidates":[]}]
        pre={k:OBS for k in ("concept","brand_connection","feasible_plan","catalog_comparison")}
        pre["plan_preview"]={"storyboard_sha256":"d"*64,"title_sha256":None,"plan_sha256":PLAN_HASH}
        text_qa=SimpleNamespace(checks={"ai_qa":{"model":"mock","score":9}})
        metrics=luma_metrics(path,kind,meta,self.work)
        report,entry,_=construct_receipt(kind,9999999,"TEST_FIXTURE_"+kind,"A technical fixture.",path,candidates,search,
                inspections,list(inspections),[0] if kind=="photo" else [0,1],pre,
                {"reviewer_ref":"mock"},review,meta,metrics,benchmark(kind),text_qa,"organic",0)
        cat=json.loads(CAT.read_text());cat["entries"].append(entry)
        rp=self.work/"receipt.json";cp=self.work/"catalog.json";bp=self.work/"caption.txt"
        dump(rp,report);dump(cp,cat);bp.write_text("A technical fixture.")
        if kind=="photo":
            import copy
            invalid=copy.deepcopy(report);invalid["results"][1]["checks"]["typography_mobile"].pop("policy");dump(rp,invalid)
            with self.assertRaises(RuntimeError):run_cli(["agent/delivery-gate.mjs","--prepare-telegram",bp,rp,cp,"9999999"])
            dump(rp,report)
        run_cli(["agent/quality-gate.mjs",rp])
        run_cli(["agent/delivery-gate.mjs","--prepare-telegram",bp,rp,cp,"9999999"])
        with self.assertRaises(RuntimeError):run_cli(["agent/delivery-gate.mjs","--confirm-telegram",bp,rp,cp,"9999999"])
        report["delivery_status"]="verified";report["delivery_proof"]={"private_chat_verified":True,"sha256":exact_hash(path),"message_id":123,"verified_bytes":path.stat().st_size}
        dump(rp,report)
        run_cli(["agent/delivery-gate.mjs","--confirm-telegram",bp,rp,cp,"9999999"])
        report["delivery_proof"]["sha256"]="0"*64;dump(rp,report)
        with self.assertRaises(RuntimeError):run_cli(["agent/delivery-gate.mjs","--confirm-telegram",bp,rp,cp,"9999999"])
    def test_photo_receipt(self):
        src=self.work/"src.png";out=self.work/"output.png"
        Image.new("RGB",(1200,1600),"green").save(src)
        meta=render_editorial_photo(src,out)
        meta["photo_typography"]={"policy":"photo_title_v1","required":False,"owner_no_text":True,"owner_exception":"без текста"}
        with Image.open(out) as im:self.assertEqual(im.format,"PNG")
        self.verify_receipt("photo",out,{**art("photo"),"reviewed_sha256":exact_hash(out)},meta)
    def test_single_licensed_photo_to_delivery_gate(self):
        from unittest.mock import Mock,patch
        from licensed_media import acquire_verified
        c=self.sources("photo")[0]
        src=self.work/"one.png"
        Image.new("RGB",(1200,1600),"green").save(src)
        stock=SimpleNamespace(used_hashes=set(),used_urls=set(),session=None)
        def results(stock,provider,q,kind):
            return ([c] if provider=="pexels" else []),False
        with patch("licensed_media._cache_api",side_effect=results),patch("licensed_media.select_license",return_value=c.license_url),patch(
                "licensed_media.download_stock_file",return_value=(src,exact_hash(src),src.stat().st_size)):
            candidates,records=acquire_verified(stock,["fixture"],"photo",self.work,lambda:None)
        self.assertEqual(len(candidates),1)
        self.assertGreaterEqual(len({r["provider"] for r in records if r["completed"]}),2)
        review=Mock()
        proof=dict(reviewer_ref="fixture",model="test",usage={})
        review.request.side_effect=[(dict(inspected=True,usable=True,real_camera=True,third_party_rights_risk=False,observation=OBS),proof),
            (dict(passed=True,same_artistic_language=True,no_duplicate_story_or_scene=True,selected_source_ids=["A"],
                  crop_anchor="center",color_grade="neutral",feasible_plan=OBS,catalog_comparison=OBS),proof)]
        self.assertEqual(preflight(review,candidates,"test","","",self.work,"photo","organic")[-1],[0])
        out=self.work/"single.png"
        meta=render_editorial_photo(src,out)
        meta["photo_typography"]={"policy":"photo_title_v1","required":False,"owner_no_text":True,"owner_exception":"без текста"}
        self.verify_receipt("photo",out,{**art("photo"),"reviewed_sha256":exact_hash(out)},meta,single=True)

    def test_photo_title_required_and_explicit_exception(self):
        self.assertFalse(photo_no_text_exception("Подготовь зимнее утро согласно манифесту"))
        self.assertTrue(photo_no_text_exception("Фото без каких-либо надписей"))
        self.assertFalse(photo_no_text_exception("Фото, без текста в подписи"))
        title,subtitle,policy=resolve_photo_typography(None,"Атмосферное фото",{"visual_title":"Первый свет","visual_subtitle":""})
        self.assertEqual(title,"Первый свет");self.assertTrue(policy["required"])
        title,subtitle,policy=resolve_photo_typography(None,"Фото без текста",{"visual_title":"Первый свет"})
        self.assertEqual(title,"");self.assertTrue(policy["owner_no_text"])
        src=self.work/"title-source.png";out=self.work/"title.png"
        Image.new("RGB",(1200,1600),(210,220,235)).save(src)
        meta=render_editorial_photo(src,out,title="Первый свет",subtitle="Зимнее утро")
        self.assertIsNotNone(meta["title_bbox_pct"]);self.assertEqual(meta["authored_title"],"Первый свет")
        meta["photo_typography"]={"policy":"photo_title_v1","required":True,"owner_no_text":False,"owner_exception":""}
        review=art("photo");review["text_visible"]=True;review["artistic_scores"]["typography"]=9
        review.update(reviewed_sha256=exact_hash(out),mobile_title_transcription="Первый свет",mobile_title_readable=True,mobile_title_matches=True)
        self.verify_receipt("photo",out,review,meta)
    def test_video_receipt_and_temporal_sampling(self):
        for i,col in enumerate(("blue","green")):
            subprocess.run(["ffmpeg","-v","error","-y","-f","lavfi","-i","color=c="+col+":s=270x480:r=30:d=5","-c:v","libx264",str(self.work/f"v{i}.mp4")],check=True)
        path=self.work/"output.mp4"
        meta=build_video_reel([self.work/"v0.mp4",self.work/"v1.mp4"],path,self.work/"montage",brand_line="",total_seconds=8)
        review=review_video(path,self.work/"review",MockReviewer(),"fixture","caption","history","benchmark",critical_times=meta["cut_times"],plan_art_review=plan_art())
        self.assertTrue(review["critical_frames_inspected"])
        self.verify_receipt("video",path,review,meta)
    def test_extended_edit(self):
        from media_production import cut_options
        from media_pipeline import reel_timeline
        roles={i:{"roles":["hook" if i==0 else "resolution" if i==7 else "transition"]} for i in range(8)}
        seq=tuple(range(8))
        self.assertIn(seq,video_sequences(roles,list(seq)))
        self.assertTrue(cut_options([seq]))
        self.assertEqual(sum(x["frames"] for x in reel_timeline([(None,6)]*8,18)),540)
        paths=[]
        for i in range(8):
            clip=self.work/f"test{i}.mp4"
            subprocess.run(["ffmpeg","-v","error","-f","lavfi","-i",f"color=c=0x{0x606060+i*0x070707:06x}:s=270x480:r=30:d=4","-an",str(clip)],check=True)
            paths.append(clip)
        path=self.work/"check.mp4"
        info=build_video_reel(paths,path,self.work/"edit",title="Первый свет",brand_line="",total_seconds=18)
        self.assertEqual(info["title_start"],0)
        self.assertEqual(len(info["cut_times"]),7)
        self.assertEqual(info["duration"],18)
        class Technical(MockReviewer):
            def request(self,prompt,images):
                if len(images)>5:raise AssertionError("packet overflow")
                if "проверяешь ТОЛЬКО исполнение" in prompt:
                    return execution(text_visible=True,title="Первый свет"),{"reviewer_ref":"TEST_EXECUTION","model":"mock","usage":{}}
                return super().request(prompt,images)
        review=review_video(path,self.work/"full",Technical(),"fixture","caption","history","benchmark",critical_times=info["cut_times"],expected_title="Первый свет",title_start=0,plan_art_review=plan_art(text_visible=True,title="Первый свет"))
        self.assertEqual(len(review["frame_groups"]),8)
        self.assertEqual(len(review["critical_frame_numbers"]),41)

    def test_reels_incomplete_review_does_not_trigger_new_montage(self):
        class Incomplete:
            def __init__(self):self.calls=[]
            def request(self,prompt,images):
                self.calls.append(images)
                return {"frames":[{"frame":1,"status":"unknown","observation":OBS}]},{"reviewer_ref":"fixture"}
        reviewer=Incomplete()
        with self.assertRaises(ReviewServiceUnavailable):
            review_temporal_packet(reviewer,"review exact frames",["frame-A"],label="group")
        self.assertEqual(reviewer.calls,[["frame-A"],["frame-A"]])
        class Defect:
            def request(self,prompt,images):
                return {"frames":[{"frame":1,"status":"defect","observation":"visible foreign logo"}]},{"reviewer_ref":"fixture"}
        with self.assertRaises(VideoReviewRejected):
            review_temporal_packet(Defect(),"review exact frames",["frame-A"],label="group")
    def test_search_targets_missing_role(self):
        queries=["open window curtains","walk outside doorway","forest sunrise"]
        checked={0:{"usable":True,"real_camera":True,"third_party_rights_risk":False,"roles":["resolution"]}}
        retry=next_video_queries(queries,1,checked)
        self.assertEqual(retry,["open window curtains movement","walk outside doorway movement","forest sunrise movement"])
        self.assertNotEqual(next_video_queries(queries,2,checked),retry)
    def test_reels_role_complementarity_and_ordered_repair(self):
        rows={0:{"roles":["hook"]},1:{"roles":["resolution"]},2:{"roles":["transition"]},3:{"roles":["resolution"]}}
        self.assertEqual(video_sequences(rows,[1,2]),[])
        self.assertIn((0,1),video_sequences(rows,[0,1,2]))
        self.assertIn((0,2,1),video_sequences(rows,[0,1,2]))
        self.assertNotIn((0,1),video_sequences(rows,[0,1,3],[[0,1]]))
        rows[0]["roles"].append("resolution");rows[1]["roles"].append("hook")
        self.assertIn((1,0),video_sequences(rows,[0,1,3],[[0,1]]))
        self.assertIn((0,3),video_sequences(rows,[0,1,3],[[1,0]]))
    def test_reels_role_reviewer_is_not_full_story_reviewer(self):
        c=self.sources("video")[0]
        class Reviewer:
            def request(self,prompt,images):
                assert "Это НЕ ролик целиком" in prompt and "Финальный сценарий ещё не существует" in prompt
                return {"inspected":True,"usable":True,"real_camera":True,"third_party_rights_risk":False,"roles":["resolution"],"observation":OBS},{"reviewer_ref":"fixture","model":"mock","usage":{}}
        row=inspect_source(Reviewer(),c,"fixture-packet","Переход от комнаты в природу","video")
        self.assertTrue(row["usable"])
        self.assertEqual(row["roles"],["resolution"])
    def test_carry_forward_source_inspection_across_batches(self):
        from unittest.mock import patch
        clips=self.sources("video")
        for i,c in enumerate(clips):
            p=self.work/f"clip{i}.fixture";p.write_bytes(f"fixture-{i}".encode());c.local_path=str(p);c.sha256=exact_hash(p)
        cached={0:{"usable":True,"real_camera":True,"third_party_rights_risk":False,"roles":["hook"],"source_sha256":clips[0].sha256,"observation":OBS}}
        class Review:
            def __init__(self):self.n=0
            def request(self,prompt,images):
                self.n+=1
                ev={"reviewer_ref":"fixture","model":"mock","usage":{}}
                if self.n==1:return {"inspected":True,"usable":True,"real_camera":True,"third_party_rights_risk":False,"roles":["resolution"],"observation":OBS},ev
                return {"decision":"accept","sequence_id":"S1","same_artistic_language":True,"no_duplicate_story_or_scene":True,"concept":OBS,"brand_connection":OBS,"feasible_plan":OBS,"catalog_comparison":OBS,
                        "causality_links":[{"link":"Видимое действие связывает первый кадр со вторым.","strength":"strong"}]},ev
        reviewer=Review()
        with patch("media_production.source_view",return_value="fixture-packet"):
            _,_,by,_,selected=preflight(reviewer,clips,"fixture","history","ref",self.work,"video","organic",cached_inspections=cached)
        self.assertEqual(reviewer.n,2)
        self.assertEqual(selected,[0,1]);self.assertEqual(by[0],cached[0])
    def test_video_source_first_plan_has_bound_sequence_and_no_photo_fields(self):
        row={"decision":"accept","sequence_id":"S2","concept":OBS,"brand_connection":OBS,"feasible_plan":OBS,
             "catalog_comparison":OBS,"same_artistic_language":True,"no_duplicate_story_or_scene":True,
             "segments":[{"weight":3,"start_fraction":0},{"weight":7,"start_fraction":.5}],
             "causality_links":[{"link":"Видимое действие связывает первый кадр со вторым.","strength":"strong"}]}
        result,errors=video_plan_result(row,{"S1":(0,1),"S2":(2,4)})
        self.assertEqual(errors,[])
        self.assertEqual(result["selected_source_ids"],["C","E"])
        self.assertEqual([s["id"] for s in result["edit_plan"]],["C","E"])
        for change in ({"sequence_id":"S99"},{"segments":[{"weight":3,"start_fraction":0}]},
                       {"segments":[{"weight":True,"start_fraction":0},{"weight":7,"start_fraction":.5}]},
                       {"concept":""},{"no_duplicate_story_or_scene":False},{"passed":False},
                       {"causality_links":[]},
                       {"causality_links":[{"link":"Видимое действие связывает первый кадр со вторым.","strength":"none"}]}):
            with self.subTest(change=change):
                accepted,errors=video_plan_result({**row,**change},{"S2":(2,4)})
                self.assertIsNone(accepted);self.assertTrue(errors)

    def test_plan_797_exact_choice_and_fail_closed(self):
        from media_production import cut_options,selected_cut
        options=cut_options([(2,1),(2,0,1)])
        row=dict(decision="accept",sequence_id="S2",concept=OBS,brand_connection=OBS,
                 feasible_plan=OBS,catalog_comparison=OBS,same_artistic_language=True,no_duplicate_story_or_scene=True)
        links=[{"link":"Видимое действие связывает первый кадр со вторым.","strength":"strong"},
               {"link":"Второй кадр передаёт изменение состояния в финал.","strength":"weak"}]
        for key,(seq,profile) in options.items():
            row["causality_links"]=links[:len(seq)-1]
            result,errors=selected_cut({**row,"sequence_id":key},options)
            self.assertEqual(errors,[])
            self.assertEqual(result["selected_source_ids"],["ABCDEFGHI"[i] for i in seq])
            self.assertEqual([(v["weight"],v["start_fraction"]) for v in result["edit_plan"]],list(profile))
        row["causality_links"]=links[:2]
        for change in ({"segments":[{"weight":0}]},{"edit_plan":[]},{"sequence_id":"S7"},
                       {"sequence_id":None},{"concept":""},{"same_artistic_language":False}):
            self.assertIsNone(selected_cut({**row,**change},options)[0])
        self.assertIsNone(selected_cut({"decision":"unknown"},options)[0])

    def test_plan_prompt_includes_title_before_build(self):
        calls=[]
        class Review:
            def request(self,prompt,images):
                calls.append(prompt)
                row=dict(decision="accept",sequence_id="S1",concept=OBS,brand_connection=OBS,
                    feasible_plan=OBS,catalog_comparison=OBS,same_artistic_language=True,no_duplicate_story_or_scene=True,
                    causality_links=[{"link":"Видимое действие связывает первый кадр со вторым.","strength":"strong"}])
                return row,{"reviewer_ref":"fixture"}
        by={0:{"roles":["resolution"],"observation":OBS},1:{"roles":["hook"],"observation":OBS}}
        choose_video_plan(Review(),[],by,[0,1],[(1,0)],["a","b"],"brief","history","ref","ad",
                          plan_title="Первый свет",plan_subtitle="Тихое утро",plan_brand="Твое пространство")
        self.assertIn("Первый свет",calls[0])
        self.assertIn("Тихое утро",calls[0])
        self.assertIn("Твое пространство",calls[0])

    def test_plan_797_retry_on_same_sources(self):
        calls=[]
        class Review:
            def request(self,prompt,images):
                calls.append(images)
                row=dict(decision="accept",sequence_id="S2",concept=OBS,brand_connection=OBS,
                    feasible_plan=OBS,catalog_comparison=OBS,same_artistic_language=True,no_duplicate_story_or_scene=True,
                    causality_links=[{"link":"Видимое действие связывает первый кадр со вторым.","strength":"strong"}])
                if len(calls)==1:row["segments"]=[{"weight":0}]
                return row,{"reviewer_ref":"test"}
        by={0:{"roles":["resolution"],"observation":OBS},1:{"roles":["hook"],"observation":OBS}}
        plan,_,seq=choose_video_plan(Review(),[],by,[0,1],[(1,0)],["a","b"],"brief","history","ref","ad")
        self.assertEqual(calls,[["a","b"],["a","b"]])
        self.assertEqual(seq,[1,0])
        self.assertEqual(plan["edit_plan"][0],{"id":"B","weight":4,"start_fraction":.4})

    def test_video_metadata_rank_prioritizes_relevant_before_crop(self):
        from licensed_media import rank_video_candidates
        clips=self.sources("video")
        clips[0].title="Unrelated kitchen jar";clips[0].width=1080;clips[0].height=1920
        clips[1].title="Forest morning sun";clips[1].width=1920;clips[1].height=1080
        self.assertIs(rank_video_candidates(clips,"forest morning")[0],clips[1])

    def test_video_plan_invalid_retries_same_images_without_new_search(self):
        class Review:
            def __init__(self):self.calls=[]
            def request(self,prompt,images):
                self.calls.append((prompt,list(images)))
                return {"decision":"unknown","reason":"No verified complete answer."},{"reviewer_ref":"fixture"}
        r=Review()
        rows={0:{"roles":["hook"],"observation":OBS},1:{"roles":["resolution"],"observation":OBS}}
        with self.assertRaisesRegex(ReviewServiceUnavailable,"сценарный допуск"):
            choose_video_plan(r,[],rows,[0,1],[(0,1)],["frame-A","frame-B"],"owner brief","history","ref","ad")
        self.assertEqual(len(r.calls),2)
        self.assertEqual(r.calls[0][1],r.calls[1][1])
        self.assertIn("independent_review_unknown",r.calls[1][0])
        self.assertNotIn("crop_anchor",r.calls[0][0])

    def test_plan_art_decision_approves_before_export_and_blocks_defect(self):
        board=self.work/"board.png";title=self.work/"title.png"
        Image.new("RGB",(600,900),"blue").save(board);Image.new("RGB",(540,960),"green").save(title)
        pre={k:OBS for k in ("concept","brand_connection","feasible_plan","catalog_comparison")}
        pre["edit_plan"]=[{"weight":3,"start_fraction":0},{"weight":7,"start_fraction":.5}]
        candidates=[SimpleNamespace(local_path=self.work/"a"),SimpleNamespace(local_path=self.work/"b")]
        good=art("video");good.update(text_visible=True,visible_title="Первый свет")
        good["artistic_scores"]["typography"]=9
        class Approve:
            def request(self,prompt,images):
                assert len(images)==2 and "раскадровка" in prompt
                return good,{"reviewer_ref":"plan-ok","model":"mock","usage":{}}
        from unittest.mock import patch
        with patch("media_production.reel_plan_preview",return_value={"storyboard":str(board),"title":str(title)}):
            art_row,preview=review_reel_plan_art(Approve(),pre,candidates,[0,1],self.work,"brief",
                                                 "caption","history","reference","Первый свет","","")
        self.assertEqual(art_row["decision_stage"],"plan")
        self.assertEqual(art_row["reviewer_ref"],"plan-ok")
        self.assertEqual(preview["plan_sha256"],art_row["reviewed_plan_sha256"])
        bad={**good,"critical_defects":1,"passed":False,"issues":["Видимый дефект"]}
        class Reject:
            def request(self,prompt,images):
                return bad,{"reviewer_ref":"plan-no","model":"mock","usage":{}}
        with patch("media_production.reel_plan_preview",return_value={"storyboard":str(board),"title":str(title)}):
            with self.assertRaises(PlanReviewRejected) as ctx:
                review_reel_plan_art(Reject(),pre,candidates,[0,1],self.work,"brief",
                                     "caption","history","reference","Первый свет","","")
        exc=ctx.exception
        self.assertEqual(exc.stage,"plan_art")
        self.assertEqual(exc.review,bad)
        self.assertEqual(exc.selected,[0,1])
        self.assertEqual(exc.plan,pre)
        self.assertEqual(exc.evidence,{"reviewer_ref":"plan-no","model":"mock","usage":{}})
        self.assertEqual(exc.plan_preview["plan_sha256"],preview["plan_sha256"])

    def test_montage_mode_accepts_transition_only_clips(self):
        clips=[]
        for i in range(2):
            p=self.work/f"montage{i}.mp4";p.write_bytes(f"fixture-{i}".encode())
            clips.append(SimpleNamespace(local_path=p,sha256=exact_hash(p),page_url=f"https://example.com/{i}",provider="pexels"))
        cached={i:{"usable":True,"real_camera":True,"third_party_rights_risk":False,"roles":["transition"],
                   "source_sha256":clips[i].sha256,"observation":OBS} for i in range(2)}
        class Reviewer:
            def request(self,prompt,images):
                self.prompt=prompt
                return {"decision":"accept","sequence_id":"S1","concept":OBS,"brand_connection":OBS,
                        "feasible_plan":OBS,"catalog_comparison":OBS,"same_artistic_language":True,
                        "no_duplicate_story_or_scene":True,
                        "causality_links":[{"link":"Видимый переход между двумя кадрами.","strength":"strong"}]},{"reviewer_ref":"fixture"}
        reviewer=Reviewer()
        from unittest.mock import patch
        with patch("media_production.source_view",return_value="fixture-packet"):
            _,_,_,_,selected=preflight(reviewer,clips,"brief","history","ref",self.work,"video","organic",
                                       cached_inspections=cached,plan_mode="montage")
        self.assertEqual(selected,[0,1])
        self.assertIn("АТМОСФЕРНЫЙ МОНТАЖ",reviewer.prompt)
        self.assertIn("causality_links",reviewer.prompt)

    def test_video_plan_actual_rejection_is_artistic_not_source_exhaustion(self):
        class Review:
            def request(self,prompt,images):
                return {"decision":"reject","reason":"Different lighting and no visual transition between scenes."},{"reviewer_ref":"fixture"}
        rows={0:{"roles":["hook"],"observation":OBS},1:{"roles":["resolution"],"observation":OBS}}
        with self.assertRaises(PlanReviewRejected) as ctx:
            choose_video_plan(Review(),[],rows,[0,1],[(0,1)],["frame-A","frame-B"],"owner brief","history","ref","ad")
        self.assertEqual(ctx.exception.stage,"plan_review")
        self.assertEqual(ctx.exception.review["reason"],"Different lighting and no visual transition between scenes.")

    def test_each_source_is_inspected_separately_and_rejected_alternative_is_documented(self):
        candidates=self.sources("photo")
        for i,c in enumerate(candidates):
            p=self.work/f"source{i}.png";Image.new("RGB",(1000,1200),"red" if i==0 else "blue").save(p);c.local_path=str(p)
        class Reviewer:
            def __init__(self):self.n=0
            def request(self,prompt,images):
                self.n+=1
                ev={"reviewer_ref":"fixture-"+str(self.n),"model":"mock","usage":{}}
                if self.n<=2:
                    assert len(images)==1
                    return {"inspected":True,"usable":self.n==1,"real_camera":True,"third_party_rights_risk":False,"observation":OBS},ev
                assert len(images)==1
                return {"passed":True,"same_artistic_language":True,"no_duplicate_story_or_scene":True,"selected_source_ids":["A"],"crop_anchor":"center","color_grade":"neutral","feasible_plan":OBS,"catalog_comparison":OBS},ev
        reviewer=Reviewer()
        _,_,rows,usable,selected=preflight(reviewer,candidates,"fixture","history","reference",self.work,"photo","organic")
        self.assertEqual(reviewer.n,3);self.assertEqual(usable,[0]);self.assertEqual(selected,[0])
        self.assertFalse(rows[1]["usable"]);self.assertEqual(rows[0]["source_sha256"],candidates[0].sha256)
    def test_retry_excludes_rejected_photo_and_reuses_exact_inspections(self):
        candidates=self.sources("photo")
        cached={}
        for i,c in enumerate(candidates):
            p=self.work/f"retry{i}.png";Image.new("RGB",(1000,1200),"red" if i==0 else "blue").save(p);c.local_path=str(p);c.sha256=exact_hash(p)
            cached[i]={"usable":True,"real_camera":True,"third_party_rights_risk":False,"source_sha256":c.sha256,"observation":OBS}
        class Reviewer:
            def request(self,prompt,images):
                assert len(images)==1
                return {"passed":True,"same_artistic_language":True,"no_duplicate_story_or_scene":True,"selected_source_ids":["B"],"crop_anchor":"left","color_grade":"soft","feasible_plan":OBS,"catalog_comparison":OBS},{"reviewer_ref":"mock","model":"mock","usage":{}}
        _,_,_,_,selected=preflight(Reviewer(),candidates,"fixture","history","reference",self.work,"photo","organic",excluded_sequences=[[0]],cached_inspections=cached)
        self.assertEqual(selected,[1])
    def test_final_photo_single_view_and_all_details(self):
        path=self.work/"final.png";Image.new("RGB",(1080,1350),"blue").save(path)
        class Reviewer:
            def __init__(self):self.calls=0
            def request(self,prompt,images):
                assert len(images)==1
                self.calls+=1
                if self.calls==1:
                    d=art("photo");d["artistic_scores"]={};return d,{"reviewer_ref":"bad"}
                if self.calls==2:return art("photo"),{"reviewer_ref":"art","model":"mock"}
                return {"inspected":True,"passed":True,"critical_defects":0,"issues":[],"observation":OBS},{"reviewer_ref":"detail-"+str(self.calls),"model":"mock"}
        reviewer=Reviewer()
        result=review_photo(path,reviewer,"fixture","caption","history","ref")
        self.assertEqual(reviewer.calls,7);self.assertEqual(len(result["detail_inspections"]),5)
        self.assertEqual(result["reviewed_sha256"],exact_hash(path))
    def test_five_photo_candidates_keep_unused_alternatives(self):
        candidates=self.sources("photo")+self.sources("photo")+self.sources("photo")[:1]
        cached={}
        for i,c in enumerate(candidates):
            p=self.work/f"five{i}.png";Image.new("RGB",(1000,1200),(i*40,20,100)).save(p);c.local_path=str(p);c.sha256=exact_hash(p)
            cached[i]={"usable":True,"real_camera":True,"third_party_rights_risk":False,"source_sha256":c.sha256,"observation":OBS}
        class Reviewer:
            def request(self,prompt,images):
                assert len(images)==3
                return {"passed":True,"same_artistic_language":True,"no_duplicate_story_or_scene":True,"selected_source_ids":["E"],"crop_anchor":"center","color_grade":"neutral","feasible_plan":OBS,"catalog_comparison":OBS},{"reviewer_ref":"mock","model":"mock","usage":{}}
        _,_,_,_,selected=preflight(Reviewer(),candidates,"fixture","history","reference",self.work,"photo","organic",excluded_sequences=[[0],[1]],cached_inspections=cached)
        self.assertEqual(selected,[4])
    def test_missing_inspection_still_blocks(self):
        candidates=self.sources("photo")
        for i,c in enumerate(candidates):
            p=self.work/f"source{i}.png";Image.new("RGB",(1000,1200),"red").save(p);c.local_path=str(p)
        class BadReviewer:
            def request(self,prompt,images):
                return {"inspected":False,"usable":True,"real_camera":True,"third_party_rights_risk":False,"observation":OBS},{"reviewer_ref":"mock","model":"mock","usage":{}}
        with self.assertRaises(RuntimeError):
            preflight(BadReviewer(),candidates,"fixture","history","reference",self.work,"photo","organic")
    def test_no_local_or_scraped_license(self):
        c=self.sources("photo")[0];c.provider="local_pexels_scenes"
        with self.assertRaises(RuntimeError):select_license(c)
    def test_license_url_host(self):
        c=self.sources("photo")[0];c.download_url="https://untrusted.example/fixture.jpg"
        with self.assertRaises(RuntimeError):select_license(c)
import tempfile
import unittest
from unittest.mock import Mock, patch
from pathlib import Path
from types import SimpleNamespace
from stock_media import StockAggregator, StockCandidate
from licensed_media import select_license, SourceExhausted, SourceExhausted, verified_photo_dimensions
from media_production import prepare_media, retry_stock_queries

CC0="https://creativecommons.org/publicdomain/zero/1.0/"
def candidate(provider="stocksnap"):
    if provider=="stocksnap":
        page="https://stocksnap.io/photo/winter-ABCDEFGHIJ"
        download="https://cdn.stocksnap.io/img-thumbs/960w/ABCDEFGHIJ.jpg"
    elif provider=="flickr":
        page="https://www.flickr.com/photos/testauthor/1234567890/"
        download="https://live.staticflickr.com/1234/1234567890_test_b.jpg"
    else:
        page="https://wordpress.org/photos/photo/123abcdef/"
        download="https://pd.w.org/2024/12/123abcdef.jpg"
    return StockCandidate(provider,"photo","Winter scene",page,download,"CC0 1.0","Test Author",sha256="a"*64,license_url=CC0)

class PhotoSourceTests(unittest.TestCase):
    def test_openverse_filters_providers_and_licenses(self):
        for provider in ("stocksnap","wordpress","flickr"):
            c=candidate(provider)
            item={"provider":provider,"source":provider,"license":"cc0","license_version":"1.0","license_url":CC0,
                  "foreign_landing_url":c.page_url,"url":c.download_url,"creator":c.author,"title":c.title,"width":1000,"height":1300}
            session=Mock()
            session.get.return_value=Mock(status_code=200)
            session.get.return_value.json.return_value={"results":[item,{**item,"license":"by-nc"},{**item,"source":"wrong"},{**item,"title":"AI-generated winter"}]}
            stock=StockAggregator(session=session,pixabay_key="",pexels_key="",unsplash_key="")
            found=getattr(stock,"_search_"+provider)("winter forest","photo")
            self.assertEqual(len(found),1)
            self.assertEqual(found[0].page_url,c.page_url)
            self.assertEqual(session.get.call_args.kwargs["params"]["source"],provider)
    def test_upstream_item_and_license_are_required(self):
        for provider in ("stocksnap","wordpress","flickr"):
            c=candidate(provider)
            session=Mock()
            session.get.return_value=Mock(status_code=200,text='<p>Test Author</p><p>CC0</p><a href="/download/ABCDEFGHIJ">Download</a>')
            self.assertEqual(select_license(c,session),CC0)
            session.get.return_value.text="<p>Unrelated creator</p><p>CC0</p>"
            with self.assertRaises(RuntimeError):select_license(c,session)
            c.download_url=c.download_url.replace("ABCDEFGHIJ","wrong").replace("123abcdef","wrong").replace("1234567890","wrong")
            with self.assertRaises(RuntimeError):select_license(c,session)
    def test_thumbnail_cannot_be_used_as_original(self):
        c=candidate();session=Mock()
        session.get.return_value=Mock(status_code=200,text="<p>Test Author</p><p>CC0</p>")
        with self.assertRaisesRegex(RuntimeError,"полноразмерный оригинал"):select_license(c,session)
    def test_actual_decoded_dimensions(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"test.png";Image.new("RGB",(960,540)).save(p)
            with self.assertRaises(RuntimeError):verified_photo_dimensions(p)
            Image.new("RGB",(1080,1350)).save(p)
            self.assertEqual(verified_photo_dimensions(p),(1080,1350))
    def test_query_variants_preserve_subject(self):
        q=["quiet winter morning","cinematic forest trail","calm window light"]
        self.assertEqual(retry_stock_queries(q,1),["winter morning","forest trail","window light"])
    def run_retry(self,allsourcesfail):
        tracker=Mock();tracker.remaining_run_tokens.return_value=9000
        runner=SimpleNamespace(stock=Mock(),d1=Mock(),router=SimpleNamespace(tracker=tracker))
        route={"kind":"photo","concept":"Detailed concept for test only","brand_connection":"Detailed brand relation for test only","visual_title":"Первый свет","stock_queries":["quiet winter morning","cinematic forest trail"]}
        old=candidate()
        new=candidate("wordpress");new.sha256="b"*64
        batches=Mock(side_effect=SourceExhausted("No rights-verified files",[old])) if allsourcesfail else Mock(side_effect=[([old],[]),([new],[])])
        review=Mock(side_effect=[SourceExhausted("No suitable images",[old]),RuntimeError("test stop before production")])
        with tempfile.TemporaryDirectory() as directory, patch.multiple("media_production",env=lambda k,*_:{"GITHUB_ACTIONS":"true","GITHUB_REF_NAME":"main"}.get(k,""),checkpoint=Mock(),run_cli=Mock(),benchmark=Mock(return_value={}),CloudVisualReviewer=Mock(),acquire_verified=batches,preflight=review):
            with self.assertRaises(RuntimeError) as err:
                prepare_media(runner,987654321,"test-only","Подготовь рекламное изображение",route,"Fixture caption",None,Path(directory),validate_only=True)
        self.assertEqual(batches.call_count,3 if allsourcesfail else 2)
        first,second=batches.call_args_list[:2]
        self.assertNotEqual(first.args[1],second.args[1])
        self.assertIn(old.sha256,second.args[5])
        self.assertIn(old.page_url,second.args[6])
        self.assertEqual(second.kwargs["search_round"],1)
        if allsourcesfail:self.assertIn("Попытка 3",str(err.exception))
        else:self.assertEqual(review.call_count,2)
    def test_rejected_first_batch_searches_new_files(self):
        self.run_retry(False)
    def test_missing_sources_get_three_bounded_attempts(self):
        self.run_retry(True)

class QualityGateDiagnosticsTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.work=Path(self.tmp.name)
    def tearDown(self):
        self.tmp.cleanup()
    def video_candidate(self,name):
        path=self.work/(name+".mp4");path.write_bytes(name.encode())
        return StockCandidate("coverr","video","Morning walk",f"https://coverr.co/videos/{name}",
            f"https://cdn.coverr.co/videos/{name}/1080p.mp4","Coverr Free License","Coverr",
            local_path=str(path),sha256=exact_hash(path),origin_verified=True)

    def test_source_view_reports_resolution_and_duration_separately(self):
        candidate=self.video_candidate("bad")
        with patch("media_production.probe_video",return_value={"duration":2.5,"width":640,"height":360}):
            with self.assertRaises(SourceQualityRejected) as err:
                source_view(candidate,self.work)
        message=str(err.exception)
        self.assertIn("разрешение 640×360",message)
        self.assertIn("длительность 2.50 с",message)
        self.assertIn("провайдер=coverr",message)
        self.assertIn("https://coverr.co/videos/bad",message)
        self.assertEqual((candidate.width,candidate.height),(640,360))
        self.assertAlmostEqual(candidate.duration,2.5)

    def test_preflight_marks_quality_rejection_and_continues(self):
        candidates=[self.video_candidate("one"),self.video_candidate("two"),self.video_candidate("three")]
        cached={
            0:{"usable":True,"real_camera":True,"third_party_rights_risk":False,"roles":["hook"],"source_sha256":candidates[0].sha256,"observation":OBS},
            1:{"usable":True,"real_camera":True,"third_party_rights_risk":False,"roles":["resolution"],"source_sha256":candidates[1].sha256,"observation":OBS},
        }
        class PlanReviewer:
            def request(self,prompt,images):
                return {"decision":"accept","sequence_id":"S1","concept":OBS,"brand_connection":OBS,
                        "feasible_plan":OBS,"catalog_comparison":OBS,"same_artistic_language":True,
                        "no_duplicate_story_or_scene":True,
                        "causality_links":[{"link":"Видимое действие связывает первый кадр со вторым.","strength":"strong"}]},{"reviewer_ref":"fixture","model":"mock","usage":{}}
        def fake_source_view(candidate,work):
            if candidate is candidates[2]:
                raise SourceQualityRejected(candidate,{"duration":2.0,"width":640,"height":360},
                                            ["длительность 2.00 с < 3 с","разрешение 640×360; короткая сторона < 540"])
            return "fixture-image"
        with patch("media_production.source_view",side_effect=fake_source_view):
            _,_,rows,usable,selected=preflight(PlanReviewer(),candidates,"brief","history","ref",self.work,
                                               "video","organic",cached_inspections=cached)
        self.assertEqual(usable,[0,1])
        self.assertEqual(selected,[0,1])
        self.assertTrue(rows[2]["quality_rejected"])
        self.assertIn("разрешение",rows[2]["quality_condition"])
        self.assertIn("длительность",rows[2]["quality_condition"])

    def test_too_few_good_clips_raise_source_exhausted_with_details(self):
        candidates=[self.video_candidate("keep"),self.video_candidate("drop")]
        cached={0:{"usable":True,"real_camera":True,"third_party_rights_risk":False,"roles":["hook"],
                   "source_sha256":candidates[0].sha256,"observation":OBS}}
        def fake_source_view(candidate,work):
            if candidate is candidates[1]:
                raise SourceQualityRejected(candidate,{"duration":5.0,"width":640,"height":360},
                                            ["разрешение 640×360; короткая сторона < 540"])
            return "fixture-image"
        with patch("media_production.source_view",side_effect=fake_source_view):
            with self.assertRaises(SourceExhausted) as err:
                preflight(object(),candidates,"brief","history","ref",self.work,"video","organic",
                         cached_inspections=cached)
        self.assertIn("Технический брак клипов",str(err.exception))
        self.assertIn("разрешение",str(err.exception))
        self.assertTrue(err.exception.inspections[1]["quality_rejected"])


class PreDownloadFilterTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.work=Path(self.tmp.name)
    def tearDown(self):
        self.tmp.cleanup()
    def test_acquire_verified_skips_low_resolution_before_download(self):
        bad=StockCandidate("pixabay","video","Morning walk","https://pixabay.com/videos/id-3/",
            "https://cdn.pixabay.com/video/2020/01/01/3-1_medium.mp4","Pixabay Content License","Fixture",
            width=640,height=360,duration=5.0,origin_verified=True)
        pexels=StockCandidate("pexels","video","Person walking","https://www.pexels.com/video/good-1/",
            "https://videos.pexels.com/video-files/1/1.mp4","Pexels License","Fixture",width=720,height=1280,
            duration=8.0,origin_verified=True)
        mixkit=StockCandidate("mixkit","video","City walk","https://mixkit.co/free-stock-video/good-2/",
            "https://assets.mixkit.co/videos/2/2-1080.mp4","Mixkit Stock Video Free License","mixkit",
            width=1920,height=1080,duration=8.0,origin_verified=True)
        session=Mock()
        stock=StockAggregator(session=session,pixabay_key="key",pexels_key="key",unsplash_key="")
        def cache(st,provider,q,kind):
            return {"pixabay":[bad],"pexels":[pexels],"mixkit":[mixkit]}.get(provider,[]),False
        downloaded=[]
        def download(url,kind,dest_dir,stem,**kwargs):
            path=Path(dest_dir)/(stem+".mp4");path.write_bytes(url.encode());downloaded.append(url)
            return path,hashlib.sha256(url.encode()).hexdigest(),path.stat().st_size
        with patch("licensed_media._cache_api",side_effect=cache),patch("licensed_media.download_stock_file",side_effect=download):
            found,records=acquire_verified(stock,["morning walk"],"video",self.work,lambda:None,video_limit=5)
        self.assertEqual({candidate.provider for candidate in found},{"pexels","mixkit"})
        self.assertEqual(len(downloaded),2)
        self.assertNotIn(bad.download_url,downloaded)
        reasons=[row["reason"] for rec in records if rec["provider"]=="pixabay" for row in rec["candidates"]]
        self.assertTrue(any("Отбраковано до загрузки" in reason and "разрешение" in reason for reason in reasons))


if __name__=="__main__":unittest.main()
