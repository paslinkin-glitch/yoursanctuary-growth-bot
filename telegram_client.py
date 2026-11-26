"""Аккуратный клиент Telegram Bot API для проекта Yoursanctuary Growth."""
from __future__ import annotations

import io
import logging
import os
import time
from pathlib import Path
from typing import Any, Dict, Optional

import requests

log = logging.getLogger(__name__)


class TelegramError(RuntimeError):
    """Ошибка Telegram без утечки токена в текст исключения."""


class TelegramAPI:
    def __init__(self, token: str, channel_id: str, admin_chat_id: str):
        self.token = (token or "").strip()
        self.channel_id = (channel_id or "").strip()
        self.admin_chat_id = (admin_chat_id or "").strip()
        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": "YoursanctuaryGrowthBot/1.0 (+https://yoursanctuary.ru)",
            }
        )
        api_base = os.getenv("TG_API_BASE_URL", "https://api.telegram.org").strip()
        self.api_base = (api_base or "https://api.telegram.org").rstrip("/")
        self.base_url = f"{self.api_base}/bot{self.token}"

    # ------------------------------------------------------------------
    # Низкий уровень
    # ------------------------------------------------------------------
    def _redact(self, text: str) -> str:
        if not self.token:
            return text
        return str(text).replace(self.token, "<TOKEN>")

    def api_call(
        self,
        method: str,
        payload: Optional[Dict[str, Any]] = None,
        *,
        files: Optional[Dict[str, Any]] = None,
        timeout: int = 35,
    ) -> Any:
        if not self.token:
            raise TelegramError("TG_BOT_TOKEN не задан")
        url = f"{self.base_url}/{method}"
        last_error = ""
        for attempt in range(3):
            try:
                response = self.session.post(
                    url,
                    data=payload or {},
                    files=files,
                    timeout=(10, timeout),
                )
            except requests.RequestException as exc:
                last_error = self._redact(str(exc))
                if attempt < 2:
                    time.sleep(2 + attempt * 2)
                    continue
                raise TelegramError(f"Сеть Telegram недоступна: {last_error}") from None

            try:
                data = response.json()
            except ValueError:
                snippet = response.text[:200].replace("\n", " ")
                raise TelegramError(
                    f"Telegram вернул не-JSON (HTTP {response.status_code}): {snippet}"
                ) from None

            if data.get("ok"):
                return data.get("result")

            description = str(data.get("description") or "неизвестная ошибка")
            description = self._redact(description)
            retry_after = data.get("parameters", {}).get("retry_after")
            if retry_after and attempt < 2:
                time.sleep(min(int(retry_after) + 1, 30))
                continue
            if response.status_code >= 500 and attempt < 2:
                time.sleep(3 + attempt * 2)
                continue
            raise TelegramError(f"{method}: {description}")

        raise TelegramError(f"{method}: {last_error or 'не удалось выполнить запрос'}")

    # ------------------------------------------------------------------
    # Основные операции
    # ------------------------------------------------------------------
    def get_me(self) -> Dict[str, Any]:
        return self.api_call("getMe", timeout=20)

    def get_chat(self, chat_id: str) -> Dict[str, Any]:
        return self.api_call("getChat", {"chat_id": chat_id}, timeout=20)

    def delete_webhook(self) -> None:
        try:
            self.api_call(
                "deleteWebhook",
                {"drop_pending_updates": False},
                timeout=20,
            )
        except TelegramError as exc:
            log.warning("Не удалось снять webhook: %s", exc)

    def send_message(
        self,
        chat_id: str,
        text: str,
        *,
        parse_mode: Optional[str] = None,
        disable_web_page_preview: bool = True,
    ) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "chat_id": chat_id,
            "text": text[:4096],
            "disable_web_page_preview": "true" if disable_web_page_preview else "false",
        }
        if parse_mode:
            payload["parse_mode"] = parse_mode
        return self.api_call("sendMessage", payload, timeout=30)

    def _send_photo_url(self, photo_url: str, caption: str) -> Dict[str, Any]:
        return self.api_call(
            "sendPhoto",
            {"chat_id": self.channel_id, "photo": photo_url, "caption": caption[:1024]},
            timeout=60,
        )

    def _download_photo(self, photo_url: str) -> tuple[bytes, str, str]:
        response = self.session.get(photo_url, timeout=(10, 45))
        response.raise_for_status()
        content = response.content
        if not content:
            raise TelegramError("пустой файл обложки")
        if len(content) > 9_500_000:
            raise TelegramError("обложка больше 9,5 МБ")
        content_type = (response.headers.get("Content-Type") or "image/webp").lower()
        filename = "poster.webp"
        if "jpeg" in content_type or "jpg" in content_type:
            filename = "poster.jpg"
        elif "png" in content_type:
            filename = "poster.png"

        # Pillow не обязателен, но если он есть — надёжно превращаем WebP в JPEG.
        if "webp" in content_type or "webp" in filename:
            try:
                from PIL import Image  # type: ignore

                image = Image.open(io.BytesIO(content)).convert("RGB")
                out = io.BytesIO()
                image.save(out, format="JPEG", quality=91, optimize=True)
                content = out.getvalue()
                filename = "poster.jpg"
                content_type = "image/jpeg"
            except Exception:
                pass

        return content, filename, content_type

    def _send_photo_upload(self, photo_url: str, caption: str) -> Dict[str, Any]:
        content, filename, content_type = self._download_photo(photo_url)
        files = {"photo": (filename, content, content_type)}
        return self.api_call(
            "sendPhoto",
            {"chat_id": self.channel_id, "caption": caption[:1024]},
            files=files,
            timeout=90,
        )

    def _send_video_url(self, video_url: str, caption: str) -> Dict[str, Any]:
        return self.api_call(
            "sendVideo",
            {
                "chat_id": self.channel_id,
                "video": video_url,
                "caption": caption[:1024],
                "supports_streaming": "true",
            },
            timeout=90,
        )

    def _send_photo_file(
        self,
        image_path: str,
        caption: str,
        *,
        chat_id: Optional[str] = None,
        parse_mode: Optional[str] = None,
    ) -> Dict[str, Any]:
        path = Path(image_path)
        if not path.exists() or path.stat().st_size < 1:
            raise TelegramError("файл изображения не найден")
        files = {"photo": (path.name, path.read_bytes(), "image/jpeg")}
        payload: Dict[str, Any] = {"chat_id": chat_id or self.channel_id}
        if caption:
            payload["caption"] = caption[:1024]
            if parse_mode:
                payload["parse_mode"] = parse_mode
        return self.api_call(
            "sendPhoto",
            payload,
            files=files,
            timeout=90,
        )

    def _send_video_file(
        self,
        video_path: str,
        caption: str,
        *,
        chat_id: Optional[str] = None,
        parse_mode: Optional[str] = None,
    ) -> Dict[str, Any]:
        path = Path(video_path)
        if not path.exists() or path.stat().st_size < 1:
            raise TelegramError("файл видео не найден")
        files = {"video": (path.name, path.read_bytes(), "video/mp4")}
        payload: Dict[str, Any] = {
            "chat_id": chat_id or self.channel_id,
            "supports_streaming": "true",
            "width": "1080",
            "height": "1920",
            "duration": "6",
        }
        if caption:
            payload["caption"] = caption[:1024]
            if parse_mode:
                payload["parse_mode"] = parse_mode
        return self.api_call(
            "sendVideo",
            payload,
            files=files,
            timeout=180,
        )

    def publish_generated_post(
        self,
        caption: str,
        image_path: str,
        video_path: str = "",
        *,
        parse_mode: Optional[str] = "HTML",
    ) -> Dict[str, Any]:
        """Публикует локально сгенерированный кадр или видео-петлю."""
        video_error = ""
        if video_path:
            try:
                message = self._send_video_file(
                    video_path,
                    caption,
                    parse_mode=parse_mode,
                )
                return {"kind": "video_file", "message_id": message.get("message_id")}
            except TelegramError as exc:
                video_error = str(exc)
                log.warning("sendVideo файлом не сработал: %s", video_error)

        if image_path:
            try:
                message = self._send_photo_file(
                    image_path,
                    caption,
                    parse_mode=parse_mode,
                )
                return {
                    "kind": "photo_file",
                    "message_id": message.get("message_id"),
                    "note": video_error,
                }
            except TelegramError as exc:
                log.warning("sendPhoto файлом не сработал: %s", exc)

        message = self.send_message(
            self.channel_id,
            caption,
            parse_mode=parse_mode,
        )
        return {
            "kind": "message",
            "message_id": message.get("message_id"),
            "note": video_error,
        }

    def send_media_to(
        self,
        chat_id: str,
        image_path: str,
        video_path: str = "",
        caption: str = "",
        *,
        parse_mode: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Отправляет готовый кадр или видео в личку без текста поста."""
        video_error = ""
        if video_path:
            try:
                message = self._send_video_file(
                    video_path,
                    caption,
                    chat_id=chat_id,
                    parse_mode=parse_mode,
                )
                return {"kind": "video_file", "message_id": message.get("message_id")}
            except TelegramError as exc:
                video_error = str(exc)
                log.warning("sendVideo для админа не сработал: %s", video_error)

        if image_path:
            try:
                message = self._send_photo_file(
                    image_path,
                    caption,
                    chat_id=chat_id,
                    parse_mode=parse_mode,
                )
                return {
                    "kind": "photo_file",
                    "message_id": message.get("message_id"),
                    "note": video_error,
                }
            except TelegramError as exc:
                log.warning("sendPhoto для админа не сработал: %s", exc)

        raise TelegramError("не удалось отправить медиа в личку админа")

    def publish_channel_post(
        self,
        caption: str,
        photo_url: str,
        video_url: str = "",
    ) -> Dict[str, Any]:
        """Публикует кадр; при проблемах с форматом использует видео или текст."""
        photo_error = ""
        try:
            message = self._send_photo_url(photo_url, caption)
            return {"kind": "photo", "message_id": message.get("message_id")}
        except TelegramError as exc:
            photo_error = str(exc)
            log.warning("sendPhoto по URL не сработал: %s", photo_error)

        try:
            message = self._send_photo_upload(photo_url, caption)
            return {"kind": "photo_upload", "message_id": message.get("message_id")}
        except Exception as exc:
            log.warning("Загрузка обложки не удалась: %s", self._redact(str(exc)))

        if video_url:
            try:
                message = self._send_video_url(video_url, caption)
                return {
                    "kind": "video",
                    "message_id": message.get("message_id"),
                    "note": photo_error,
                }
            except TelegramError as exc:
                log.warning("sendVideo не сработал: %s", exc)

        message = self.send_message(self.channel_id, caption)
        return {
            "kind": "message",
            "message_id": message.get("message_id"),
            "note": photo_error,
        }

    # ------------------------------------------------------------------
    # Long polling
    # ------------------------------------------------------------------
    def get_updates(
        self,
        offset: Optional[int] = None,
        *,
        timeout: int = 25,
    ) -> list[Dict[str, Any]]:
        payload: Dict[str, Any] = {
            "timeout": timeout,
            "allowed_updates": '["message"]',
        }
        if offset is not None:
            payload["offset"] = offset
        result = self.api_call("getUpdates", payload, timeout=timeout + 15)
        return list(result or [])
