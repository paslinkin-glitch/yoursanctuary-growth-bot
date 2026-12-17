from datetime import datetime, timezone
import json, tempfile, unittest, subprocess
from pathlib import Path
from agent_execution import requested_kind, task_order, reel_signal_context, analytics_report
from media_pipeline import reel_timeline, black_intervals, longest_clean_window, verify_video_continuity, VideoContinuityError

class ExecutionTests(unittest.TestCase):
    def test_priority(self):
        tasks=[{"prompt":"Напиши текст"},{"prompt":"Сделай фото"},{"prompt":"Подготовь Reels для охватов"},{"prompt":"Проанализируй Reels и удержание"}]
        self.assertEqual([requested_kind(t["prompt"]) for t in task_order(tasks)],["video","analytics","photo","text"])
    def test_legacy_control_not_text(self):
        self.assertEqual(requested_kind("❌ Другая 318525767"),"decision")
    def test_exact_timeline_and_no_synthetic_extension(self):
        timeline=reel_timeline([("a",3.5),("b",8),("c",6)],8,[{"weight":2,"start_fraction":0},{"weight":3,"start_fraction":.5},{"weight":5,"start_fraction":1}])
        self.assertEqual(sum(x["frames"] for x in timeline),240)
        self.assertEqual([x["role"] for x in timeline],["hook","transition","resolution"])
        self.assertTrue(all(r["duration"]+r["start"]<=d for r,d in zip(timeline,[3.5,8,6])))
        with self.assertRaises(RuntimeError):reel_timeline([("a",2),("b",2)],8)
    def test_no_trend_fabrication(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(reel_signal_context(root=Path(d))["external_market_trends"],"unverified")
    def test_comparable_observations(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); (root/"state").mkdir()
            posts=[]
            for i in range(2):
                posts.append({"id":str(i),"platform":"instagram","format":"reel","publicUrl":f"https://www.instagram.com/reel/{i}/","publishedAt":"2026-12-15T00:00:00Z","reelObservations":[{"observedAt":"2026-12-16T00:00:00Z","source":{"url":"https://github.com/a/b/actions/runs/1"},"metrics":{"skipRate":70-i*10}}]})
            (root/"state/post-analytics.json").write_text(json.dumps({"posts":posts}))
            out=reel_signal_context(datetime(2026,12,17,tzinfo=timezone.utc),root)
            self.assertEqual(out["status"],"comparison")
            self.assertEqual(len(out["observations"]),2)
            self.assertEqual(out["external_market_trends"],"unverified")
    def test_unavailable_is_not_zero(self):
        out=analytics_report("Покажи Яндекс Метрику",lambda _:{"checks":{"yandexMetrika":{"result":"unavailable"}}})
        self.assertEqual(out["verified_sources"],0)
        self.assertNotIn("пользователей 0",out["text"])
    def test_factual_analytics(self):
        response={"identity":{"status":"owner_unidentified"},"periods":{"7":{"date1":"2026-12-09","date2":"2026-12-15","externalCandidate":{"status":200,"sampled":False,"totals":[27,39,57]}}}}
        out=analytics_report("Покажи Яндекс Метрику",lambda _:response)
        self.assertEqual(out["verified_sources"],1)
        self.assertIn("пользователей 27",out["text"])
        self.assertIn("верхняя оценка",out["text"])
    def test_analytics_two_periods(self):
        periods={n:{"date1":"2026-12-01","date2":"2026-12-15","externalCandidate":{"status":200,"sampled":False,"totals":[3,4,5]}} for n in ("7","30")}
        out=analytics_report("Яндекс Метрика за 7 и 30 дней",lambda _:{"periods":periods})
        self.assertTrue(out["complete"])
        self.assertIn("7 дней",out["text"])
        self.assertIn("30 дней",out["text"])
        del periods["7"]
        out=analytics_report("Яндекс Метрика за 7 и 30 дней",lambda _:{"periods":periods})
        self.assertFalse(out["complete"])
        self.assertEqual(out["verified_sources"],1)
    def test_actual_decode_black_frames(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"fixtures-black-then-red.mp4"
            subprocess.run(["ffmpeg","-v","error","-y","-f","lavfi","-i","color=c=black:s=270x480:r=30:d=0.7","-f","lavfi","-i","color=c=red:s=270x480:r=30:d=3","-filter_complex","[0:v][1:v]concat=n=2:v=1:a=0[v]","-map","[v]","-c:v","libx264","-pix_fmt","yuv420p",str(p)],check=True)
            scan=black_intervals(p,source=True)
            self.assertTrue(scan["black_intervals"])
            self.assertAlmostEqual(scan["black_intervals"][0][0],0)
            self.assertGreater(longest_clean_window(scan)[0],0.6)
            with self.assertRaises(VideoContinuityError):verify_video_continuity(p)
            out=Path(d)/"fixture-clean.mp4"
            subprocess.run(["ffmpeg","-v","error","-y","-ss","0.8","-i",str(p),"-c:v","libx264",str(out)],check=True)
            self.assertEqual(verify_video_continuity(out)["black_intervals"],[])
