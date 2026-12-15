"""Yoursanctuary Growth — автономный маркетинговый бот.

Запуск:
    python main.py --dry-run                  # предпросмотр, без отправки
    python main.py --live                     # постоянная работа локально
    python main.py --cloud-tick               # один облачный проход
    python main.py --cloud-tick --force-post  # облачный проход с постом сейчас
"""
from __future__ import annotations

import argparse
import json
import logging
import random
import sys
import tempfile
import threading
import time as time_module
from datetime import date, datetime, time as dtime, timedelta, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import schedule

from ai_client import DeepSeekClient
from channel_poster import ChannelPoster, format_preview_generated
from config import (
    BASE_DIR,
    ENV_PATH,
    db_path,
    ensure_runtime_dirs,
    env,
    env_bool,
    env_int,
    load_env,
    mask_secret,
)
from content_pipeline import ContentPipeline
from db import GrowthDB
from dribbble_scout import DribbbleScout, NoReferenceError, describe_reference
from media_generator import MediaGenerator
from radar_worker import RadarWorker, format_console_card
from studio_compositor import COMPOSITION_COUNT
from telegram_client import TelegramAPI, TelegramError
from webhook_bridge import WebhookBridge

log = logging.getLogger("yoursanctuary_growth")


def setup_logging() -> None:
    ensure_runtime_dirs()
    level = getattr(logging, env("LOG_LEVEL", "INFO").upper(), logging.INFO)
    root = logging.getLogger()
    root.setLevel(level)
    for handler in list(root.handlers):
        root.removeHandler(handler)

    formatter = logging.Formatter(
        "%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(formatter)
    console.setLevel(level)
    root.addHandler(console)

    file_handler = RotatingFileHandler(
        BASE_DIR / "logs" / "bot.log",
        maxBytes=2_500_000,
        backupCount=3,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)
    file_handler.setLevel(level)
    root.addHandler(file_handler)


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Yoursanctuary Growth: вечерние посты и радар русскоязычных обсуждений.",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--dry-run",
        action="store_true",
        help="показать два поста и две карточки, ничего не отправляя",
    )
    mode.add_argument(
        "--live",
        action="store_true",
        help="работать постоянно: посты в 21:30 и 23:30, радар каждые 2 часа",
    )
    mode.add_argument(
        "--cloud-tick",
        action="store_true",
        help="один проход для GitHub Actions: пост по окну 21/23 и один запуск радара",
    )
    mode.add_argument(
        "--cloud-preview",
        action="store_true",
        help="поиск Dribbble-референса и генерация кадра без публикации",
    )
    mode.add_argument(
        "--admin-test",
        action="store_true",
        help="сгенерировать кадр и отправить его с текстом только в личку админу",
    )
    mode.add_argument(
        "--pixabay-test",
        action="store_true",
        help="Pixabay v171: одно изображение + простой текст только в личку админу",
    )
    mode.add_argument(
        "--pixabay-preview",
        action="store_true",
        help="Pixabay v171: показать изображение и текст в консоли без отправки",
    )
    mode.add_argument(
        "--cloud-review-test",
        action="store_true",
        help="проверить ответ на тестовую кнопку, не подтверждая очередь Telegram",
    )
    mode.add_argument(
        "--burst",
        nargs="?",
        const=3,
        type=int,
        metavar="N",
        help="опубликовать серию из N постов подряд (по умолчанию 3)",
    )
    mode.add_argument(
        "--admin-slides",
        metavar="LIST",
        type=str,
        help="контрольные слайды с указанными композициями только в личку админу, например 1,2,6",
    )
    mode.add_argument(
        "--channel-audit",
        action="store_true",
        help="показать последние channel_post из getUpdates (диагностика)",
    )
    parser.add_argument(
        "--force-post",
        action="store_true",
        help="в облачном режиме опубликовать пост сейчас, не дожидаясь окна 21/23",
    )
    return parser.parse_args(argv)


def _yes_no(value: bool) -> str:
    return "настроен" if value else "не настроен"


def print_header(mode: str) -> None:
    print()
    print("=" * 68)
    print("YOURSANCTUARY GROWTH")
    print("Тихое пространство · русскоязычный контент и радар обсуждений")
    print("=" * 68)
    print(f"Режим: {mode}")
    print(f"Папка: {BASE_DIR}")
    print(f".env: {'найден' if ENV_PATH.exists() else 'НЕ найден'}")
    print(
        "DeepSeek API: "
        + ("ключ найден" if env("DEEPSEEK_API_KEY") else "ключ не задан")
    )
    print(
        "Telegram: "
        + (
            "токен и админ найдены"
            if env("TG_BOT_TOKEN") and env("TG_ADMIN_CHAT_ID")
            else "токен или админ не заданы"
        )
    )
    print(
        "Pixabay API: "
        + ("ключ найден · v171" if env("PIXABAY_API_KEY") else "ключ не задан · v171")
    )
    print(f"Канал: {env('TG_CHANNEL_ID', '@yoursanctuary_ru')}")
    print("Reddit: готовые комплекты уходят в личку админу")
    print(f"База: {db_path()}")
    print("=" * 68)


def run_dry_run() -> int:
    print_header("предпросмотр (ничего не отправляется)")
    print("Сейчас бот найдёт референсы, снимет живые кадры PWA и соберёт")
    print("два студийных слайда 1080x1350. Это может занять до минуты.")
    print()

    with tempfile.TemporaryDirectory(prefix="ys-growth-preview-") as temp_dir:
        db = GrowthDB(Path(temp_dir) / "preview.db")
        db.init()
        deepseek = editorial_deepseek()
        poster = ChannelPoster(
            db,
            deepseek=deepseek,
            scout=DribbbleScout(db, deepseek),
            media_generator=MediaGenerator(),
            content_pipeline=ContentPipeline(deepseek),
            dry_run=True,
        )
        radar = RadarWorker(db, deepseek=deepseek, dry_run=True)

        exit_code = 0
        previews: List[Dict[str, Any]] = []
        try:
            for _ in range(2):
                previews.append(poster.preview_generated())
        except Exception as exc:
            print(f"Не удалось подготовить слайды: {exc}")
            exit_code = 1

        if not deepseek.available:
            print(
                "DeepSeek не настроен: тексты для предпросмотра собраны локальным "
                "редактором. После вставки ключа здесь будут живые ответы модели."
            )
        print()

        for index, preview in enumerate(previews, start=1):
            print(format_preview_generated(index, preview))

        try:
            discussions = radar.preview_discussions(2)
        except Exception as exc:
            print(f"Не удалось подготовить обсуждения: {exc}")
            discussions = []
            exit_code = 1

        if radar.last_errors:
            short_errors = "; ".join(radar.last_errors[:4])
            print(f"Источники, которые не ответили: {short_errors}")
        print()
        print("=" * 68)
        print("НАЙДЕННЫЕ ОБСУЖДЕНИЯ И ГОТОВЫЕ ОТВЕТЫ")
        print("=" * 68)
        for result in discussions:
            print(format_console_card(result))
        if len(discussions) < 2:
            print("Не удалось собрать две карточки. Проверьте интернет и повторите запуск.")
            exit_code = 1

        print()
        print("=" * 68)
        print("ПРОВЕРКА ЗАВЕРШЕНА")
        print("=" * 68)
        print("В Telegram ничего не отправлено, growth.db не изменена.")
        print("Теперь вставьте три ключа в .env:")
        print("  DEEPSEEK_API_KEY=...")
        print("  TG_BOT_TOKEN=...")
        print("  TG_ADMIN_CHAT_ID=...")
        print("Затем запустите start_bot.bat или python main.py --live.")
        print()
        return exit_code


def editorial_deepseek() -> DeepSeekClient:
    """v171 writes the body with the configured model; the script appends brand and link.

    The legacy nature/studio path keeps the free local editor and its empty
    key, so enabling the migration switch never starts paid text calls.
    """
    if env_bool("YS_ALLOW_LEGACY_NATURE", False):
        return DeepSeekClient(api_key="")
    return DeepSeekClient()


def validate_live_config() -> List[str]:
    missing = []
    if not env("TG_BOT_TOKEN"):
        missing.append("TG_BOT_TOKEN")
    if not env("TG_ADMIN_CHAT_ID"):
        missing.append("TG_ADMIN_CHAT_ID")
    if not env("TG_CHANNEL_ID", "@yoursanctuary_ru"):
        missing.append("TG_CHANNEL_ID")
    return missing


def verify_telegram(telegram: TelegramAPI) -> Dict[str, Any]:
    me = telegram.get_me()
    channel_id = telegram.channel_id
    channel = telegram.get_chat(channel_id)
    try:
        member = telegram.api_call(
            "getChatMember",
            {"chat_id": channel_id, "user_id": me.get("id")},
            timeout=20,
        )
        status = str(member.get("status") or "")
        if status not in {"administrator", "creator"}:
            raise TelegramError(
                "бот не является администратором канала. Добавьте его администратором "
                "с правом публикации сообщений."
            )
    except TelegramError:
        raise
    try:
        telegram.get_chat(telegram.admin_chat_id)
    except TelegramError:
        raise TelegramError(
            "Не удалось открыть личный чат с админом. Напишите боту /start и проверьте "
            "TG_ADMIN_CHAT_ID."
        ) from None
    return {
        "bot": me.get("username") or me.get("first_name") or "bot",
        "channel": channel.get("title") or channel_id,
        "channel_username": channel.get("username") or "",
    }


def vladivostok_tz():
    """UTC+10; tzdata на Windows может отсутствовать, на Ubuntu есть."""
    try:
        return ZoneInfo("Asia/Vladivostok")
    except ZoneInfoNotFoundError:
        return timezone(timedelta(hours=10), name="Asia/Vladivostok")


def rhythm_day(day, anchor_date: str) -> str:
    anchor = date.fromisoformat(anchor_date)
    offset = (day - anchor).days
    return "active" if offset % 2 == 0 else "quiet"


def next_automatic_post(now: datetime, anchor_date: str) -> str:
    for offset in range(0, 9):
        candidate_day = now.date() + timedelta(days=offset)
        if rhythm_day(candidate_day, anchor_date) != "active":
            continue
        candidate = datetime.combine(
            candidate_day,
            dtime(21, 15),
            tzinfo=now.tzinfo,
        )
        if candidate > now:
            return candidate.isoformat(timespec="minutes")
    return "не найден"


def cloud_slot_for(now: datetime, day_type: str, force_post: bool = False) -> Optional[str]:
    """Один TG-слот на активный день: 21:00–22:59, либо текущий час при force."""
    if force_post:
        return f"{now.date().isoformat()} {now.hour:02d}:00"
    if day_type == "active" and 21 <= now.hour <= 22:
        return f"{now.date().isoformat()} 21:00"
    return None


def notify_critical(telegram: Optional[TelegramAPI], text: str) -> None:
    if telegram is None:
        log.error("CRITICAL %s", text)
        return
    try:
        telegram.send_message(
            telegram.admin_chat_id,
            "⚠️ Yoursanctuary Growth\n" + text[:3500],
        )
    except Exception as exc:
        log.error("Не удалось отправить critical-alert: %s", exc)


def send_weekly_report(
    db: GrowthDB,
    telegram: Optional[TelegramAPI],
    now: datetime,
) -> bool:
    if telegram is None or now.weekday() != 6 or not (12 <= now.hour < 14):
        return False
    week_key = now.strftime("%G-W%V")
    if db.get_meta("weekly_report_week") == week_key:
        return False
    stats = db.weekly_stats(days=7)
    text = (
        "Yoursanctuary Growth · спокойный отчёт за неделю\n"
        f"Постов в Telegram: {stats['tg_posts']}\n"
        f"Reddit-комплектов отправлено: {stats['reddit_kits']}\n"
        f"Dribbble-референсов отобрано: {stats['references']}\n"
        f"Обсуждений найдено: {stats['discussions']}\n\n"
        "Бот работает в облаке. Всё идёт своим ритмом."
    )
    try:
        telegram.send_message(telegram.admin_chat_id, text)
        db.set_meta("weekly_report_week", week_key)
        print(f"CLOUD_WEEKLY_REPORT sent=true week={week_key}")
        return True
    except Exception as exc:
        log.error("Не удалось отправить воскресный отчёт: %s", exc)
        print(f"CLOUD_WEEKLY_REPORT sent=false error={str(exc)[:160]}")
        return False


def format_cloud_post_report(result: Dict[str, Any], slot: str) -> str:
    media = result["media"]
    delivery = result.get("delivery") or {}
    reference = result.get("reference") or {}
    generation = result.get("generation")
    bilingual = result.get("bilingual")
    reddit = result.get("reddit") or {}
    lines = [
        "Yoursanctuary Growth · облачный отчёт",
        "Пост опубликован в @yoursanctuary_ru",
        f"Слот: {slot}",
        f"Кадр: {media.title} · {media.stage}",
        f"Референс: {reference.get('url', media.poster_url)}",
        f"Доставка: {delivery.get('kind', 'unknown')}",
        f"Контент: {result.get('source', 'unknown')}",
    ]
    if generation:
        lines.append(
            f"Медиа: {generation.provider}, {generation.kind}, "
            f"{generation.width}x{generation.height}"
        )
    if bilingual:
        lines.extend(
            [
                "",
                "РУССКИЙ ПОСТ:",
                bilingual.ru_text,
                "",
                "ENGLISH TITLE:",
                bilingual.en_title,
                "",
                "ENGLISH BODY:",
                bilingual.en_text,
            ]
        )
    lines.append("")
    if reddit.get("status") == "delivered_to_admin":
        lines.append(
            "REDDIT: готовый комплект отправлен в личку "
            f"(media={reddit.get('media_message_id')}, text={reddit.get('text_message_id')})"
        )
    elif reddit.get("status") == "skipped":
        lines.append(f"REDDIT: skipped ({reddit.get('reason', 'disabled')})")
    else:
        lines.append(f"REDDIT: error ({reddit.get('reason', 'unknown')})")
    return "\n".join(lines)[:4096]


def run_cloud_preview() -> int:
    """Тестовый облачный прогон: Dribbble + генерация, без Telegram."""
    setup_logging()
    print_header("облачный предпросмотр Dribbble + Dark Luxury")
    if not env("DEEPSEEK_API_KEY"):
        print("CLOUD_PREVIEW_ERROR DEEPSEEK_API_KEY не задан")
        return 2
    preview_now = datetime.now(vladivostok_tz())
    preview_anchor = preview_now.date().isoformat()
    try:
        production_db = GrowthDB(db_path())
        stored_anchor = production_db.get_meta("rhythm_anchor_date")
        if stored_anchor:
            preview_anchor = stored_anchor
    except Exception:
        pass
    preview_day = rhythm_day(preview_now.date(), preview_anchor)
    preview_next = next_automatic_post(preview_now, preview_anchor)
    print(
        f"PREVIEW_RHYTHM day={preview_day} anchor={preview_anchor} "
        f"next_post={preview_next} now={preview_now.isoformat(timespec='minutes')}"
    )
    with tempfile.TemporaryDirectory(prefix="ys-dark-preview-") as temp_dir:
        db = GrowthDB(Path(temp_dir) / "preview.db")
        db.init()
        deepseek = editorial_deepseek()
        generator = MediaGenerator()
        poster = ChannelPoster(
            db,
            deepseek=deepseek,
            scout=DribbbleScout(db, deepseek),
            media_generator=generator,
            content_pipeline=ContentPipeline(deepseek),
            dry_run=True,
        )
        try:
            requested_kind = env("PREVIEW_MEDIA_KIND", "").strip().lower() or None
            result = poster.preview_generated(kind=requested_kind)
        except NoReferenceError as exc:
            print(f"CLOUD_PREVIEW_ERROR {exc}")
            return 5
        except Exception as exc:
            log.exception("Облачный предпросмотр не удался")
            print(f"CLOUD_PREVIEW_ERROR {exc}")
            return 6

        reference = result["reference"]
        generated = result["generation"]
        print("PREVIEW_REFERENCE_BEGIN")
        print(describe_reference(reference))
        print("PREVIEW_REFERENCE_END")
        print("PREVIEW_PROMPT_BEGIN")
        print(generated.prompt)
        print("PREVIEW_PROMPT_END")
        print("PREVIEW_NEGATIVE_BEGIN")
        print(generated.negative_prompt)
        print("PREVIEW_NEGATIVE_END")
        print(
            "PREVIEW_MEDIA "
            f"kind={generated.kind} provider={generated.provider} "
            f"seed={generated.seed} bytes={generated.bytes} path={generated.image_path}"
        )
        bilingual = result["bilingual"]
        print("PREVIEW_RU_BEGIN")
        print(bilingual.ru_text)
        print("PREVIEW_RU_END")
        print("PREVIEW_EN_TITLE_BEGIN")
        print(bilingual.en_title)
        print("PREVIEW_EN_TITLE_END")
        print("PREVIEW_EN_BODY_BEGIN")
        print(bilingual.en_text)
        print("PREVIEW_EN_BODY_END")
        print(
            "PREVIEW_REDDIT "
            "mode=telegram_dm "
            f"admin={'set' if env('TG_ADMIN_CHAT_ID') else 'missing'}"
        )
        radar = RadarWorker(db, deepseek=deepseek, dry_run=True)
        try:
            cards = radar.preview_discussions(2, prefer_english=True)
        except Exception as exc:
            log.exception("Предпросмотр радара не удался")
            cards = []
            print(f"PREVIEW_CARDS_ERROR {exc}")
        print(f"PREVIEW_CARDS count={len(cards)}")
        for card in cards:
            print("PREVIEW_CARD_BEGIN")
            print(format_console_card(card))
            print("PREVIEW_CARD_END")
        print(
            "CLOUD_PREVIEW_OK "
            f"ref={reference.get('id')} relevance={reference.get('relevance')} "
            f"kind={generated.kind} source={result['source']} cards={len(cards)}"
        )
    return 0


def run_admin_test() -> int:
    """Generate one studio frame and send it only to the admin DM."""
    setup_logging()
    print_header("студийный тест только для админа")
    missing = validate_live_config()
    if missing:
        print("ADMIN_TEST_ERROR missing=" + ",".join(missing))
        return 2
    db = GrowthDB(db_path())
    db.init()
    telegram = TelegramAPI(
        env("TG_BOT_TOKEN"),
        env("TG_CHANNEL_ID", "@yoursanctuary_ru"),
        env("TG_ADMIN_CHAT_ID"),
    )
    try:
        info = verify_telegram(telegram)
    except TelegramError as exc:
        print(f"ADMIN_TEST_ERROR telegram={exc}")
        return 3
    deepseek = editorial_deepseek()
    poster = ChannelPoster(
        db,
        telegram=telegram,
        deepseek=deepseek,
        scout=DribbbleScout(db, deepseek),
        media_generator=MediaGenerator(),
        content_pipeline=ContentPipeline(deepseek),
        dry_run=False,
    )
    try:
        result = poster.admin_test(composition=0)
    except Exception as exc:
        log.exception("Admin test failed")
        print(f"ADMIN_TEST_ERROR {exc}")
        return 4
    generated = result["generation"]
    print(
        "ADMIN_TEST_OK "
        f"media_message_id={result.get('media_message_id')} "
        f"text_message_id={result.get('text_message_id')} "
        f"kind={generated.kind} "
        f"composition={getattr(generated, 'composition', '?')} "
        f"state={getattr(generated, 'screen_state', '?')} "
        f"background={generated.quality.get('background')} "
        f"quality={generated.quality.get('ok')} "
        f"brand={generated.quality.get('brand', {}).get('source')}"
    )
    try:
        db.checkpoint()
    except Exception:
        pass
    return 0


def run_pixabay_preview() -> int:
    """Pixabay v171: fetch one conceptual image and show the post locally."""
    setup_logging()
    print_header("концептуальный Pixabay-пост без отправки")
    db = GrowthDB(db_path())
    db.init()
    from pixabay_editorial import PixabayPoster, PixabayError, format_pixabay_preview

    poster = PixabayPoster(db=db, deepseek=DeepSeekClient())
    try:
        preview = poster.preview()
    except PixabayError as exc:
        print(f"PIXABAY_PREVIEW_ERROR {exc}")
        return 3
    except Exception as exc:
        log.exception("Pixabay preview failed")
        print(f"PIXABAY_PREVIEW_ERROR {exc}")
        return 4
    print(format_pixabay_preview(preview))
    print(
        "PIXABAY_PREVIEW_OK "
        f"keyword={preview['keyword']} "
        f"image_id={preview['image'].image_id} "
        f"source={preview['source']} "
        f"chars={len(preview['text'])}"
    )
    try:
        db.checkpoint()
    except Exception:
        pass
    return 0


def run_pixabay_test() -> int:
    """Pixabay v171: send one image + simple text only to the admin DM."""
    setup_logging()
    print_header("Pixabay-тест только для админа")
    missing = validate_live_config()
    if not env("PIXABAY_API_KEY"):
        missing.append("PIXABAY_API_KEY")
    if missing:
        print("PIXABAY_TEST_ERROR missing=" + ",".join(missing))
        return 2
    db = GrowthDB(db_path())
    db.init()
    telegram = TelegramAPI(
        env("TG_BOT_TOKEN"),
        env("TG_CHANNEL_ID", "@yoursanctuary_ru"),
        env("TG_ADMIN_CHAT_ID"),
    )
    try:
        verify_telegram(telegram)
    except TelegramError as exc:
        print(f"PIXABAY_TEST_ERROR telegram={exc}")
        return 3
    from pixabay_editorial import PixabayPoster

    poster = PixabayPoster(
        db=db,
        telegram=telegram,
        deepseek=DeepSeekClient(),
    )
    try:
        result = poster.admin_test()
    except Exception as exc:
        log.exception("Pixabay test failed")
        print(f"PIXABAY_TEST_ERROR {exc}")
        return 4
    print(
        "PIXABAY_TEST_OK "
        f"media_message_id={result.get('media_message_id')} "
        f"text_message_id={result.get('text_message_id')} "
        f"keyword={result.get('keyword')} "
        f"image_id={result['image'].image_id} "
        f"source={result.get('source')}"
    )
    try:
        db.checkpoint()
    except Exception:
        pass
    return 0


def run_cloud_review_test() -> int:
    db = GrowthDB(db_path())
    db.init()
    bridge = WebhookBridge.from_env()
    if bridge:
        print("CLOUD_REVIEW_TEST", bridge.sync(db))
        return 0
    test_id = db.get_meta("cloudflare_test_id")
    if not test_id or validate_live_config():
        print("CLOUD_REVIEW_TEST missing test record or Telegram settings")
        return 2
    telegram = TelegramAPI(env("TG_BOT_TOKEN"), "", env("TG_ADMIN_CHAT_ID"))
    poster = ChannelPoster(db, telegram=telegram, deepseek=editorial_deepseek())
    test_key = "review_test:" + test_id
    if db.get_meta(test_key) == "pending":
        # No offset: reading this batch cannot advance the production update queue.
        for update in telegram.get_updates(timeout=0):
            callback = update.get("callback_query") or {}
            if callback.get("data") in {f"test:yes:{test_id}", f"test:no:{test_id}"}:
                poster.handle_review_callback(callback)
    decision = db.get_meta(test_key)
    print(f"CLOUD_REVIEW_TEST state={decision}")
    return 0 if decision in {"yes", "no"} else 1


def run_admin_slides(spec: str) -> int:
    """Generate selected compositions and send them only to the admin DM."""
    setup_logging()
    try:
        compositions = [
            int(part.strip()) % COMPOSITION_COUNT
            for part in (spec or "").split(",")
            if part.strip()
        ]
    except ValueError:
        print("ADMIN_SLIDES_ERROR invalid_list")
        return 2
    if not compositions:
        print("ADMIN_SLIDES_ERROR empty_list")
        return 2

    print_header("контрольные слайды только для админа")
    missing = validate_live_config()
    if missing:
        print("ADMIN_SLIDES_ERROR missing=" + ",".join(missing))
        return 2
    db = GrowthDB(db_path())
    db.init()
    telegram = TelegramAPI(
        env("TG_BOT_TOKEN"),
        env("TG_CHANNEL_ID", "@yoursanctuary_ru"),
        env("TG_ADMIN_CHAT_ID"),
    )
    try:
        verify_telegram(telegram)
    except TelegramError as exc:
        print(f"ADMIN_SLIDES_ERROR telegram={exc}")
        return 3

    deepseek = editorial_deepseek()
    poster = ChannelPoster(
        db,
        telegram=telegram,
        deepseek=deepseek,
        scout=DribbbleScout(db, deepseek),
        media_generator=MediaGenerator(),
        content_pipeline=ContentPipeline(deepseek),
        dry_run=False,
    )
    print(f"ADMIN_SLIDES_START compositions={','.join(str(c) for c in compositions)}")
    sent: List[str] = []
    for composition in compositions:
        try:
            result = poster.admin_test(composition=composition)
        except Exception as exc:
            log.exception("Контрольный слайд %s не удался", composition)
            print(f"ADMIN_SLIDES_POST_ERROR composition={composition} error={str(exc)[:400]}")
            db.checkpoint()
            return 4
        media_id = result.get("media_message_id")
        sent.append(f"{composition}:{media_id}")
        print(
            "ADMIN_SLIDES_POST "
            f"composition={composition} media_message_id={media_id} "
            f"text_message_id={result.get('text_message_id')}"
        )
        time_module.sleep(2)
    print("ADMIN_SLIDES_OK " + " ".join(sent))
    db.checkpoint()
    return 0


def run_channel_audit() -> int:
    """Inspect Telegram without changing its delivery mode."""
    setup_logging()
    missing = validate_live_config()
    if missing:
        print("CHANNEL_AUDIT_ERROR missing=" + ",".join(missing))
        return 2
    telegram = TelegramAPI(
        env("TG_BOT_TOKEN"),
        env("TG_CHANNEL_ID", "@yoursanctuary_ru"),
        env("TG_ADMIN_CHAT_ID"),
    )
    try:
        hook = telegram.get_webhook_info()
        if hook.get("url"):
            print(f"CHANNEL_AUDIT webhook_active pending={hook.get('pending_update_count', 0)}")
            return 0
        updates = telegram.api_call(
            "getUpdates",
            {"limit": 100, "allowed_updates": json.dumps(["channel_post"])},
            timeout=30,
        )
    except TelegramError as exc:
        print(f"CHANNEL_AUDIT_ERROR telegram={exc}")
        return 3
    posts = [item["channel_post"] for item in updates if item.get("channel_post")]
    print(f"CHANNEL_AUDIT count={len(posts)}")
    for post in posts:
        text = str(post.get("caption") or post.get("text") or "").replace("\n", " ")[:90]
        print(f"CHANNEL_POST id={post.get('message_id')} date={post.get('date')} text={text}")
    return 0


def channel_post_url(username: str, message_id: Any) -> str:
    handle = (username or env("TG_CHANNEL_ID", "")).strip().lstrip("@")
    try:
        number = int(message_id)
    except (TypeError, ValueError):
        return ""
    if not handle or number <= 0:
        return ""
    return f"https://t.me/{handle}/{number}"


def _prune_feed_frames(db: GrowthDB, keep: int = 6) -> int:
    """Keep only the most recent live frames so a new series can be captured.

    The PWA feed is a fixed library of 30 frames. After several sessions every
    frame is already in ``feed_frames``, so the anti-repeat guard finds nothing
    new. A series only needs the frames of the latest post as its baseline; the
    rest of the archive is dropped. This does not change the capture algorithm.
    """
    with db.connection() as conn:
        conn.execute(
            "DELETE FROM feed_frames WHERE frame_hash NOT IN "
            "(SELECT frame_hash FROM feed_frames ORDER BY created_at DESC LIMIT ?)",
            (int(max(0, keep)),),
        )
        remaining = conn.execute("SELECT COUNT(*) AS n FROM feed_frames").fetchone()["n"]
    return int(remaining)


def run_burst(count: int = 3) -> int:
    """Publish N consecutive posts: different angle, composition and frames."""
    count = max(1, min(int(count), 5))
    setup_logging()
    print_header(f"серия из {count} постов в @yoursanctuary_ru")
    missing = validate_live_config()
    if missing:
        print("CLOUD_CONFIG_ERROR missing=" + ",".join(missing))
        return 2

    db = GrowthDB(db_path())
    db.init()
    kept_frames = _prune_feed_frames(db, keep=6)
    print(f"CLOUD_BURST_FRAMES kept={kept_frames}")
    telegram = TelegramAPI(
        env("TG_BOT_TOKEN"),
        env("TG_CHANNEL_ID", "@yoursanctuary_ru"),
        env("TG_ADMIN_CHAT_ID"),
    )
    try:
        info = verify_telegram(telegram)
    except TelegramError as exc:
        print(f"CLOUD_BURST_TELEGRAM_ERROR {exc}")
        return 3

    deepseek = editorial_deepseek()
    poster = ChannelPoster(
        db,
        telegram=telegram,
        deepseek=deepseek,
        scout=DribbbleScout(db, deepseek),
        media_generator=MediaGenerator(),
        content_pipeline=ContentPipeline(deepseek),
        dry_run=False,
    )
    burst_started = datetime.now(vladivostok_tz())
    today = burst_started.date().isoformat()
    # A per-burst stamp keeps slot names unique even if a series is retried on
    # the same day; posts.slot has a UNIQUE constraint.
    burst_stamp = burst_started.strftime("%H%M%S")
    channel_handle = info.get("channel_username") or env("TG_CHANNEL_ID", "")
    print(f"CLOUD_BURST_START count={count} channel={channel_handle} stamp={burst_stamp}")

    published: List[str] = []
    seen_angles: List[str] = []
    seen_compositions: List[int] = []
    for index in range(1, count + 1):
        slot = f"{today} burst-{burst_stamp}-{index}"
        try:
            result = poster.publish(slot=slot, force=True, deliver_reddit_kit=False)
        except Exception as exc:
            log.exception("Серия постов прервана на #%s", index)
            print(f"CLOUD_BURST_POST_ERROR index={index} error={str(exc)[:400]}")
            db.checkpoint()
            return 4
        if result.get("skipped"):
            print(f"CLOUD_BURST_POST_SKIPPED index={index} reason={result.get('reason')}")
            continue
        generated = result.get("generation")
        angle = result.get("angle") or {}
        message_id = (result.get("delivery") or {}).get("message_id")
        url = channel_post_url(channel_handle, message_id)
        composition = getattr(generated, "composition", -1)
        quality = getattr(generated, "quality", {}) or {}
        angle_key = str(angle.get("key") or "")
        seen_angles.append(angle_key)
        seen_compositions.append(composition)
        published.append(url)
        print(
            "CLOUD_BURST_POST "
            f"index={index} post_id={result.get('post_id')} message_id={message_id} "
            f"angle={angle_key} composition={composition} "
            f"quality={'ok' if quality.get('ok') else 'fail'} url={url}"
        )
        if index < count:
            delay = random.randint(15, 20)
            print(f"CLOUD_BURST_PAUSE seconds={delay}")
            time_module.sleep(delay)

    unique_ok = len(set(seen_angles)) == count and len(set(seen_compositions)) == count
    print(
        "CLOUD_BURST_OK "
        f"posts={len(published)} unique_angles={len(set(seen_angles))} "
        f"unique_compositions={len(set(seen_compositions))} unique_ok={str(unique_ok).lower()}"
    )
    print("CLOUD_BURST_LINKS " + " ".join(published))
    db.checkpoint()
    return 0 if unique_ok else 5


def run_cloud_tick(force_post: bool = False) -> int:
    """Один облачный проход: ритм дня, окна, Reddit-комплект и радар."""
    setup_logging()
    print_header("облачный тик GitHub Actions")
    missing = validate_live_config()
    if missing:
        print("CLOUD_CONFIG_ERROR missing=" + ",".join(missing))
        return 2

    db = GrowthDB(db_path())
    db.init()
    telegram = TelegramAPI(
        env("TG_BOT_TOKEN"),
        env("TG_CHANNEL_ID", "@yoursanctuary_ru"),
        env("TG_ADMIN_CHAT_ID"),
    )
    try:
        info = verify_telegram(telegram)
    except TelegramError as exc:
        print(f"CLOUD_TELEGRAM_ERROR {exc}")
        return 3

    print(
        f"Бот: @{info['bot']} · канал: {info['channel']} · "
        f"админ: {mask_secret(telegram.admin_chat_id)}"
    )
    now = datetime.now(vladivostok_tz())
    today = now.date().isoformat()
    anchor = db.ensure_rhythm_anchor(today)
    day_type = rhythm_day(now.date(), anchor)
    next_post = next_automatic_post(now, anchor)
    print(
        f"CLOUD_RHYTHM day={day_type} anchor={anchor} "
        f"next_post={next_post} now={now.isoformat(timespec='minutes')} "
        f"force={str(force_post).lower()}"
    )

    deepseek = editorial_deepseek()
    poster = ChannelPoster(
        db,
        telegram=telegram,
        deepseek=deepseek,
        scout=DribbbleScout(db, deepseek),
        media_generator=MediaGenerator(),
        content_pipeline=ContentPipeline(deepseek),
        dry_run=False,
    )
    radar = RadarWorker(db, telegram=telegram, deepseek=deepseek, dry_run=False)

    bridge = WebhookBridge.from_env()
    if bridge:
        if env("GITHUB_REF_NAME") == "main":
            try:
                print("AGENT_MESSAGES_ENABLED", bridge.enable_agent_messages(telegram))
            except Exception as exc:
                log.warning("Agent message routing not activated: %s", type(exc).__name__)
        print(f"WEBHOOK_SYNC {bridge.sync(db)}")
    elif not telegram.get_webhook_info().get("url"):
        stored_offset = db.get_meta("tg_update_offset")
        offset = int(stored_offset) if stored_offset and stored_offset.isdigit() else None
        for update in telegram.get_updates(offset=offset, timeout=0):
            callback = update.get("callback_query")
            if callback:
                poster.handle_review_callback(callback)
            db.set_meta("tg_update_offset", str(int(update["update_id"]) + 1))
    approved_sent = poster.publish_approved()
    print(f"CLOUD_REVIEW published={approved_sent}")

    slot = cloud_slot_for(now, day_type, force_post=force_post)
    tg_due = force_post  # Scheduled editorial delivery is handled by telegram-cadence.yml.
    posted = bool(approved_sent)
    if tg_due and slot:
        if db.slot_exists(slot):
            print(f"CLOUD_POST skipped=slot_exists slot={slot}")
        else:
            try:
                post_result = poster.publish(
                    slot=slot,
                    force=True,
                    deliver_reddit_kit=True,
                )
                if post_result.get("skipped"):
                    print(f"CLOUD_POST skipped={post_result.get('reason')} slot={slot}")
                else:
                    posted = True
                    delivery = post_result.get("delivery") or {}
                    reddit_kit = (post_result.get("reddit") or {}).get("status", "unknown")
                    print(
                        "CLOUD_POST published=true "
                        f"post_id={post_result.get('post_id')} "
                        f"slot={slot} media={post_result['media'].id} "
                        f"delivery={delivery.get('kind')} "
                        f"message_id={delivery.get('message_id')} "
                        f"source={post_result.get('source')} "
                        f"reddit_kit={reddit_kit}"
                    )
            except Exception as exc:
                log.exception("Облачная публикация не удалась")
                print(f"CLOUD_POST_ERROR {exc}")
                notify_critical(
                    telegram,
                    f"Не удалось опубликовать пост в Telegram: {str(exc)[:500]}",
                )
                db.checkpoint()
                return 4
    else:
        reason = "quiet_day" if day_type == "quiet" else "outside_window"
        print(f"CLOUD_POST skipped={reason}")

    # Two editorial opportunity reviews weekly, 13:15 Moscow (20:15 Vladivostok).
    radar_due = now.weekday() in (1, 4) and now.hour == 20
    if radar_due:
        try:
            stats = radar.scan()
            print(
                "CLOUD_RADAR "
                f"found={stats.get('found', 0)} "
                f"sent={stats.get('sent', 0)} "
                f"en={stats.get('sent_en', 0)} "
                f"ru={stats.get('sent_ru', 0)} "
                f"skipped={stats.get('skipped', 0)}"
            )
        except Exception as exc:
            log.exception("Облачный радар завершился ошибкой")
            print(f"CLOUD_RADAR_ERROR {exc}")
    else:
        reason = "quiet_day" if day_type == "quiet" else "outside_window"
        print(f"CLOUD_RADAR skipped={reason}")

    report_sent = send_weekly_report(db, telegram, now)
    if now.weekday() == 6 and 12 <= now.hour < 14:
        print(f"CLOUD_WEEKLY_REPORT checked=true sent={str(report_sent).lower()}")

    try:
        db.checkpoint()
    except Exception as exc:
        log.warning("Не удалось выполнить checkpoint SQLite: %s", exc)

    print(
        "CLOUD_TICK_OK "
        f"day={day_type} posted={str(posted).lower()} "
        f"radar_due={str(radar_due).lower()} "
        f"report_sent={str(report_sent).lower()} "
        f"db={db.path}"
    )
    return 0


class EveningSchedule:
    """Точные вечерние слоты с защитой от повторов после перезапуска."""

    def __init__(self, poster: ChannelPoster, notify):
        self.poster = poster
        self.notify = notify
        self.post_times = self._parse_times(env("POST_TIMES", "21:30,23:30"))
        self.tz = self._resolve_timezone()
        self.done: set[str] = set()

    @staticmethod
    def _parse_times(raw: str) -> List[tuple[int, int]]:
        result: List[tuple[int, int]] = []
        for chunk in raw.split(","):
            value = chunk.strip()
            if not value:
                continue
            try:
                hour_text, minute_text = value.split(":", 1)
                hour, minute = int(hour_text), int(minute_text)
            except (ValueError, AttributeError):
                log.warning("Некорректное время в POST_TIMES: %s", value)
                continue
            if 0 <= hour <= 23 and 0 <= minute <= 59:
                result.append((hour, minute))
        return result or [(21, 30), (23, 30)]

    @staticmethod
    def _resolve_timezone():
        name = env("TIMEZONE", "Asia/Vladivostok")
        try:
            return ZoneInfo(name)
        except ZoneInfoNotFoundError:
            log.warning(
                "Часовой пояс %s недоступен в системе, использую локальный.", name
            )
            return datetime.now().astimezone().tzinfo

    def tick(self) -> None:
        now = datetime.now(self.tz)
        for hour, minute in self.post_times:
            target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
            if not (target <= now < target + timedelta(minutes=10)):
                continue
            slot = f"{now.date().isoformat()} {hour:02d}:{minute:02d}"
            if slot in self.done:
                continue
            if self.poster.db.slot_exists(slot):
                self.done.add(slot)
                continue
            self.done.add(slot)
            log.info("Наступает вечерний слот %s", slot)
            try:
                result = self.poster.publish(slot=slot)
                if result.get('skipped'):
                    log.info('Evening post blocked: %s', result.get('reason'))
                    continue
                self.notify(
                    "Вечерний пост опубликован в канале.\n"
                    f"Кадр: {result['media'].title}\n"
                    f"Текст: {result['source']}"
                )
            except Exception as exc:
                log.exception("Ошибка вечерней публикации")
                self.notify(f"Ошибка вечерней публикации: {exc}")


def run_live() -> int:
    setup_logging()
    missing = validate_live_config()
    if missing:
        print_header("живой запуск")
        print("Не хватает настроек: " + ", ".join(missing))
        print()
        print(f"Откройте {ENV_PATH} и заполните три ключа:")
        print("  TG_BOT_TOKEN=123456:ABC...")
        print("  TG_ADMIN_CHAT_ID=123456789")
        print("  TG_CHANNEL_ID=@yoursanctuary_ru")
        print()
        print("Подробная инструкция — в README.md, раздел «Ключи».")
        return 2

    print_header("живая работа")
    db = GrowthDB(db_path())
    db.init()
    telegram = TelegramAPI(
        env("TG_BOT_TOKEN"),
        env("TG_CHANNEL_ID", "@yoursanctuary_ru"),
        env("TG_ADMIN_CHAT_ID"),
    )
    try:
        info = verify_telegram(telegram)
    except TelegramError as exc:
        print(f"Telegram не готов: {exc}")
        print("Проверьте, что бот добавлен в канал администратором и вы написали ему /start.")
        return 3

    print(f"Бот: @{info['bot']}")
    print(f"Канал: {info['channel']} (@{info['channel_username']})")
    print(f"Админ: {mask_secret(telegram.admin_chat_id)}")
    print()

    deepseek = editorial_deepseek()
    poster = ChannelPoster(
        db,
        telegram=telegram,
        deepseek=deepseek,
        scout=DribbbleScout(db, deepseek),
        media_generator=MediaGenerator(),
        content_pipeline=ContentPipeline(deepseek),
        dry_run=False,
    )
    radar = RadarWorker(db, telegram=telegram, deepseek=deepseek, dry_run=False)
    stop_event = threading.Event()

    def notify(text: str) -> None:
        try:
            telegram.send_message(telegram.admin_chat_id, text)
        except Exception as exc:
            log.warning("Не удалось уведомить админа: %s", exc)

    if telegram.get_webhook_info().get("url"):
        log.error("Локальный long polling недоступен при активном Telegram webhook")
        return 3

    notify(
        "Yoursanctuary Growth запущен.\n"
        f"Канал: @{info['channel_username'] or env('TG_CHANNEL_ID')}\n"
        f"Посты: {env('POST_TIMES', '21:30,23:30')} ({env('TIMEZONE', 'Asia/Vladivostok')})\n"
        f"Радар: каждые {max(1, env_int('RADAR_INTERVAL_HOURS', 2))} ч.\n"
        "Команды в личке: /post, /radar, /status, /help"
    )

    def radar_job() -> None:
        try:
            stats = radar.scan()
            log.info(
                "Радар завершён: найдено %s, отправлено %s, пропущено %s",
                stats["found"],
                stats["sent"],
                stats["skipped"],
            )
        except Exception:
            log.exception("Ошибка радара")

    def command_loop() -> None:
        offset: Optional[int] = None
        stored = db.get_meta("tg_update_offset")
        if stored and stored.isdigit():
            offset = int(stored)
        else:
            try:
                latest = telegram.get_updates(offset=-1, timeout=0)
                if latest:
                    offset = int(latest[-1]["update_id"]) + 1
                    db.set_meta("tg_update_offset", str(offset))
            except Exception as exc:
                log.warning("Не удалось инициализировать offset Telegram: %s", exc)

        while not stop_event.is_set():
            try:
                updates = telegram.get_updates(offset=offset, timeout=25)
            except TelegramError as exc:
                log.error("Long polling Telegram: %s", exc)
                stop_event.wait(10)
                continue
            except Exception as exc:
                log.error("Неожиданная ошибка long polling: %s", exc)
                stop_event.wait(10)
                continue

            for update in updates:
                update_id = int(update.get("update_id", 0))
                offset = update_id + 1
                db.set_meta("tg_update_offset", str(offset))
                callback = update.get("callback_query")
                if callback:
                    try:
                        poster.handle_review_callback(callback)
                    except Exception:
                        log.exception("Review callback failed")
                    continue
                message = update.get("message") or {}
                text = str(message.get("text") or "").strip()
                chat = message.get("chat") or {}
                from_user = message.get("from") or {}
                chat_id = str(chat.get("id") or "")
                from_id = str(from_user.get("id") or "")
                if not text or from_id != telegram.admin_chat_id or chat_id != from_id:
                    continue
                command = text.split()[0].split("@")[0].lower()
                if command == "/post":
                    notify("Проверяю возможность публикации…")
                    try:
                        result = poster.publish(force=True)
                        if result.get('skipped'):
                            notify('Статус согласования: ' + str(result.get('reason')))
                            continue
                        notify(
                            "Пост опубликован в канале.\n"
                            f"Кадр: {result['media'].title}\n"
                            f"Тип доставки: {result['delivery'].get('kind')}\n"
                            f"Текст: {result['source']}"
                        )
                    except Exception as exc:
                        log.exception("Ручная публикация /post не удалась")
                        notify(f"Не удалось опубликовать пост: {exc}")
                elif command == "/radar":
                    notify("Запускаю радар. Это может занять до минуты…")
                    try:
                        stats = radar.scan()
                        notify(
                            "Радар завершён.\n"
                            f"Кандидатов: {stats['found']}\n"
                            f"Отправлено карточек: {stats['sent']}\n"
                            f"Пропущено: {stats['skipped']}"
                        )
                    except Exception as exc:
                        notify(f"Ошибка радара: {exc}")
                elif command == "/status":
                    stats = db.stats()
                    notify(
                        "Статус Yoursanctuary Growth\n"
                        f"Постов: {stats['posts']}\n"
                        f"Слайдов 4:5: {stats['media_used']}\n"
                        f"Найдено обсуждений: {stats['discussions_found']}\n"
                        f"Отправлено карточек: {stats['discussions_sent']}"
                    )
                elif command in {"/start", "/help"}:
                    notify(
                        "Yoursanctuary Growth\n\n"
                        "/post — проверить доступность публикации\n"
                        "/radar — проверить обсуждения сейчас\n"
                        "/status — статистика\n"
                        "/help — эта справка\n\n"
                        "Автоматически: посты в 21:30 и 23:30, радар каждые 2 часа."
                    )

    poller = threading.Thread(target=command_loop, name="telegram-commands", daemon=True)
    poller.start()

    interval = max(1, env_int("RADAR_INTERVAL_HOURS", 2))
    schedule.every(interval).hours.do(radar_job)

    evening = EveningSchedule(poster, notify)
    log.info(
        "Планировщик запущен: посты %s, радар каждые %s ч., таймзона %s",
        ", ".join(f"{h:02d}:{m:02d}" for h, m in evening.post_times),
        interval,
        evening.tz,
    )

    if env_bool("RADAR_SCAN_ON_START", False):
        threading.Timer(20, radar_job).start()

    try:
        while not stop_event.is_set():
            try:
                schedule.run_pending()
                poster.publish_approved()
            except Exception:
                log.exception("Ошибка планировщика")
            evening.tick()
            stop_event.wait(10)
    except KeyboardInterrupt:
        print("\nОстанавливаю бота…")
    finally:
        stop_event.set()
        notify("Yoursanctuary Growth остановлен.")
        log.info("Бот остановлен")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    load_env()
    args = parse_args(argv)
    if args.force_post and not args.cloud_tick:
        print("Флаг --force-post используется только вместе с --cloud-tick.")
        return 2
    if (
        not args.dry_run
        and not args.live
        and not args.cloud_tick
        and not args.cloud_preview
        and not args.admin_test
        and not args.pixabay_test
        and not args.pixabay_preview
        and not args.cloud_review_test
        and not args.admin_slides
        and not args.channel_audit
        and args.burst is None
    ):
        parse_args(["--help"])
        return 2
    if args.dry_run:
        setup_logging()
        return run_dry_run()
    if args.cloud_preview:
        return run_cloud_preview()
    if args.admin_test:
        return run_admin_test()
    if args.pixabay_test:
        return run_pixabay_test()
    if args.pixabay_preview:
        return run_pixabay_preview()
    if args.cloud_review_test:
        return run_cloud_review_test()
    if args.admin_slides:
        return run_admin_slides(args.admin_slides)
    if args.channel_audit:
        return run_channel_audit()
    if args.burst is not None:
        return run_burst(args.burst)
    if args.cloud_tick:
        return run_cloud_tick(force_post=args.force_post)
    return run_live()


if __name__ == "__main__":
    raise SystemExit(main())
