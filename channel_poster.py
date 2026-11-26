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
from dataclasses import dataclass
from typing import Any, Dict, Optional

from ai_client import DeepSeekClient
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

    def _publish_generated(self, slot: Optional[str], deliver_reddit_kit: bool = True) -> Dict[str, Any]:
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
        self.last_ai_error = getattr(self.content_pipeline, "last_error", "")
        generated = self.media_generator.generate(
            reference,
            "photo",
            db=self.db,
            slide_text={
                "ru_headline": bilingual.slide_headline_ru,
                "ru_subhead": bilingual.slide_subhead_ru,
                "en_headline": bilingual.slide_headline_en,
                "en_subhead": bilingual.slide_subhead_en,
            },
        )
        media = self._generated_item(reference, generated)
        if (
            self.last_ai_error
            and self.telegram
            and any(
                token in self.last_ai_error.lower()
                for token in ("401", "402", "баланс", "balance", "insufficient")
            )
        ):
            try:
                self.telegram.send_message(
                    self.telegram.admin_chat_id,
                    "⚠️ DeepSeek: критическая ошибка ключа или баланса. "
                    f"Последний пост собран локальным резервом. {self.last_ai_error[:300]}",
                )
            except Exception as exc:
                log.warning("Не удалось отправить critical-alert: %s", exc)

        caption = bilingual.ru_text
        generated_id = self.db.save_generated_media(
            reference_id=str(reference["id"]),
            kind=generated.kind,
            provider=generated.provider,
            prompt=generated.prompt,
            negative_prompt=generated.negative_prompt,
            image_path=generated.image_path,
            video_path="",
            width=generated.width,
            height=generated.height,
        )
        result = self.telegram.publish_generated_post(
            caption=caption,
            image_path=generated.image_path,
        )
        post_id = self.db.record_post(
            media_url=media.poster_url,
            media_id=media.id,
            stage=media.stage,
            caption=caption,
            telegram_message_id=result.get("message_id"),
            delivery_kind=result.get("kind", "unknown"),
            slot=slot,
        )
        bilingual_id = self.db.save_bilingual_post(
            post_id=post_id,
            ru_text=bilingual.ru_text,
            en_title=bilingual.en_title,
            en_text=bilingual.en_text,
            content_source=bilingual.source,
            ru_message_id=result.get("message_id"),
        )
        if deliver_reddit_kit:
            reddit_result = self._deliver_reddit_kit(
                generated,
                bilingual,
                bilingual_id,
            )
        else:
            reddit_result = {
                "status": "skipped",
                "reason": "delivery_disabled",
                "url": "",
                "post_id": "",
            }
        self.db.mark_generated_media_posted(
            generated_id,
            post_id=post_id,
            telegram_message_id=result.get("message_id"),
        )
        self.db.mark_reference_used(str(reference["id"]))
        log.info(
            "Студийный слайд #%s опубликован: ref=%s composition=%s quality=%s delivery=%s reddit=%s",
            post_id,
            reference["id"],
            generated.composition,
            generated.quality.get("ok"),
            result.get("kind"),
            reddit_result.get("status"),
        )
        return {
            "post_id": post_id,
            "media": media,
            "theme": theme,
            "text": caption,
            "source": bilingual.source,
            "delivery": result,
            "reference": reference,
            "generation": generated,
            "bilingual": bilingual,
            "bilingual_id": bilingual_id,
            "angle": angle,
            "reddit": reddit_result,
        }

    def admin_test(
        self,
        kind: Optional[str] = None,
        composition: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Собрать один слайд и отправить его только в личку админу."""
        if not self.telegram:
            raise RuntimeError("Telegram не настроен")
        result = self.preview_generated(composition=composition)
        generated = result["generation"]
        caption = result["bilingual"].ru_text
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
    reference = preview["reference"]
    generation: GeneratedMedia = preview["generation"]
    source_label = "DeepSeek" if preview["source"] == "deepseek" else "локальный редактор (резерв)"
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
