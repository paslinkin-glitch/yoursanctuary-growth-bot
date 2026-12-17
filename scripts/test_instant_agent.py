"""Автономный unit и smoke-тест конвейера мгновенного запуска (без внешней сети)."""
from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PIL import Image

import agent_runner
from ai_client import DeepSeekError, ModelRouter, TokenBudgetExceeded, TokenBudgetTracker
from config import RUN_LIMITS, model_routing_config
from creative_studio.video_qc import qc as video_qc_check
from db import GrowthDB
from media_pipeline import build_video_reel, extract_contact_sheet, render_editorial_photo
from qa_gate import audit_photo, audit_text, audit_video
from stock_media import (
    OWNER_REJECTED_SHA256,
    STOCK_SOURCES,
    StockAggregator,
    StockCandidate,
    is_safe_public_https_url,
    verify_media_signature,
)
from telegram_client import TelegramAPI


class FakeHTTPResponse:
    def __init__(self, status_code: int, payload: object, headers: dict | None = None):
        self.status_code = status_code
        self._payload = payload
        self.headers = headers or {}
        self.text = json.dumps(payload) if isinstance(payload, (dict, list)) else str(payload)
        self.url = "https://cdn.pixabay.com/photo/test.jpg"

    def json(self):
        return self._payload

    def iter_content(self, chunk_size: int = 65536):
        raw = self._payload if isinstance(self._payload, bytes) else self.text.encode("utf-8")
        for i in range(0, len(raw), chunk_size):
            yield raw[i : i + chunk_size]

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class FakeAISession:
    def __init__(self):
        self.calls: list[dict] = []

    def post(self, url, headers=None, json=None, timeout=None):
        self.calls.append({"url": url, "json": json})
        model = (json or {}).get("model", "")
        sys_msg = ""
        msgs = (json or {}).get("messages") or []
        if msgs:
            sys_msg = str(msgs[0].get("content") or "")
        # Проверяем, что тяжёлый OPERATOR.md (38 КБ) не грузится в промпт.
        assert len(sys_msg.encode("utf-8")) < 2000, f"Слишком длинный system prompt: {len(sys_msg)}"

        if "роутер" in sys_msg.lower():
            user_msg = str(msgs[1].get("content") or "") if len(msgs) > 1 else ""
            if "тихий вечер" in user_msg.lower():
                content = '{"kind":"text","complex":false,"aspect":"4:5","stock_queries":[],"visual_title":"","visual_subtitle":"","needs_text_caption":true}'
            else:
                content = '{"kind":"video","complex":false,"aspect":"9:16","stock_queries":["misty forest","morning lake"],"visual_title":"Утро без шума","visual_subtitle":"Твое пространство","needs_text_caption":true}'
            usage = {"prompt_tokens": 110, "completion_tokens": 45, "total_tokens": 155}
        elif "визуальный qa" in sys_msg.lower():
            content = '{"passed":true,"score":9,"watermarks":false,"issues":[],"fix_hint":""}'
            usage = {"prompt_tokens": 180, "completion_tokens": 25, "total_tokens": 205}
        elif "контроля качества" in sys_msg.lower():
            content = '{"passed":true,"score":9,"issues":[],"fix_hint":""}'
            usage = {"prompt_tokens": 140, "completion_tokens": 20, "total_tokens": 160}
        else:
            content = "Утренний туман ложится на воду без спешки.\n\nКороткое кино без выбора и шума.\n\nТвое пространство · yoursanctuary.ru"
            usage = {"prompt_tokens": 120, "completion_tokens": 60, "total_tokens": 180}

        return FakeHTTPResponse(
            200,
            {
                "model": model,
                "choices": [{"message": {"content": content}}],
                "usage": usage,
            },
        )


class FakeTelegramAPI:
    def __init__(self):
        self.channel_id = "@yoursanctuary_ru"
        self.admin_chat_id = "42"
        self.sent: list[dict] = []
        self._seq = 100

    def _next_id(self) -> int:
        self._seq += 1
        return self._seq

    def send_message(self, chat_id, text, *, parse_mode=None, disable_web_page_preview=True, reply_markup=None):
        mid = self._next_id()
        self.sent.append({"method": "sendMessage", "chat_id": chat_id, "text": text, "reply_markup": reply_markup, "message_id": mid})
        return {"message_id": mid}

    def send_media_to(self, chat_id, image_path, caption="", *, parse_mode=None, reply_markup=None):
        mid = self._next_id()
        fid = f"photo_fid_{mid}"
        assert Path(image_path).is_file()
        self.sent.append({"method": "sendPhoto", "chat_id": chat_id, "path": str(image_path), "caption": caption, "reply_markup": reply_markup, "message_id": mid, "file_id": fid})
        return {"kind": "photo_file", "message_id": mid, "file_id": fid}

    def send_video_file(self, chat_id, video_path, caption="", *, width=None, height=None, duration=None, parse_mode=None, reply_markup=None):
        mid = self._next_id()
        fid = f"video_fid_{mid}"
        assert Path(video_path).is_file()
        self.sent.append({"method": "sendVideo", "chat_id": chat_id, "path": str(video_path), "caption": caption, "width": width, "height": height, "duration": duration, "reply_markup": reply_markup, "message_id": mid, "file_id": fid})
        return {"kind": "video_file", "message_id": mid, "file_id": fid}

    def send_media_by_file_id(self, chat_id, kind, file_id, caption="", *, parse_mode=None):
        mid = self._next_id()
        self.sent.append({"method": f"send_{kind}_by_id", "chat_id": chat_id, "file_id": file_id, "caption": caption, "message_id": mid})
        return {"kind": kind, "message_id": mid}

    def publish_generated_post(self, caption, image_path, *, parse_mode="HTML"):
        mid = self._next_id()
        self.sent.append({"method": "publish_photo", "chat_id": self.channel_id, "path": image_path, "caption": caption, "message_id": mid})
        return {"kind": "photo_file", "message_id": mid}

    def api_call(self, method, payload=None, *, files=None, timeout=35):
        mid = self._next_id()
        self.sent.append({"method": method, "payload": payload, "message_id": mid})
        return {"message_id": mid}


class FakeD1Bridge:
    def __init__(self):
        self.tasks = {501: {"update_id": 501, "prompt": "Сделай Reels про утренний туман", "status": "queued"}}
        self.drafts = {}
        self.published = []

    def fetch_pending_tasks(self):
        return {"ok": True, "paused": 0, "tasks": [t for t in self.tasks.values() if t["status"] == "queued"]}

    def claim_task(self, update_id):
        t = self.tasks.get(update_id)
        if t and t["status"] == "queued":
            t["status"] = "drafted"
            return {"ok": True, "claimed": True, "task": t}
        return {"ok": True, "claimed": False, "task": None}

    def finish_task(self, update_id, status, *, result_path=None, commit_sha=None):
        if update_id in self.tasks:
            self.tasks[update_id]["status"] = status
            self.tasks[update_id]["result_path"] = result_path

    def save_draft(self, **kwargs):
        self.drafts[kwargs["draft_id"]] = dict(kwargs)

    def get_draft(self, draft_id="latest"):
        if draft_id == "latest" and self.drafts:
            return list(self.drafts.values())[-1]
        return self.drafts.get(draft_id)

    def mark_published(self, draft_id, channel_message_id):
        if draft_id in self.drafts:
            self.drafts[draft_id]["status"] = "published"
            self.published.append((draft_id, channel_message_id))


def test_model_router_and_token_budget():
    sess = FakeAISession()
    tracker = TokenBudgetTracker(run_budget=1000, daily_budget=5000)
    router = ModelRouter(
        deepseek_key="sk-ds-test",
        openai_key="sk-oa-test",
        tracker=tracker,
        session=sess,
    )
    assert router.resolve_route("route")[:2] == ("deepseek", "deepseek-chat")
    assert router.resolve_route("draft")[:2] == ("deepseek", "deepseek-chat")
    assert router.resolve_route("qa_text")[:2] == ("openai", "gpt-4o")
    assert router.resolve_route("qa_vision")[:2] == ("openai", "gpt-4o-mini")

    res_route = router.complete("route", "Ты — роутер.", "Сделай текст")
    assert res_route.usage.total_tokens == 155
    assert tracker.used_tokens == 155
    res_qa = router.complete("qa_text", "Ты — редактор контроля качества.", "Проверь текст")
    assert res_qa.usage.total_tokens == 160
    assert tracker.used_tokens == 315

    # При исчерпании RUN_LIMITS.token_budget должен срабатывать жёсткий стоп.
    tracker.used_tokens = 950
    try:
        router.complete("draft", "Ты — редактор.", "Напиши")
    except TokenBudgetExceeded:
        pass
    else:
        raise AssertionError("Ожидался TokenBudgetExceeded при превышении бюджета")

    # Без OPENAI_API_KEY: qa_text идёт на deepseek-chat, а для complex/reasoner поднимается лимит и пишется usage при пустом ответе.
    cfg_ds_only = model_routing_config(has_deepseek=True, has_openai=False, has_gemini=False)
    assert cfg_ds_only["max_tokens_strong"] >= 3500

    class EmptyReasonerSession:
        def __init__(self):
            self.models = []

        def post(self, url, headers=None, json=None, timeout=None):
            m = (json or {}).get("model", "")
            self.models.append(m)
            if m == "deepseek-reasoner":
                return FakeHTTPResponse(
                    200,
                    {
                        "model": m,
                        "choices": [{"message": {"content": ""}}],
                        "usage": {"prompt_tokens": 100, "completion_tokens": 1400, "total_tokens": 1500},
                    },
                )
            return FakeHTTPResponse(
                200,
                {
                    "model": m,
                    "choices": [{"message": {"content": "Готовый разбор"}}],
                    "usage": {"prompt_tokens": 90, "completion_tokens": 110, "total_tokens": 200},
                },
            )

    ds_tracker = TokenBudgetTracker(run_budget=10000, daily_budget=50000)
    ds_sess = EmptyReasonerSession()
    ds_router = ModelRouter(
        deepseek_key="sk-ds-test",
        openai_key="",
        gemini_key="",
        tracker=ds_tracker,
        session=ds_sess,
    )
    assert ds_router.resolve_route("qa_text")[:2] == ("deepseek", "deepseek-chat")
    assert ds_router.resolve_route("complex")[:2] == ("deepseek", "deepseek-reasoner")
    assert ds_router.resolve_route("complex")[2] >= 3500
    res_fallback = ds_router.complete("complex", "Ты — аналитик.", "Длинный разбор")
    assert res_fallback.text == "Готовый разбор"
    assert ds_sess.models == ["deepseek-reasoner", "deepseek-chat"]
    assert ds_tracker.used_tokens == 1700, f"Ожидался учёт сгоревших токенов reasoner + fallback: {ds_tracker.used_tokens}"
    print("PASS test_model_router_and_token_budget")


def test_stock_aggregator_security_and_sources():
    assert len(STOCK_SOURCES) >= 15
    assert is_safe_public_https_url("https://cdn.pixabay.com/video/123.mp4") is True
    assert is_safe_public_https_url("http://cdn.pixabay.com/video/123.mp4") is False
    assert is_safe_public_https_url("https://127.0.0.1/test.mp4") is False
    assert is_safe_public_https_url("https://169.254.169.254/latest/meta-data") is False

    assert verify_media_signature(b"\xff\xd8\xff\xe0" + b"\x00" * 12, "photo") == "jpg"
    assert verify_media_signature(b"\x89PNG\r\n\x1a\n" + b"\x00" * 8, "photo") == "png"
    assert verify_media_signature(b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00", "video") == "mp4"
    assert verify_media_signature(b"<html>bad</html>", "photo") is None

    # Тест фильтрации лицензий в Wikimedia Commons.
    class FakeWikiSession:
        def get(self, url, params=None, headers=None, timeout=None):
            return FakeHTTPResponse(
                200,
                {
                    "query": {
                        "pages": {
                            "1": {
                                "title": "File:Good_Mist.jpg",
                                "imageinfo": [{
                                    "url": "https://upload.wikimedia.org/wikipedia/commons/a/a1/Good_Mist.jpg",
                                    "descriptionurl": "https://commons.wikimedia.org/wiki/File:Good_Mist.jpg",
                                    "width": 1200,
                                    "height": 1600,
                                    "mime": "image/jpeg",
                                    "extmetadata": {"LicenseShortName": {"value": "CC BY 4.0"}, "Artist": {"value": "Author A"}},
                                }],
                            },
                            "2": {
                                "title": "File:Bad_NC.jpg",
                                "imageinfo": [{
                                    "url": "https://upload.wikimedia.org/wikipedia/commons/b/b2/Bad_NC.jpg",
                                    "width": 1200,
                                    "height": 1600,
                                    "mime": "image/jpeg",
                                    "extmetadata": {"LicenseShortName": {"value": "CC BY-NC 4.0"}},
                                }],
                            },
                        }
                    }
                },
            )

    agg = StockAggregator(session=FakeWikiSession(), pixabay_key="", pexels_key="", unsplash_key="")
    wiki_hits = agg._search_wikimedia("mist", "photo")
    assert len(wiki_hits) == 1 and wiki_hits[0].author == "Author A"

    # Тест single-keyword URL для mixkit и присутствия beachfront в video search().
    class FakeWebVideoSession:
        def __init__(self):
            self.urls: list[str] = []

        def get(self, url, params=None, headers=None, timeout=None):
            self.urls.append(url)
            if "mixkit.co" in url:
                return FakeHTTPResponse(200, '<video src="https://assets.mixkit.co/videos/forest/123.mp4"></video>')
            if "beachfrontbroll.com" in url:
                return FakeHTTPResponse(200, '<a href="https://www.beachfrontbroll.com/media/ocean.mp4">dl</a>')
            return FakeHTTPResponse(200, "{}" if "wikimedia" in url else "<html></html>")

    web_sess = FakeWebVideoSession()
    agg_web = StockAggregator(session=web_sess, pixabay_key="", pexels_key="", unsplash_key="")
    vsr = agg_web.search("misty forest morning", "video", min_providers=5)
    mixkit_urls = [u for u in web_sess.urls if "mixkit.co" in u]
    assert mixkit_urls == ["https://mixkit.co/free-stock-video/forest/"], f"Unexpected mixkit URL: {mixkit_urls}"
    providers_logged = {entry["provider"]: entry["status"] for entry in vsr.search_log}
    assert providers_logged.get("beachfront") == "ok", f"beachfront missing/failed in search_log: {providers_logged}"
    print("PASS test_stock_aggregator_security_and_sources")


def test_media_pipeline_and_real_qa_and_runner():
    sess = FakeAISession()
    tracker = TokenBudgetTracker(run_budget=RUN_LIMITS["token_budget"], daily_budget=150000)
    router = ModelRouter(deepseek_key="sk-ds-test", openai_key="sk-oa-test", tracker=tracker, session=sess)

    with tempfile.TemporaryDirectory(prefix="ys-instant-test-") as tmp:
        tmp_dir = Path(tmp)
        # 1. Тест фото-сборки и QA.
        raw_img = tmp_dir / "source_photo.jpg"
        Image.new("RGB", (1200, 1500), (42, 58, 66)).save(raw_img, format="JPEG", quality=90)
        # Нарисуем контрастные полосы, чтобы edge_energy был высоким (не плоский кадр).
        img = Image.open(raw_img)
        for x in range(100, 1100, 80):
            for y in range(200, 1300):
                img.putpixel((x, y), (210, 198, 178))
        img.save(raw_img, format="JPEG", quality=92)

        rendered_jpg = tmp_dir / "out_post.jpg"
        meta_p = render_editorial_photo(raw_img, rendered_jpg, size=(1080, 1350), title="Свет в окне", subtitle="Тихий вечер")
        assert meta_p["width"] == 1080 and meta_p["height"] == 1350
        qa_p = audit_photo(rendered_jpg, "Фото про окно", "Спокойный вечер у окна.\n\nТвое пространство.", router)
        assert qa_p.passed, f"Photo QA failed: {qa_p.issues}"
        assert qa_p.checks["vision_qa"]["status"] == "pass"

        # 2. Тест отлова чёрного фото.
        black_jpg = tmp_dir / "black.jpg"
        Image.new("RGB", (1080, 1350), (2, 2, 2)).save(black_jpg, format="JPEG")
        qa_black = audit_photo(black_jpg, "Фото", "Обычный текст без ошибок.", router)
        assert not qa_black.passed and any("чёрн" in x.lower() for x in qa_black.issues)

        # 3. Тест видео-сборки FFmpeg + silent video_qc + контакт-лист + E2E раннер.
        clip1 = tmp_dir / "clip1.mp4"
        clip2 = tmp_dir / "clip2.mp4"
        for idx, cp in enumerate((clip1, clip2)):
            src_expr = "testsrc2=size=720x1280:rate=30:duration=5" if idx == 0 else "rgbtestsrc=size=720x1280:rate=30:duration=5"
            subprocess.run(
                ["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i", src_expr, "-t", "5", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(cp)],
                check=True,
                timeout=60,
            )

        out_mp4 = tmp_dir / "out_reel.mp4"
        v_meta = build_video_reel([clip1, clip2], out_mp4, tmp_dir / "vwork", title="Утренний туман")
        assert v_meta["width"] == 1080 and v_meta["height"] == 1920 and v_meta["clips_used"] == 2
        qc_res = video_qc_check(out_mp4, allow_silent=False, min_duration=4.0, max_duration=60.0)
        assert qc_res["ok"], f"Video QC failed: {qc_res}"
        assert qc_res["metadata"]["audio_codec"] == "aac"
        assert qc_res["metadata"]["audio_sample_rate"] == 48000
        assert qc_res["metadata"]["audio_channels"] == 2

        # Проверяем и ветку сборки без титров (тоже с AAC 48 кГц стерео).
        out_mp4_plain = tmp_dir / "out_reel_plain.mp4"
        build_video_reel([clip1], out_mp4_plain, tmp_dir / "vwork_plain", title="", brand_line="")
        qc_plain = video_qc_check(out_mp4_plain, allow_silent=False, min_duration=2.0, max_duration=60.0)
        assert qc_plain["ok"], f"Plain video QC failed: {qc_plain}"

        # Проверяем fallback на message["animation"] в TelegramAPI.send_video_file.
        tg_real = TelegramAPI("123:test", "@yoursanctuary_ru", "42")
        with patch.object(
            tg_real,
            "api_call",
            return_value={"message_id": 777, "animation": {"file_id": "anim_fid_777"}},
        ):
            anim_res = tg_real.send_video_file("42", str(out_mp4), caption="тест")
            assert anim_res["file_id"] == "anim_fid_777"

        sheet = extract_contact_sheet(out_mp4, tmp_dir / "sheet.jpg")
        assert sheet.is_file()
        qa_v = audit_video(out_mp4, "Сделай Reels про туман", "Утро начинается тихо.", router, workdir=tmp_dir / "vqa")
        assert qa_v.passed, f"Audit video failed: {qa_v.issues}"

        # 4. E2E прогон InstantAgentRunner (task -> Telegram sendVideo -> save draft -> publish).
        class StubStock(StockAggregator):
            def acquire_videos(self, queries, dest_dir, *, limit=3):
                return [
                    StockCandidate(provider="pixabay", kind="video", title="mist", page_url="https://pixabay.com/videos/1/", download_url="https://cdn.pixabay.com/1.mp4", license_name="Pixabay", author="u1", local_path=str(clip1), sha256="1" * 64),
                    StockCandidate(provider="pexels", kind="video", title="lake", page_url="https://www.pexels.com/video/2/", download_url="https://videos.pexels.com/2.mp4", license_name="Pexels", author="u2", local_path=str(clip2), sha256="2" * 64),
                ], [{"provider": "pixabay", "status": "ok", "count": 1}]

        db = GrowthDB(tmp_dir / "test_growth.db")
        db.init()
        tg = FakeTelegramAPI()
        d1 = FakeD1Bridge()

        with patch.object(agent_runner, "REPORTS_DIR", tmp_dir / "reports"), patch.object(
            agent_runner, "DRAFTS_MEDIA_DIR", tmp_dir / "media"
        ):
            runner = agent_runner.InstantAgentRunner(
                db=db,
                telegram=tg,
                router=router,
                stock=StubStock(),
                d1=d1,
            )
            tracker_start = tracker.used_tokens
            exit_code = runner.run_event({"action": "telegram_task", "update_id": 501, "prompt": "Сделай Reels про утренний туман"})
            assert exit_code == 0
            assert d1.tasks[501]["status"] == "delivered"
            report_file = tmp_dir / "reports" / "task-501.json"
            assert report_file.is_file()
            rep = json.loads(report_file.read_text(encoding="utf-8"))
            assert isinstance(rep["tokens_used"], int) and rep["tokens_used"] > 0
            assert rep["qa_passed"] is True

            # Проверяем, что видео отправлено файлом с кнопкой Опубликовать и без chatgpt.com/library.
            vid_msgs = [m for m in tg.sent if m["method"] == "sendVideo"]
            assert len(vid_msgs) == 1
            assert "chatgpt.com/library" not in vid_msgs[0]["caption"]
            buttons = json.dumps(vid_msgs[0]["reply_markup"], ensure_ascii=False)
            assert "Опубликовать" in buttons and f"publish:go:{rep['draft_id']}" in buttons

            # Проверяем строгий Node decision-gate по реальным tokens_used.
            budget_json = tmp_dir / "budget.json"
            budget_json.write_text(
                json.dumps({"started_at_ms": 100, "now_ms": 200, "tasks_started": 1, "tokens_used": rep["tokens_used"]}),
                encoding="utf-8",
            )
            node_res = subprocess.run(
                ["node", str(ROOT / "agent" / "decision-gate.mjs"), "--can-start-strict", str(budget_json)],
                capture_output=True,
                text=True,
            )
            assert node_res.returncode == 0 and "RUN_BUDGET_PASS" in node_res.stdout

            # Проверяем публикацию в канал по кнопке / команде.
            pub_code = runner.run_event({"action": "publish", "draft_id": rep["draft_id"]})
            assert pub_code == 0
            assert any(m["method"] == "send_video_by_id" and m["chat_id"] == "@yoursanctuary_ru" for m in tg.sent)
            assert d1.drafts[rep["draft_id"]]["status"] == "published"

            # Проверяем дельту add_daily_tokens при нескольких задачах за один запуск.
            day_iso = datetime.now(timezone.utc).date().isoformat()
            daily_after_first = db.get_daily_tokens(day_iso)
            assert daily_after_first == rep["tokens_used"]
            rep_text = runner.process_task(update_id=502, prompt="Короткий пост про тихий вечер")
            daily_after_second = db.get_daily_tokens(day_iso)
            assert daily_after_second == rep["tokens_used"] + rep_text["tokens_used"], (
                f"Ожидалась сумма дельт ({rep['tokens_used']} + {rep_text['tokens_used']}), получено {daily_after_second}"
            )
            assert daily_after_second == tracker.used_tokens - tracker_start

            # Проверяем жёсткую отсечку при провале text_qa (до стоков и FFmpeg).
            class RejectTextSession(FakeAISession):
                def post(self, url, headers=None, json=None, timeout=None):
                    msgs = (json or {}).get("messages") or []
                    sys_msg = str(msgs[0].get("content") or "") if msgs else ""
                    if "контроля качества" in sys_msg.lower():
                        return FakeHTTPResponse(
                            200,
                            {
                                "model": "gpt-4o",
                                "choices": [{"message": {"content": '{"passed":false,"score":4,"issues":["Смысловой брак"],"fix_hint":"Переписать"}'}}],
                                "usage": {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120},
                            },
                        )
                    return super().post(url, headers=headers, json=json, timeout=timeout)

            class FailIfStockCalled(StockAggregator):
                def acquire_videos(self, queries, dest_dir, *, limit=3):
                    raise AssertionError("acquire_videos не должен вызываться при провале text_qa")

            bad_router = ModelRouter(
                deepseek_key="sk-ds-test",
                openai_key="sk-oa-test",
                tracker=TokenBudgetTracker(run_budget=RUN_LIMITS["token_budget"], daily_budget=150000),
                session=RejectTextSession(),
            )
            bad_runner = agent_runner.InstantAgentRunner(
                db=db,
                telegram=tg,
                router=bad_router,
                stock=FailIfStockCalled(),
                d1=d1,
            )
            try:
                bad_runner.process_task(update_id=503, prompt="Сделай видео про туман")
            except RuntimeError as exc:
                assert "Текст не прошёл авто-QA" in str(exc), f"Неожиданная ошибка: {exc}"
            else:
                raise AssertionError("Ожидался RuntimeError при провале text_qa")

            # Проверяем приоритет worker_url в D1Bridge.from_env().
            with patch.dict(
                os.environ,
                {
                    "YS_REVIEW_WEBHOOK_URL": "https://telegram-review.yoursanctuary-growth.workers.dev",
                    "DISPATCH_PAYLOAD": json.dumps({"action": "telegram_task", "worker_url": "https://custom-sub.workers.dev"}),
                    "TG_BOT_TOKEN": "123:tok",
                },
                clear=False,
            ):
                bridge = agent_runner.D1Bridge.from_env()
                assert bridge is not None and bridge.base_url == "https://custom-sub.workers.dev"

            with patch.dict(
                os.environ,
                {
                    "YS_REVIEW_WEBHOOK_URL": "https://telegram-review.yoursanctuary-growth.workers.dev",
                    "DISPATCH_PAYLOAD": json.dumps({"action": "telegram_task", "worker_url": "http://127.0.0.1:8787"}),
                    "TG_BOT_TOKEN": "123:tok",
                },
                clear=False,
            ):
                bridge_fb = agent_runner.D1Bridge.from_env()
                assert bridge_fb is not None and bridge_fb.base_url == "https://telegram-review.yoursanctuary-growth.workers.dev"

    print("PASS test_media_pipeline_and_real_qa_and_runner")


if __name__ == "__main__":
    test_model_router_and_token_budget()
    test_stock_aggregator_security_and_sources()
    test_media_pipeline_and_real_qa_and_runner()
    print("INSTANT_AGENT_SMOKE_TESTS_OK")
