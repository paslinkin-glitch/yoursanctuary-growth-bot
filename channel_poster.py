"""Вечерние посты в @yoursanctuary_ru: один статичный слайд 1080x1350.

Никаких MP4, каталога обложек и внешних медиа: бот сам снимает живой кадр
production-PWA, собирает студийную фотографию 4:5 и проверяет её Quality
Gate. Публичный каталог сайта больше не скачивается — ссылка на
https://yoursanctuary.ru остаётся только в тексте поста.
"""
from __future__ import annotations

import html
import logging
import threading
import json
import uuid
from dataclasses import dataclass
from typing import Any, Dict, Optional

from ai_client import DeepSeekClient
from config import env, env_bool
from free_editor import FreeEditor
from content_pipeline import ContentPipeline, MARKETING_ANGLES
from db import GrowthDB
from dribbble_scout import DribbbleScout
from media_generator import GeneratedMedia, MediaGenerator
from telegram_client import TelegramAPI, TelegramError

log = logging.getLogger(__name__)

MAX_CAPTION = 1024
SCREEN_DESCRIPTION = (
    "A real live Zero Reels frame from the Yoursanctuary feed, after several "
    "upward swipes and a native 1200 ms touch hold, with the app's own aura and "
    "a short whisper. No external art, badges or overlays."
)


@dataclass(frozen=True)
class SlideMeta:
    """То, что нужно отчёту и базе: слайд без обложек и видео."""

    id: str
    title: str
    stage: str
    reference_url: str

    @property
    def poster_url(self) -> str:
        # Оставлено для отчётов, которые ещё называют ссылку «медиа».
        return self.reference_url


class ChannelPoster:
    def __init__(
        self,
        db: GrowthDB,
        *,
        telegram: Optional[TelegramAPI] = None,
        deepseek: Optional[DeepSeekClient] = None,
        scout: Optional[DribbbleScout] = None,
        media_generator: Optional[MediaGenerator] = None,
        content_pipeline: Optional[ContentPipeline] = None,
        dry_run: bool = False,
    ):
        self.db = db
        self.telegram = telegram
        self.deepseek = deepseek or DeepSeekClient()
        self.scout = scout
        self.media_generator = media_generator
        self.content_pipeline = content_pipeline or ContentPipeline(self.deepseek)
        self.last_ai_error = ""
        self.dry_run = dry_run
        self._lock = threading.Lock()
        self._pixabay_poster = None

    def _pixabay_ready(self) -> bool:
        # v171 is Pixabay-first. The old nature/studio path is only a
        # deliberate migration switch, never the default.
        return not env_bool("YS_ALLOW_LEGACY_NATURE", False)

    def _pixabay(self):
        if self._pixabay_poster is None:
            from pixabay_editorial import PixabayPoster

            self._pixabay_poster = PixabayPoster(
                db=self.db,
                telegram=self.telegram,
                deepseek=self.deepseek,
            )
        return self._pixabay_poster

    def _theme(self, slot: Optional[str], index: int = 0) -> str:
        slot_time = slot.rsplit(" ", 1)[-1] if slot else ""
        if slot_time.startswith("23:"):
            return "бессонница и остановка мыслей"
        if slot_time.startswith("21:"):
            return "тишина после перегруза"
        return [
            "тишина после перегруза",
            "когда мысли не останавливаются",
            "бессонница и попытка не бороться",
            "усталость от телефона и ленты",
            "остановка среди дня, в котором слишком много шума",
            "мягкое завершение вечера",
        ][index % 6]

    def _next_angle(self) -> Dict[str, Any]:
        index = self.db.next_marketing_angle(len(MARKETING_ANGLES))
        return MARKETING_ANGLES[index]

    def _generated_item(self, reference: Dict[str, Any], generated: GeneratedMedia) -> SlideMeta:
        title = str(reference.get("title") or reference.get("id") or "Zero Reels")
        return SlideMeta(
            id=f"studio-{reference.get('id')}",
            title=f"Zero Reels · {title[:70]}",
            stage=f"studio_photo_{generated.composition}",
            reference_url=str(reference.get("url") or ""),
        )

    def _pipeline_ready(self) -> bool:
        return bool(self.scout and self.media_generator)

    def preview_generated(
        self,
        slot: Optional[str] = None,
        kind: Optional[str] = None,
        composition: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Поиск референса, съёмка кадра и двуязычный текст без публикации."""
        if self._pixabay_ready():
            return self._pixabay().preview(slot=slot)
        if not self._pipeline_ready():
            raise RuntimeError("Dribbble-пайплайн не настроен")
        reference = self.scout.find_reference()
        theme = self._theme(slot)
        angle = self._next_angle()
        bilingual = self.content_pipeline.generate(
            reference,
            None,
            theme,
            screen={"state": "feed", "description": SCREEN_DESCRIPTION},
            angle=angle,
        )
        generated = self.media_generator.generate(
            reference,
            "photo",
            db=self.db,
            composition_override=composition,
            slide_text={
                "ru_headline": bilingual.slide_headline_ru,
                "ru_subhead": bilingual.slide_subhead_ru,
                "en_headline": bilingual.slide_headline_en,
                "en_subhead": bilingual.slide_subhead_en,
            },
        )
        media = self._generated_item(reference, generated)
        return {
            "reference": reference,
            "media": media,
            "theme": theme,
            "text": bilingual.ru_text,
            "source": bilingual.source,
            "bilingual": bilingual,
            "generation": generated,
            "reddit_mode": "telegram_dm",
            "angle": angle,
        }

    def _deliver_reddit_kit(
        self,
        generated: GeneratedMedia,
        bilingual,
        bilingual_id: int,
    ) -> Dict[str, Any]:
        """Отправляет админу медиа + Title/Body блоками pre для ручной публикации."""
        media_message_id = None
        text_message_id = None
        media_error = ""
        text_error = ""
        admin_image = generated.secondary_image_path or generated.image_path
        try:
            media_result = self.telegram.send_media_to(
                self.telegram.admin_chat_id,
                image_path=admin_image,
            )
            media_message_id = media_result.get("message_id")
        except TelegramError as exc:
            media_error = str(exc)[:400]
            log.error("CLOUD_REDDIT_KIT_MEDIA_ERROR %s", media_error)

        title = html.escape(bilingual.en_title.strip(), quote=False)
        body = html.escape(bilingual.en_text.strip(), quote=False)
        text = (
            "🇬🇧 Готовый пост для Reddit (скопируйте и вставьте в приложение)\n\n"
            "<b>Заголовок (Title)</b>\n"
            f"<pre>{title}</pre>\n\n"
            "<b>Текст поста (Body)</b>\n"
            f"<pre>{body}</pre>"
        )
        if len(text) > 4096:
            body = body[:2800].rsplit(" ", 1)[0] + "…"
            text = (
                "🇬🇧 Готовый пост для Reddit (скопируйте и вставьте в приложение)\n\n"
                "<b>Заголовок (Title)</b>\n"
                f"<pre>{title}</pre>\n\n"
                "<b>Текст поста (Body)</b>\n"
                f"<pre>{body}</pre>"
            )
        try:
            text_result = self.telegram.send_message(
                self.telegram.admin_chat_id,
                text,
                parse_mode="HTML",
                disable_web_page_preview=True,
            )
            text_message_id = text_result.get("message_id")
        except TelegramError as exc:
            text_error = str(exc)[:400]
            log.error("CLOUD_REDDIT_KIT_TEXT_ERROR %s", text_error)

        if media_message_id and text_message_id:
            status = "delivered_to_admin"
            error = ""
            log.info(
                "CLOUD_REDDIT_KIT_SENT media=%s text=%s kind=%s",
                media_message_id,
                text_message_id,
                generated.kind,
            )
        else:
            status = "error"
            error = "; ".join(x for x in (media_error, text_error) if x)
            log.error("CLOUD_REDDIT_KIT_ERROR %s", error)

        self.db.mark_reddit_result(
            bilingual_id,
            status=status,
            error=error,
        )
        return {
            "status": status,
            "media_message_id": media_message_id,
            "text_message_id": text_message_id,
            "reason": error,
            "url": "",
            "post_id": "",
        }

    def _review_buttons(self, text: str, prefix: str, item_id: str) -> None:
        from webhook_bridge import WebhookBridge
        bridge = WebhookBridge.from_env()
        if bridge:
            self.db.persist_cloud_state(env("GITHUB_REF_NAME"))
            bridge.register([(prefix, item_id)])
        self.telegram.api_call("sendMessage", {
            "chat_id": self.telegram.admin_chat_id,
            "text": text,
            "reply_markup": json.dumps({"inline_keyboard": [[
                {"text": "Утвердить", "callback_data": f"{prefix}:yes:{item_id}"},
                {"text": "Отклонить", "callback_data": f"{prefix}:no:{item_id}"},
            ]]}),
        })

    def _publish_generated(self, slot: Optional[str], deliver_reddit_kit: bool = True) -> Dict[str, Any]:
        if self._pixabay_ready():
            return self._pixabay().create_draft(slot)
        if slot and self.db.review_slot_exists(slot):
            return {"skipped": True, "reason": "draft_exists"}
        if not self.db.next_reference():
            # Discovery is intentionally not invoked here: its existing AI
            # evaluation can consume paid API balance.
            reference = self.db.pending_reference()
            if not reference:
                from dribbble_scout import DribbbleScout
                reference = DribbbleScout(self.db, FreeEditor()).propose_reference()
            ref_id = str(reference["id"])
            if len(ref_id.encode("utf-8")) > 48:
                raise RuntimeError("Reference ID exceeds Telegram callback limit")
            if self.db.get_meta("review_ref_sent:" + ref_id):
                return {"skipped": True, "reason": "reference_pending"}
            self.telegram.api_call("sendPhoto", {
                "chat_id": self.telegram.admin_chat_id,
                "photo": reference["image_url"],
                "caption": str(reference.get("url") or "")[:1024],
            })
            self._review_buttons(
                "Референс: " + str(reference.get("title") or ref_id)
                + "\n" + str(reference.get("recipe") or reference.get("reason") or ""),
                "ref", ref_id,
            )
            self.db.set_meta("review_ref_sent:" + ref_id, "1")
            return {"skipped": True, "reason": "reference_pending"}
        reference = self.db.next_reference()
        if not reference:
            return {"skipped": True, "reason": "reference_pending"}
        angle = self._next_angle()
        bilingual = ContentPipeline(FreeEditor()).generate(
            reference, None, self._theme(slot),
            screen={"state": "feed", "description": SCREEN_DESCRIPTION},
            angle=angle,
        )
        generated = self.media_generator.generate(
            reference, "photo", db=self.db,
            slide_text={
                "ru_headline": bilingual.slide_headline_ru,
                "ru_subhead": bilingual.slide_subhead_ru,
                "en_headline": bilingual.slide_headline_en,
                "en_subhead": bilingual.slide_subhead_en,
            },
        )
        if generated.quality.get("internal_only"):
            return {"skipped": True, "reason": "test_route_internal_only"}
        if not generated.quality.get("ok"):
            return {"skipped": True, "reason": "quality_failed"}
        caption = bilingual.ru_text
        if not caption or len(caption) > MAX_CAPTION:
            return {"skipped": True, "reason": "caption_invalid"}
        draft_id = uuid.uuid4().hex
        if not self.db.save_review_draft(draft_id, slot, str(reference["id"]), caption):
            return {"skipped": True, "reason": "draft_exists"}
        delivered = self.telegram.send_media_to(
            self.telegram.admin_chat_id, image_path=generated.image_path,
            caption=caption, parse_mode="HTML",
        )
        message_id = delivered.get("message_id")
        if not message_id:
            raise RuntimeError("Telegram draft message ID missing")
        self.db.set_review_message(draft_id, int(message_id))
        self._review_buttons("Черновик " + draft_id[:8], "draft", draft_id)
        return {"skipped": True, "reason": "draft_pending", "draft_id": draft_id}

    def publish_approved(self) -> int:
        """Copy the exact reviewed Telegram photo; no regeneration or paid calls."""
        if self.dry_run or not self.telegram:
            return 0
        if not env_bool("YS_PUBLISH_APPROVED", False):
            return 0
        count = 0
        for draft_id in self.db.approved_review_ids()[:1]:
            draft = self.db.claim_approved_draft(draft_id)
            if not draft:
                continue
            if env_bool("GITHUB_ACTIONS"):
                if env("GITHUB_REF_NAME") != "main":
                    raise RuntimeError("Публичная публикация разрешена только из main")
                self.db.persist_cloud_state("main")
            try:
                result = self.telegram.api_call("copyMessage", {
                    "chat_id": self.telegram.channel_id,
                    "from_chat_id": self.telegram.admin_chat_id,
                    "message_id": draft["admin_message_id"],
                })
                if not result or not result.get("message_id"):
                    raise RuntimeError("Missing publication message ID")
            except Exception:
                self.db.finish_review_delivery(draft_id, False)
                log.exception("Approved draft delivery uncertain: %s", draft_id)
                continue
            self.db.finish_review_delivery(draft_id, True)
            count += 1
        return count

    def handle_review_callback(self, callback: Dict[str, Any]) -> bool:
        data = str(callback.get("data") or "")
        parts = data.split(":", 2)
        if len(parts) != 3 or parts[0] not in {"ref", "draft", "test"}:
            return False
        user = str((callback.get("from") or {}).get("id") or "")
        chat = str(((callback.get("message") or {}).get("chat") or {}).get("id") or "")
        valid = user == self.telegram.admin_chat_id and chat == user
        changed = False
        if valid and parts[1] in {"yes", "no"}:
            if parts[0] == "ref":
                changed = self.db.review_reference(parts[2], parts[1] == "yes")
            elif parts[0] == "draft":
                changed = self.db.decide_review_draft(parts[2], parts[1] == "yes")
            else:
                key = "review_test:" + parts[2]
                with self.db.connection() as conn:
                    changed = conn.execute(
                        "UPDATE meta SET value=? WHERE key=? AND value='pending'", (parts[1], key)
                    ).rowcount == 1
        self.telegram.api_call("answerCallbackQuery", {
            "callback_query_id": callback["id"],
            "text": "Решение сохранено" if changed else "Действие недоступно",
        })
        if changed:
            self.telegram.api_call("editMessageReplyMarkup", {
                "chat_id": chat,
                "message_id": callback["message"]["message_id"],
                "reply_markup": json.dumps({"inline_keyboard": []}),
            })
        return True

    def admin_test(
        self,
        kind: Optional[str] = None,
        composition: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Собрать один слайд и отправить его только в личку админу."""
        if self._pixabay_ready():
            return self._pixabay().admin_test()
        if not self.telegram:
            raise RuntimeError("Telegram не настроен")
        result = self.preview_generated(composition=composition)
        generated = result["generation"]
        caption = "Тест Growth Bot\n\n" + result["bilingual"].ru_text
        if len(caption) <= MAX_CAPTION:
            media = self.telegram.send_media_to(
                self.telegram.admin_chat_id,
                image_path=generated.image_path,
                caption=caption,
                parse_mode="HTML",
            )
            text_id = None
            media_id = media.get("message_id")
        else:
            media = self.telegram.send_media_to(
                self.telegram.admin_chat_id,
                image_path=generated.image_path,
            )
            media_id = media.get("message_id")
            message = self.telegram.send_message(
                self.telegram.admin_chat_id,
                caption,
                parse_mode="HTML",
            )
            text_id = message.get("message_id")
        if not media_id:
            raise RuntimeError("Telegram test message ID missing")
        if env_bool("YS_REQUIRE_CLOUDFLARE"):
            test_id = uuid.uuid4().hex
            self.db.set_meta("review_test:" + test_id, "pending")
            self.db.set_meta("cloudflare_test_id", test_id)
            self._review_buttons("Тест кнопок Cloudflare · " + test_id[:8], "test", test_id)
        engine = str(getattr(generated, "engine", "") or "static:photo")
        try:
            self.telegram.send_message(
                self.telegram.admin_chat_id,
                f"Движок: {engine.upper()}\n"
                f"Композиция: {generated.composition + 1}/4 · "
                f"сетка: {generated.layout.get('align', '?')} · "
                f"система: {generated.design or 'spatial-editorial-2026'}\n"
                f"Quality Gate: {'ok' if generated.quality.get('ok') else 'fail'} "
                f"(sharpness={generated.quality.get('sharpness')})",
            )
        except Exception as exc:
            log.warning("Не удалось отправить engine-пометку: %s", exc)
        log.info(
            "ADMIN_TEST_SENT media=%s text=%s state=%s composition=%s engine=%s",
            media_id,
            text_id,
            getattr(generated, "screen_state", ""),
            getattr(generated, "composition", ""),
            engine,
        )
        return {
            "reference": result["reference"],
            "media": result["media"],
            "generation": generated,
            "bilingual": result["bilingual"],
            "media_message_id": media_id,
            "text_message_id": text_id,
        }

    def publish(
        self,
        *,
        slot: Optional[str] = None,
        force: bool = False,
        deliver_reddit_kit: bool = True,
    ) -> Dict[str, Any]:
        if self.dry_run:
            raise RuntimeError("publish() недоступен в режиме предпросмотра")
        if not self.telegram:
            raise RuntimeError("Telegram не настроен")
        if slot and not force and self.db.slot_exists(slot):
            return {"skipped": True, "reason": f"Слот {slot} уже опубликован"}

        with self._lock:
            return self._publish_generated(
                slot,
                deliver_reddit_kit=deliver_reddit_kit,
            )


def format_preview_generated(index: int, preview: Dict[str, Any]) -> str:
    """Показать будущий слайд в консоли, не отправляя его в Telegram."""
    if preview.get("version") or preview.get("image"):
        from pixabay_editorial import format_pixabay_preview

        return format_pixabay_preview(preview)
    reference = preview["reference"]
    generation: GeneratedMedia = preview["generation"]
    source_label = {
        "deepseek": "DeepSeek",
        "openai": "ChatGPT",
    }.get(str(preview.get("source") or ""), "локальный редактор (резерв)")
    quality = generation.quality or {}
    return (
        f"\n{'=' * 68}\n"
        f"СЛАЙД {index} ДЛЯ @yoursanctuary_ru · 1080x1350 (4:5)\n"
        f"{'=' * 68}\n"
        f"Референс: {reference.get('title') or reference.get('id')} · {reference.get('url', '')}\n"
        f"Тема: {preview['theme']}\n"
        f"Угол: {preview['angle'].get('key')} — {preview['angle'].get('ru_headline')}\n"
        f"Текст написан: {source_label}\n"
        f"Композиция: {generation.composition + 1}/4 · фон: {', '.join(generation.scenes[:3])}\n"
        f"Система: {generation.design or 'spatial-editorial-2026'} · "
        f"сетка: {generation.layout.get('align', '?')}\n"
        f"Quality Gate: {'ok' if quality.get('ok') else 'fail'} "
        f"(luma={quality.get('luma')}, sharpness={quality.get('sharpness')})\n"
        f"Файлы: {generation.image_path}\n"
        f"        {generation.secondary_image_path}\n"
        f"{'-' * 68}\n"
        f"{preview['text']}\n"
    )
