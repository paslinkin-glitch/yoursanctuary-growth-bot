import json, os, tempfile, unittest
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import Mock, patch
from reel_learning import Memory, target, causes
from cloud_visual_qa import VideoReviewRejected, review_temporal_packet, exact_hash
import media_production as mp

class Recovery(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)

    def memory(self,i):
        return Memory(i,self.root/"lessons",self.root)

    def _video_files(self,prefix,count):
        files=[]
        for i in range(count):
            p=self.root/f"{prefix}{i}"
            p.write_text(f"{prefix}-{i}")
            files.append(Obj(local_path=p,sha256=exact_hash(p),page_url=f"https://example.com/{prefix}/{i}",
                             download_url=f"https://example.com/download/{prefix}/{i}"))
        return files

    def _video_runner(self):
        runner=Mock()
        runner.d1.pause_state.return_value={"paused":0}
        runner.started_at_ms=10**15
        runner.router.tracker.remaining_run_tokens.return_value=100000
        runner.router.tracker.remaining_daily_tokens.return_value=100000
        runner.router.tracker.ensure_available.return_value=None
        return runner

    def test_historical_multicause(self):
        (self.root/"task-11.json").write_text(json.dumps({"reason":"Попытка 1, логотип. Попытка 2, смена сцены и фокуса при монтаже"}))
        m=self.memory(12)
        self.assertTrue({"rights","focus","cut"}<=set(m.counts))
        self.assertIn("обуви",m.guidance())
        self.assertNotEqual(causes("новый сбой"),causes("другая проблема"))

    def test_failed_strategy_changes_next_job(self):
        m=self.memory(1)
        self.assertEqual(m.record("размытие","review",["recut","replace"]),"recut")
        m.outcome("fail")
        self.assertEqual(self.memory(2).record("размытие","review",["recut","replace"]),"replace")

    def test_logo_and_preservation(self):
        m=self.memory(4)
        m.record("логотип","review",["replace"],source="B")
        by={i:dict(source_sha256=x) for i,x in enumerate("ABCDE")}
        self.assertEqual(self.memory(5).filter([(0,1,2),(0,3,2),(3,4,2)],by,[0,1,2]),[(0,3,2)])

    def test_frame_location(self):
        reviewer=Mock(spec=["request"])
        reviewer.request.return_value=({"frames":[dict(frame=5,status="defect",observation="размытие фокуса всего изображения")]},{})
        with self.assertRaises(VideoReviewRejected) as ctx:
            review_temporal_packet(reviewer,"check",list("abcde"),label="critical",numbers=[1,2,106,107,108])
        self.assertEqual(ctx.exception.frame_number,108)
        self.assertEqual(target(ctx.exception,dict(cut_times=[3.6]),[2,3]),1)

    def test_second_rejection_stops_before_a_third_review(self):
        files=[]
        for i in range(5):
            p=self.root/f"clip{i}"
            p.write_text(str(i))
            files.append(Obj(local_path=p,sha256=exact_hash(p),page_url=str(i),download_url=str(i)))
        runner=Mock()
        runner.d1.pause_state.return_value={"paused":0}
        runner.started_at_ms=10**15
        runner.router.tracker.remaining_run_tokens.return_value=100000
        runner.router.tracker.remaining_daily_tokens.return_value=100000
        exports=[]
        def render(paths,path,*a,**kw):
            exports.append((paths,kw["edit_plan"]))
            path.write_text(str(len(exports)))
            return dict(cut_times=[4],continuity={},editorial_timeline=[])
        def plan(*a,**kw):
            by={i:dict(source_sha256=c.sha256,roles=["hook","resolution"]) for i,c in enumerate(files)}
            seq=kw["memory"].filter([(0,i) for i in range(1,5)],by,kw["anchor"])[0]
            return (dict(feasible_plan="Монтаж проверенных сцен",concept="Подробный сценарий",brand_connection="Подробная связь с проектом",edit_plan=[dict(start_fraction=.2) for _ in range(2)]),{},by,list(by),list(seq))
        review=Mock(side_effect=[VideoReviewRejected("размытие фокуса",125) for _ in range(5)]+[{"status":"pass"}])
        with patch.dict(os.environ,GITHUB_ACTIONS="true",GITHUB_REF_NAME="main"),patch.multiple(mp,
            acquire_verified=Mock(return_value=(files,[])),build_video_reel=render,review_video=review,
            review_reel_plan_art=Mock(return_value=({"design_verdict":"pass","passed":True},{"plan_sha256":"c"*64})),
            preflight=plan,luma_metrics=Mock(return_value={}),run_cli=Mock(),construct_receipt=Mock(return_value=({}, {},files))):
            with self.assertRaises(RuntimeError):
                mp.prepare_media(runner,900002,"fixture","Сделай рилс",dict(kind="video",concept="Подробная концепция",brand_connection="Подробная связь с проектом",stock_queries=["forest"],visual_title="Тихое утро"),"caption",{},self.root,validate_only=True)
        self.assertEqual(len(exports),2)
        self.assertEqual(review.call_count,2)
        self.assertTrue(all(e[0][0]==files[0].local_path for e in exports))

    def test_final_brand_check_reworks_same_footage_after_artistic_pass(self):
        files=[]
        for i in range(2):
            path=self.root/f"footage{i}"
            path.write_text(str(i))
            files.append(Obj(local_path=path,sha256=exact_hash(path),page_url=str(i),download_url=str(i)))
        runner=Mock()
        runner.d1.pause_state.return_value={"paused":0}
        runner.started_at_ms=10**15
        runner.router.tracker.remaining_run_tokens.return_value=100000
        runner.router.tracker.remaining_daily_tokens.return_value=100000
        revisions=[]
        paths=[]
        def render(clips,path,*a,**kwargs):
            revisions.append(kwargs["typography_revision"])
            paths.append(list(clips))
            path.write_text(f"export {len(revisions)}")
            return dict(cut_times=[4],continuity={},editorial_timeline=[],title_bbox_pct=[10,20,40,10])
        plan=Mock(return_value=(dict(feasible_plan="Монтаж проверенных сцен",concept="Подробный сценарий",brand_connection="Подробная связь с проектом",edit_plan=[dict(start_fraction=.2) for _ in range(2)]),{},
             {i:dict(source_sha256=c.sha256,roles=["hook","resolution"]) for i,c in enumerate(files)},[0,1],[0,1]))
        def review(path,*a,**kwargs):
            self.assertEqual(kwargs["expected_brand"],"Твое пространство")
            return {"status":"pass","reviewed_sha256":exact_hash(path),"text_visible":True,
                    "public_name_visible":len(revisions)>=2,"public_name":"Твое пространство" if len(revisions)>=2 else None}
        actual=mp.construct_receipt
        def receipt(*args,**kwargs):
            if len(revisions)<2:return actual(*args,**kwargs)
            return {},{},files
        with patch.dict(os.environ,GITHUB_ACTIONS="true",GITHUB_REF_NAME="main"),patch.multiple(mp,
            acquire_verified=Mock(return_value=(files,[])),build_video_reel=render,review_video=Mock(side_effect=review),
            review_reel_plan_art=Mock(return_value=({"design_verdict":"pass","passed":True},{"plan_sha256":"c"*64})),
            preflight=plan,luma_metrics=Mock(return_value={}),run_cli=Mock(),construct_receipt=Mock(side_effect=receipt)):
            out=mp.prepare_media(runner,900003,"fixture","Сделай рекламный рилс",dict(kind="video",concept="Подробная концепция",brand_connection="Подробная связь с проектом",stock_queries=["forest"],visual_title="Время выдохнуть"),"caption",{},self.root,validate_only=True)
        self.assertEqual(revisions,[0,1])
        self.assertEqual(plan.call_count,1)
        self.assertEqual(paths,[paths[0]]*2)
        self.assertEqual(out["attempt"],1)
        self.assertEqual([r["action"] for r in out["production_stages"]["recovery"]],["strengthen_typography"])

    def test_reel_blocker_owner_message_contains_attempts_and_scores(self):
        record={"stage":"plan_art","details":"Сцены не связаны общей причиной.",
                "reason":"План отклонён","review":{"artistic_scores":{"meaning":6,"dramaturgy":3}}}
        blocker=mp.build_reel_blocker(123,stop_reason="search_limit",reason="fixture",
            plan_mode="story",search_rounds=3,plan_attempts=4,render_attempts=0,
            plan_rejections=[record],recovery=[],rejected=[],searches=[])
        self.assertIsInstance(blocker,mp.ReelBlocked)
        self.assertIn("поисковых циклов 3",blocker.owner_message)
        self.assertIn("связность сюжета 3",blocker.owner_message)
        self.assertIn("Сцены не связаны",blocker.owner_message)
        self.assertEqual(blocker.summary["plan_rejections"][0]["stage"],"plan_art")

    def test_budget_exhaustion_raises_reel_blocked_with_summary(self):
        files=self._video_files("budget",2)
        runner=self._video_runner()
        with patch.dict(os.environ,GITHUB_ACTIONS="true",GITHUB_REF_NAME="main"),patch.multiple(mp,
            acquire_verified=Mock(return_value=(files,[])),
            preflight=Mock(side_effect=mp.TokenBudgetExceeded("fixture budget")),
            build_video_reel=Mock(),review_video=Mock(),review_reel_plan_art=Mock(),
            luma_metrics=Mock(return_value={}),run_cli=Mock(),benchmark=Mock(return_value={}),
            construct_receipt=Mock()):
            with self.assertRaises(mp.ReelBlocked) as ctx:
                mp.prepare_media(runner,900212,"fixture","Сделай рилс",dict(kind="video",
                    concept="Подробная концепция для проверки",brand_connection="Подробная связь с проектом",
                    stock_queries=["forest"],visual_title="Тихое утро"),"caption",{},self.root,validate_only=True)
        summary=ctx.exception.summary
        self.assertEqual(summary["stop_reason"],"budget")
        self.assertEqual(summary["attempts"]["search_rounds"],1)
        self.assertEqual(summary["attempts"]["plan_attempts"],1)
        self.assertIn("исчерпан бюджет",ctx.exception.owner_message)

    def test_montage_fallback_after_two_story_search_cycles(self):
        first=self._video_files("montage-a",2)
        second=self._video_files("montage-b",2)
        allfiles=first+second
        runner=self._video_runner()
        plan_calls=[];search_calls=[];art_calls=[]
        def acquire(*args,**kwargs):
            search_calls.append(kwargs.get("search_round"))
            return (first if len(search_calls)==1 else second),[]
        def plan(*args,**kwargs):
            plan_calls.append(kwargs)
            by={i:dict(source_sha256=c.sha256,roles=["transition"],
                        observation="Visible action fixture.") for i,c in enumerate(args[1])}
            if len(plan_calls)<3:
                raise mp.PlanReviewRejected("Предварительный художественный отбор: сцены не связаны",
                    stage="plan_review",review={"decision":"reject","reason":"Сцены не связаны общей причиной."},
                    inspections=by)
            selected=[0,1]
            pre=dict(feasible_plan="Атмосферный монтаж проверенных клипов для теста.",
                     concept="Одна эмоция и видимое изменение состояния в проверенном материале.",
                     brand_connection="Связь с продуктом через ощущение тишины и остановки.",
                     edit_plan=[dict(weight=3,start_fraction=0),dict(weight=7,start_fraction=.5)],
                     sequence_id="S1",causality_links=[{"link":"Видимый переход связывает два кадра.","strength":"strong"}])
            return pre,{"reviewer_ref":"plan-fixture"},{i:by[i] for i in selected},list(range(len(args[1]))),selected
        def art(*args,**kwargs):
            art_calls.append(kwargs)
            return ({"design_verdict":"pass","passed":True,"decision_stage":"plan"},{"plan_sha256":"m"*64})
        def render(clips,path,*args,**kwargs):
            path.write_text("export")
            return dict(cut_times=[4],continuity={},editorial_timeline=[])
        with patch.dict(os.environ,GITHUB_ACTIONS="true",GITHUB_REF_NAME="main"),patch.multiple(mp,
            acquire_verified=acquire,build_video_reel=render,
            review_video=Mock(return_value={"status":"pass"}),review_reel_plan_art=art,
            preflight=plan,luma_metrics=Mock(return_value={}),run_cli=Mock(),benchmark=Mock(return_value={}),
            construct_receipt=Mock(return_value=({},{},allfiles))):
            out=mp.prepare_media(runner,900213,"fixture","Сделай рилс",dict(kind="video",
                concept="Подробная концепция для проверки",brand_connection="Подробная связь с проектом",
                stock_queries=["forest"],visual_title="Тихое утро"),"caption",{},self.root,validate_only=True)
        self.assertEqual(search_calls,[0,1])
        self.assertEqual([c.get("plan_mode") for c in plan_calls],["story","story","montage"])
        self.assertEqual(art_calls[0]["plan_mode"],"montage")
        self.assertEqual(out["production_stages"]["plan_mode"],"montage")
        self.assertEqual(out["production_stages"]["stock_search_rounds"],2)
        self.assertEqual(out["production_stages"]["plan_attempts"],3)
        self.assertEqual(len(out["production_stages"]["plan_rejections"]),2)
        self.assertTrue(any(r.get("action")=="montage_fallback" for r in out["production_stages"]["recovery"]))

    def test_plan_art_rejection_replans_instead_of_stopping(self):
        files=self._video_files("plan-art",4)
        runner=self._video_runner()
        plan_calls=[];art_calls=[]
        def plan(*args,**kwargs):
            plan_calls.append(kwargs)
            selected=[0,1] if len(plan_calls)==1 else [2,3]
            by={i:dict(source_sha256=files[i].sha256,roles=["hook","resolution"],
                        observation="Visible action fixture.") for i in selected}
            pre=dict(feasible_plan="Связная последовательность проверенных клипов для теста.",
                     concept="Переход от действия к спокойному финалу в проверенном материале.",
                     brand_connection="Связь с продуктом через ощущение тишины и остановки.",
                     edit_plan=[dict(weight=3,start_fraction=0),dict(weight=7,start_fraction=.5)],
                     sequence_id="S1")
            return pre,{"reviewer_ref":"plan-fixture"},by,list(range(len(files))),selected
        def art(*args,**kwargs):
            art_calls.append(kwargs)
            if len(art_calls)==1:
                pre=args[1];selected=args[3]
                raise mp.PlanReviewRejected("План отклонён до сборки: Художественная оценка 1–4: dramaturgy",
                    stage="plan_art",plan=pre,selected=selected,
                    review={"artistic_scores":{"dramaturgy":3},
                            "individual_observations":{"dramaturgy":"Сцены не связаны общей причиной."},
                            "issues":[]},
                    evidence={"reviewer_ref":"art-fixture","model":"mock","usage":{}},low=["dramaturgy"],
                    plan_preview={"plan_sha256":"a"*64})
            return ({"design_verdict":"pass","passed":True,"decision_stage":"plan"},{"plan_sha256":"b"*64})
        def render(clips,path,*args,**kwargs):
            path.write_text("export")
            return dict(cut_times=[4],continuity={},editorial_timeline=[])
        with patch.dict(os.environ,GITHUB_ACTIONS="true",GITHUB_REF_NAME="main"),patch.multiple(mp,
            acquire_verified=Mock(return_value=(files,[])),build_video_reel=render,
            review_video=Mock(return_value={"status":"pass"}),review_reel_plan_art=art,
            preflight=plan,luma_metrics=Mock(return_value={}),run_cli=Mock(),benchmark=Mock(return_value={}),
            construct_receipt=Mock(return_value=({},{},files))):
            out=mp.prepare_media(runner,900210,"fixture","Сделай рилс",dict(kind="video",
                concept="Подробная концепция для проверки",brand_connection="Подробная связь с проектом",
                stock_queries=["forest"],visual_title="Тихое утро"),"caption",{},self.root,validate_only=True)
        self.assertEqual(len(plan_calls),2)
        self.assertEqual(plan_calls[1]["excluded_sequences"],[[0,1]])
        self.assertIn("dramaturgy",plan_calls[1]["planning_feedback"])
        self.assertIn("Сцены не связаны",plan_calls[1]["planning_feedback"])
        self.assertIn("dramaturgy",art_calls[1]["planning_feedback"])
        self.assertEqual(out["production_stages"]["plan_attempts"],2)
        self.assertEqual(out["production_stages"]["export_attempts"],1)
        self.assertEqual(out["production_stages"]["plan_rejections"][0]["stage"],"plan_art")
        self.assertEqual(out["production_stages"]["plan_rejections"][0]["low"],["dramaturgy"])

    def test_plan_review_rejection_requests_new_search_instead_of_stopping(self):
        first=self._video_files("plan-review-a",2)
        second=self._video_files("plan-review-b",2)
        runner=self._video_runner()
        plan_calls=[];search_calls=[]
        def acquire(*args,**kwargs):
            search_calls.append(kwargs.get("search_round"))
            return (first if len(search_calls)==1 else second),[]
        def plan(*args,**kwargs):
            plan_calls.append(kwargs)
            if len(plan_calls)==1:
                by={i:dict(source_sha256=c.sha256,roles=["hook","resolution"],
                            observation="Visible action fixture.") for i,c in enumerate(args[1])}
                raise mp.PlanReviewRejected("Предварительный художественный отбор: сцены не связаны",
                    stage="plan_review",review={"decision":"reject","reason":"Сцены не связаны общей причиной."},
                    inspections=by)
            selected=[2,3]
            by={i:dict(source_sha256=args[1][i].sha256,roles=["hook","resolution"],
                        observation="Visible action fixture.") for i in selected}
            pre=dict(feasible_plan="Связная последовательность проверенных клипов для теста.",
                     concept="Переход от действия к спокойному финалу в проверенном материале.",
                     brand_connection="Связь с продуктом через ощущение тишины и остановки.",
                     edit_plan=[dict(weight=3,start_fraction=0),dict(weight=7,start_fraction=.5)],
                     sequence_id="S1")
            return pre,{"reviewer_ref":"plan-fixture"},by,list(range(len(args[1]))),selected
        def render(clips,path,*args,**kwargs):
            path.write_text("export")
            return dict(cut_times=[4],continuity={},editorial_timeline=[])
        with patch.dict(os.environ,GITHUB_ACTIONS="true",GITHUB_REF_NAME="main"),patch.multiple(mp,
            acquire_verified=acquire,build_video_reel=render,
            review_video=Mock(return_value={"status":"pass"}),
            review_reel_plan_art=Mock(return_value=({"design_verdict":"pass","passed":True,
                                                     "decision_stage":"plan"},{"plan_sha256":"c"*64})),
            preflight=plan,luma_metrics=Mock(return_value={}),run_cli=Mock(),benchmark=Mock(return_value={}),
            construct_receipt=Mock(return_value=({},{},first+second))):
            out=mp.prepare_media(runner,900211,"fixture","Сделай рилс",dict(kind="video",
                concept="Подробная концепция для проверки",brand_connection="Подробная связь с проектом",
                stock_queries=["forest"],visual_title="Тихое утро"),"caption",{},self.root,validate_only=True)
        self.assertEqual(search_calls,[0,1])
        self.assertEqual(len(plan_calls),2)
        self.assertEqual(set(plan_calls[1]["cached_inspections"]),{0,1})
        self.assertIn("Сцены не связаны",plan_calls[1]["planning_feedback"])
        self.assertEqual(out["production_stages"]["plan_attempts"],2)
        self.assertEqual(out["production_stages"]["stock_search_rounds"],2)
        self.assertEqual(out["production_stages"]["plan_rejections"][0]["stage"],"plan_review")

    def test_brand_repair_does_not_turn_corrupt_evidence_into_pass(self):
        from cloud_visual_qa import VideoTypographyRejected
        (self.root/"fixture").write_bytes(b"actual export")
        with self.assertRaises(RuntimeError) as ctx:
            mp.construct_receipt("video",1,"draft","",self.root/"fixture",[],[],{},[],[],{}, {},
                {"status":"pass","reviewed_sha256":"wrong"}, {},{}, {},{}, "ad",0)
        self.assertNotIsInstance(ctx.exception,VideoTypographyRejected)

class BudgetAndHistory(unittest.TestCase):
    def test_preserve_explicit_duration_and_fit_default(self):
        from reel_control import choose_duration,reserve,admission
        amount=reserve(8,True,2)
        self.assertEqual(choose_duration(amount,None,True,2),9)
        self.assertEqual(choose_duration(amount,12,True,2),0)
        self.assertEqual(choose_duration(amount-1,None,True,2),0)
        self.assertEqual(choose_duration(80000,18,True,5),18)
        self.assertGreaterEqual(admission(12,False,2),60000)
        self.assertLessEqual(admission(8,True,3),80000)

    def test_history_prioritizes_only_feasible_choices(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            m=Memory(11,root/"lessons",root)
            m.accepted(3)
            m=Memory(12,root/"lessons",root)
            by={i:dict(source_sha256=str(i)) for i in range(4)}
            self.assertEqual(m.filter([(0,1),(0,2,1)],by)[0],(0,2,1))
            m.banned.add("2")
            self.assertEqual(m.filter([(0,1),(0,2,1)],by),[(0,1)])

    def test_visible_title_defect_targets_layout(self):
        from cloud_visual_qa import VideoTypographyRejected
        r=Mock(spec=["request"])
        r.request.return_value=({"frames":[dict(frame=1,status="defect",observation="Титр обрезан справа у края кадра")]},{})
        with self.assertRaises(VideoTypographyRejected):
            review_temporal_packet(r,"test",["a"],label="review",numbers=[0])
