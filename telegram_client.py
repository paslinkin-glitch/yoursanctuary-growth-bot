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

    def __init__(self, message, *, code="telegram_error", http_status=None, api_code=None, network_type=None):
        super().__init__(message)
        self.diagnostic = {"code": code, "http_status": http_status, "api_code": api_code, "network_type": network_type}


def delivery_diagnostic(exc, stage):
    """Only controlled labels and numeric codes; never exception text, URLs or payloads."""
    result = {"stage": stage, "error_type": type(exc).__name__}
    if isinstance(exc, TelegramError):
        result.update({k: v for k, v in exc.diagnostic.items() if v is not None})
        if getattr(exc, "delivery_stage", None):
            result["stage"] = exc.delivery_stage
    return result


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
        # Retry document uploads only on safe connect timeouts or explicit rate limits.
        # Never retry ambiguous writes: Telegram has no send idempotency key.
        write = method in {"sendPhoto", "sendMessage", "copyMessage", "sendVideo", "sendMediaGroup", "sendDocument", "createChatInviteLink"}
        attempts = 4 if method == "sendDocument" else (1 if write else 3)
        for attempt in range(attempts):
            try:
                response = self.session.post(
                    url,
                    data=payload or {},
                    files=files,
                    timeout=(10, timeout),
                )
            except requests.RequestException as exc:
                last_error = self._redact(str(exc))
                if attempt + 1 < attempts and (not write or isinstance(exc, requests.ConnectTimeout)):
                    time.sleep((5, 15, 30)[attempt] if write else 2 + attempt * 2)
                    continue
                raise TelegramError(f"Сеть Telegram недоступна: {last_error}", code="network_error", network_type=type(exc).__name__) from None

            try:
                data = response.json()
            except ValueError:
                snippet = response.text[:200].replace("\n", " ")
                raise TelegramError(
                    f"Telegram вернул не-JSON (HTTP {response.status_code}): {snippet}", code="non_json_response", http_status=response.status_code
                ) from None

            if data.get("ok"):
                return data.get("result")

            description = str(data.get("description") or "неизвестная ошибка")
            description = self._redact(description)
            retry_after = data.get("parameters", {}).get("retry_after")
            if retry_after and attempt + 1 < attempts:
                time.sleep(min(int(retry_after) + 1, 30))
                continue
            if not write and response.status_code >= 500 and attempt + 1 < attempts:
                time.sleep(3 + attempt * 2)
                continue
            raise TelegramError(f"{method}: {description}", code="api_rejected", http_status=response.status_code, api_code=data.get("error_code") if type(data.get("error_code")) is int else None)

        raise TelegramError(f"{method}: {last_error or 'не удалось выполнить запрос'}")

    # ------------------------------------------------------------------
    # Основные операции
    # ------------------------------------------------------------------
    def get_me(self) -> Dict[str, Any]:
        return self.api_call("getMe", timeout=20)

    def get_chat(self, chat_id: str) -> Dict[str, Any]:
        return self.api_call("getChat", {"chat_id": chat_id}, timeout=20)

    def get_webhook_info(self) -> Dict[str, Any]:
        return self.api_call("getWebhookInfo", timeout=20)

    def send_message(
        self,
        chat_id: str,
        text: str,
        *,
        parse_mode: Optional[str] = None,
        disable_web_page_preview: bool = True,
        reply_markup: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        import json

        payload: Dict[str, Any] = {
            "chat_id": chat_id,
            "text": text[:4096],
            "disable_web_page_preview": "true" if disable_web_page_preview else "false",
        }
        if parse_mode:
            payload["parse_mode"] = parse_mode
        if reply_markup is not None:
            payload["reply_markup"] = json.dumps(reply_markup, ensure_ascii=False)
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

    def _send_photo_file(
        self,
        image_path: str,
        caption: str,
        *,
        chat_id: Optional[str] = None,
        parse_mode: Optional[str] = None,
        reply_markup: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        import json

        path = Path(image_path)
        if not path.exists() or path.stat().st_size < 1:
            raise TelegramError("файл изображения не найден")
        ext = path.suffix.lower()
        mime = "image/png" if ext == ".png" else ("image/webp" if ext == ".webp" else "image/jpeg")
        files = {"photo": (path.name, path.read_bytes(), mime)}
        payload: Dict[str, Any] = {"chat_id": chat_id or self.channel_id}
        if caption:
            payload["caption"] = caption[:1024]
            if parse_mode:
                payload["parse_mode"] = parse_mode
        if reply_markup is not None:
            payload["reply_markup"] = json.dumps(reply_markup, ensure_ascii=False)
        return self.api_call(
            "sendPhoto",
            payload,
            files=files,
            timeout=90,
        )

    def publish_generated_post(
        self,
        caption: str,
        image_path: str,
        *,
        parse_mode: Optional[str] = "HTML",
    ) -> Dict[str, Any]:
        """Публикует только статичный локально сгенерированный кадр."""
        if len(caption) > 1024:
            raise TelegramError("Подпись превышает лимит Telegram")
        message = self._send_photo_file(image_path, caption, parse_mode=parse_mode)
        return {"kind": "photo_file", "message_id": message.get("message_id")}

    def send_media_to(
        self,
        chat_id: str,
        image_path: str,
        caption: str = "",
        *,
        parse_mode: Optional[str] = None,
        reply_markup: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Отправляет только статичный кадр в личку."""
        message = self._send_photo_file(
            image_path,
            caption,
            chat_id=chat_id,
            parse_mode=parse_mode,
            reply_markup=reply_markup,
        )
        photos = message.get("photo") or []
        file_id = photos[-1].get("file_id") if isinstance(photos, list) and photos else None
        return {"kind": "photo_file", "message_id": message.get("message_id"), "file_id": file_id}

    def send_video_file(
        self,
        chat_id: str,
        video_path: str,
        caption: str = "",
        *,
        width: Optional[int] = None,
        height: Optional[int] = None,
        duration: Optional[int] = None,
        parse_mode: Optional[str] = None,
        reply_markup: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Отправляет готовый MP4-файл напрямую в Telegram."""
        import json

        path = Path(video_path)
        if not path.is_file() or path.stat().st_size < 1:
            raise TelegramError("файл видео не найден")
        if path.stat().st_size > 50_000_000:
            raise TelegramError("видео превышает лимит 50 МБ для Bot API")
        payload: Dict[str, Any] = {
            "chat_id": chat_id,
            "supports_streaming": "true",
        }
        if caption:
            payload["caption"] = caption[:1024]
            if parse_mode:
                payload["parse_mode"] = parse_mode
        if width:
            payload["width"] = str(int(width))
        if height:
            payload["height"] = str(int(height))
        if duration:
            payload["duration"] = str(int(round(duration)))
        if reply_markup is not None:
            payload["reply_markup"] = json.dumps(reply_markup, ensure_ascii=False)
        with path.open("rb") as video_fh:
            message = self.api_call(
                "sendVideo",
                payload,
                files={"video": (path.name, video_fh, "video/mp4")},
                timeout=180,
            )
        video_obj = message.get("video") or message.get("animation") or {}
        return {
            "kind": "video_file",
            "message_id": message.get("message_id"),
            "file_id": video_obj.get("file_id") if isinstance(video_obj, dict) else None,
        }

    def send_exact_private_document(self, path, expected_sha256, caption="", reply_markup=None):
        """Single private upload, re-download exact bytes via Bot API. Never retry equivocal sends."""
        import hashlib
        import json
        from urllib.parse import quote
        p=Path(path)
        if self.api_base != "https://api.telegram.org" or not self.admin_chat_id or not self.admin_chat_id.lstrip("-").isdigit():
            raise TelegramError("Оригинал разрешено отправлять только в известный личный Telegram", code="invalid_private_destination")
        try:
            chat=self.get_chat(self.admin_chat_id)
        except Exception as exc:
            if isinstance(exc, TelegramError): exc.delivery_stage = "verify_private_chat"
            log.error("TELEGRAM_DELIVERY_FAILURE %s", delivery_diagnostic(exc, "verify_private_chat"))
            raise
        if chat.get("type") != "private" or str(chat.get("id")) != self.admin_chat_id:
            raise TelegramError("Получатель не является личным чатом владельца", code="private_chat_mismatch")
        data=p.read_bytes()
        if not data or len(data)>19_000_000 or hashlib.sha256(data).hexdigest()!=expected_sha256:
            raise TelegramError("Файл изменился или превышает проверяемый лимит", code="local_hash_or_size_mismatch")
        if len(caption.encode("utf-16-le"))//2 > 600:
            raise TelegramError("Подпись не соответствует манифесту", code="caption_size_limit")
        payload={"chat_id":self.admin_chat_id,"caption":caption,"disable_content_type_detection":"true"}
        if reply_markup is not None:
            payload["reply_markup"]=json.dumps(reply_markup,ensure_ascii=False)
        # Must be invoked only after the full gate; sendDocument preserves the original.
        try:
            res=self.api_call("sendDocument",payload,files={"document":(p.name,data,"application/octet-stream")},timeout=120)
        except Exception as exc:
            if isinstance(exc, TelegramError): exc.delivery_stage = "send_document"
            log.error("TELEGRAM_DELIVERY_FAILURE %s", delivery_diagnostic(exc, "send_document"))
            raise
        obj=res.get("document") or {}
        mid=res.get("message_id")
        if not isinstance(mid,int) or not obj.get("file_id"):
            exc = TelegramError("Отправка не подтверждена; не повторять", code="missing_message_or_file_id")
            exc.delivery_stage = "upload_receipt"
            raise exc
        stage = "get_file_metadata"
        try:
            meta=self.api_call("getFile",{"file_id":obj["file_id"]},timeout=30)
            fp=meta.get("file_path") or ""
            if not fp or fp.startswith("/") or ".." in fp.split("/") or any(c in fp for c in "\\?#"):
                raise TelegramError("Не удалось подтвердить оригинал", code="invalid_file_path")
            url="https://api.telegram.org/file/bot"+self.token+"/"+quote(fp,safe="/")
            stage = "download_original"
            downloaded=self.session.get(url,timeout=(10,60),allow_redirects=False,stream=True)
            with downloaded:
                if downloaded.status_code!=200:raise TelegramError("Не удалось прочитать оригинал", code="download_http_error", http_status=downloaded.status_code)
                digest=hashlib.sha256(); count=0
                for chunk in downloaded.iter_content(chunk_size=131072):
                    count+=len(chunk)
                    if count>19_000_000:raise TelegramError("Проверяемый файл слишком большой", code="download_size_limit")
                    digest.update(chunk)
            stage = "verify_original_hash"
            if count!=len(data) or digest.hexdigest()!=expected_sha256:
                raise TelegramError("Контрольная сумма не совпала", code="hash_or_size_mismatch")
        except Exception as exc:
            diagnostic = delivery_diagnostic(exc, stage)
            log.error("TELEGRAM_DELIVERY_FAILURE %s", diagnostic)
            wrapped = TelegramError(f"Сообщение №{mid} принято Telegram, оригинал не подтверждён; не повторять")
            wrapped.diagnostic = {k: v for k, v in diagnostic.items() if k != "stage"}
            wrapped.delivery_stage = stage
            raise wrapped from None
        return {"message_id":mid,"file_id":obj["file_id"],"file_unique_id":obj.get("file_unique_id"),
                "sha256":expected_sha256,"verified_bytes":count,"private_chat_verified":True}

    def send_media_by_file_id(
        self,
        chat_id: str,
        kind: str,
        file_id: str,
        caption: str = "",
        *,
        parse_mode: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Публикует уже загруженное фото или видео по сохранённому Telegram file_id."""
        if kind == "photo":
            payload: Dict[str, Any] = {"chat_id": chat_id, "photo": file_id}
            method = "sendPhoto"
        elif kind == "video":
            payload = {"chat_id": chat_id, "video": file_id, "supports_streaming": "true"}
            method = "sendVideo"
        else:
            raise TelegramError(f"Неподдерживаемый тип медиа для file_id: {kind}")
        if caption:
            payload["caption"] = caption[:1024]
            if parse_mode:
                payload["parse_mode"] = parse_mode
        message = self.api_call(method, payload, timeout=60)
        return {"kind": kind, "message_id": message.get("message_id")}

    def publish_channel_post(
        self,
        caption: str,
        photo_url: str,
    ) -> Dict[str, Any]:
        """Публикует только статичный кадр; при проблемах — текст."""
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
        message = self.send_message(self.channel_id, caption, parse_mode="HTML")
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
        if self.get_webhook_info().get("url"):
            raise TelegramError("getUpdates недоступен: у бота уже активен webhook")
        payload: Dict[str, Any] = {
            "timeout": timeout,
            "allowed_updates": '["message","callback_query"]',
        }
        if offset is not None:
            payload["offset"] = offset
        result = self.api_call("getUpdates", payload, timeout=timeout + 15)
        return list(result or [])
