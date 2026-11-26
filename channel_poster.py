"""Генерация вечерних постов и публикация в @yoursanctuary_ru.

Медиа берутся только из публичного каталога сайта (обычный HTTP GET).
Никаких ключей Timeweb S3 и никаких обращений к боевому репозиторию.
"""
from __future__ import annotations

import hashlib
import html
import logging
import random
import re
import threading
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional

import requests

from ai_client import DeepSeekClient, DeepSeekError
from config import env, env_bool
from content_pipeline import ContentPipeline, MARKETING_ANGLES
from db import GrowthDB
from dribbble_scout import DribbbleScout
from media_generator import GeneratedMedia, MediaGenerator
from telegram_client import TelegramAPI, TelegramError

log = logging.getLogger(__name__)

HOMEPAGE_URL = "https://yoursanctuary.ru"
CATALOG_URL = "https://yoursanctuary.ru/videos.json"
SITE_LINK = "https://yoursanctuary.ru"
MAX_CAPTION = 1024

POST_SYSTEM_PROMPT = (
    "Ты — редактор тихого пространства Yoursanctuary. Пишешь короткие вечерние "
    "заметки на живом, грамотном русском языке. Эстетика Quiet Space: тишина, "
    "перегруз, бессонница, остановка мыслей, бережность к себе. "
    "Твоя задача — 3–5 коротких строк без заголовка, каждая строка с новой "
    "строки, не собирай всё в один абзац. Начни с наблюдения или "
    "мягкого вопроса, а не с рекламного обращения. В конце отдельной строкой "
    "поставь ссылку https://yoursanctuary.ru. "
    "Запрещено: восклицательные знаки, эмодзи, хэштеги, слова «уникальный», "
    "«идеальный», «не упустите», призывы подписаться или перейти, обещания "
    "вылечить, медицинские диагнозы, токсичная мотивация, канцелярит. "
    "Не описывай кадр буквально. Не объясняй, что это пост для соцсети. "
    "Верни только готовый текст, без кавычек и пояснений."
)

THEMES = [
    "тишина после перегруза",
    "когда мысли не останавливаются",
    "бессонница и попытка не бороться",
    "усталость от телефона и ленты",
    "остановка среди дня, в котором слишком много шума",
    "мягкое завершение вечера",
]

LOCAL_POSTS = [
    (
        "Есть вечера, когда хочется не решать, а просто перестать держать спину ровно.\n"
        "Мысли всё ещё идут, но им уже не обязательно нас догонять.\n"
        "Оставьте свет потеплее, звук потише и три минуты ни для чего."
    ),
    (
        "Если сегодня вы устали раньше, чем закончился день, это не слабость.\n"
        "Это сигнал, что внутри слишком долго было шумно.\n"
        "Иногда самый полезный шаг — не новый рывок, а короткая остановка."
    ),
    (
        "Бессонница редко приходит одна: вместе с ней приходят разговоры, которые мы не закончили днём.\n"
        "Не нужно останавливать их силой. Попробуйте дать им место — на бумаге, в темноте, в тишине.\n"
        "Три минуты без экрана иногда честнее, чем час попыток уснуть."
    ),
    (
        "Сегодня можно не быть продуктивным.\n"
        "Мир не рассыплется, если вы на минуту выключите уведомления и просто посмотрите в окно.\n"
        "Тишина — это не пустота. Это место, где снова становится слышно себя."
    ),
    (
        "Мысли не обязаны складываться в план до полуночи.\n"
        "Иногда их достаточно признать: «я устал», «мне тревожно», «я хочу покоя».\n"
        "С этого начинается не решение, а разрешение себе выдохнуть."
    ),
    (
        "Телефон умеет забирать вечер по кусочкам: ещё одно видео, ещё одна новость, ещё пять минут.\n"
        "Попробуйте оставить его в другой комнате — не навсегда, только на три минуты.\n"
        "То, что останется, будет вашим."
    ),
    (
        "Вечер не требует отчёта за день.\n"
        "Всё, что не сделано, может подождать до утра. Всё, что тревожит, не станет меньше от того, что вы прокручиваете это снова и снова.\n"
        "Сделайте один тихий вдох. Потом ещё один."
    ),
    (
        "Есть тишина, которая не пугает.\n"
        "В ней слышно дождь за стеклом, собственное дыхание и то, о чём мы давно не спрашивали себя.\n"
        "Если сегодня было слишком громко, можно закончить день здесь."
    ),
]

FALLBACK_MEDIA = [
    {
        "id": "shadow_01_vecteezy-50527364",
        "poster": "https://s3.twcstorage.ru/digital-sanctuary/posters/shadow_01_vecteezy-50527364.webp",
        "video": "https://s3.twcstorage.ru/digital-sanctuary/720/shadow_01_vecteezy-50527364.mp4",
        "stage": "shadow",
        "title": "Тень 01",
        "caption": "Ты держал контроль",
        "is_finale": False,
    },
    {
        "id": "shadow_03_vecteezy-21570169",
        "poster": "https://s3.twcstorage.ru/digital-sanctuary/posters/shadow_03_vecteezy-21570169.webp",
        "video": "https://s3.twcstorage.ru/digital-sanctuary/720/shadow_03_vecteezy-21570169.mp4",
        "stage": "shadow",
        "title": "Тень 02",
        "caption": "Шум внутри громче",
        "is_finale": False,
    },
    {
        "id": "shadow_04_g9re0sruya",
        "poster": "https://s3.twcstorage.ru/digital-sanctuary/posters/shadow_04_g9re0sruya.webp",
        "video": "https://s3.twcstorage.ru/digital-sanctuary/720/shadow_04_g9re0sruya.mp4",
        "stage": "shadow",
        "title": "Тень 03",
        "caption": "Сними чужую маску",
        "is_finale": False,
    },
    {
        "id": "shadow_05_zqeb9bkb8p",
        "poster": "https://s3.twcstorage.ru/digital-sanctuary/posters/shadow_05_zqeb9bkb8p.webp",
        "video": "https://s3.twcstorage.ru/digital-sanctuary/720/shadow_05_zqeb9bkb8p.mp4",
        "stage": "shadow",
        "title": "Тень 04",
        "caption": "Усталость без оправданий",
        "is_finale": False,
    },
    {
        "id": "shadow_06_coverr-blue-subway-5836",
        "poster": "https://s3.twcstorage.ru/digital-sanctuary/posters/shadow_06_coverr-blue-subway-5836.webp",
        "video": "https://s3.twcstorage.ru/digital-sanctuary/720/shadow_06_coverr-blue-subway-5836.mp4",
        "stage": "shadow",
        "title": "Тень 05",
        "caption": "Не будь сильным",
        "is_finale": False,
    },
    {
        "id": "shadow_07_vecteezy-48120369",
        "poster": "https://s3.twcstorage.ru/digital-sanctuary/posters/shadow_07_vecteezy-48120369.webp",
        "video": "https://s3.twcstorage.ru/digital-sanctuary/720/shadow_07_vecteezy-48120369.mp4",
        "stage": "shadow",
        "title": "Тень 06",
        "caption": "Тяжесть дня",
        "is_finale": False,
    },
]


class CatalogError(RuntimeError):
    pass


class NoUnusedMedia(CatalogError):
    pass


@dataclass(frozen=True)
class MediaItem:
    id: str
    poster_url: str
    video_url: str
    stage: str
    title: str
    caption: str
    is_finale: bool

    @property
    def public_page(self) -> str:
        return SITE_LINK


def _clean_url(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    return value.strip()


def _is_atmospheric(url: str) -> bool:
    if not url.startswith("https://"):
        return False
    if "/posters/" not in url:
        return False
    return bool(re.search(r"\.(?:webp|jpe?g|png)(?:\?|$)", url, re.IGNORECASE))


def _media_from_json(raw: Dict[str, Any]) -> Optional[MediaItem]:
    poster = _clean_url(raw.get("urlPoster") or raw.get("poster") or raw.get("poster_url"))
    if not _is_atmospheric(poster):
        return None
    media_id = str(
        raw.get("id")
        or raw.get("fileHash")
        or hashlib.sha1(poster.encode("utf-8")).hexdigest()[:12]
    )
    return MediaItem(
        id=media_id,
        poster_url=poster,
        video_url=_clean_url(raw.get("url720") or raw.get("url") or raw.get("video")),
        stage=str(raw.get("stage") or "atmosphere"),
        title=str(raw.get("title_ru") or raw.get("title") or "Yoursanctuary"),
        caption=str(raw.get("caption_ru") or raw.get("caption") or ""),
        is_finale=bool(raw.get("is_finale")),
    )


class MediaCatalog:
    """Публичный каталог обложек с мягким кэшем и офлайн-запасом."""

    def __init__(self, session: Optional[requests.Session] = None):
        self.session = session or requests.Session()
        self.session.headers.update(
            {
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/131.0 Safari/537.36 YoursanctuaryGrowth/1.0"
                ),
                "Accept": "text/html,application/json;q=0.9,*/*;q=0.8",
                "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.7",
            }
        )
        self.items: List[MediaItem] = []
        self.loaded = False
        self.used_fallback = False
        self.warning = ""

    def _get(self, url: str, *, timeout: int = 25) -> requests.Response:
        response = self.session.get(url, timeout=(10, timeout))
        response.raise_for_status()
        return response

    def _load_from_site(self) -> List[MediaItem]:
        # 1. Обычный публичный GET главной страницы: фиксируем, что каталог жив.
        try:
            home = self._get(HOMEPAGE_URL, timeout=20)
            if "yoursanctuary" not in home.text.lower():
                log.warning("Главная страница ответила, но не похожа на Yoursanctuary")
        except requests.RequestException as exc:
            log.warning("Не удалось открыть главную страницу: %s", exc)

        # 2. Публичный JSON каталога, который использует сам сайт.
        response = self._get(CATALOG_URL, timeout=35)
        try:
            data = response.json()
        except ValueError as exc:
            raise CatalogError(f"каталог вернул не-JSON: {exc}") from None
        if not isinstance(data, list):
            raise CatalogError("неожиданный формат каталога")

        result: List[MediaItem] = []
        seen: set[str] = set()
        for raw in data:
            if not isinstance(raw, dict):
                continue
            item = _media_from_json(raw)
            if item and item.poster_url not in seen:
                result.append(item)
                seen.add(item.poster_url)
        if not result:
            raise CatalogError("в каталоге не нашлось ни одной атмосферной обложки")
        return result

    def load(self, *, force: bool = False) -> List[MediaItem]:
        if self.loaded and not force:
            return self.items
        self.warning = ""
        try:
            self.items = self._load_from_site()
            self.used_fallback = False
            log.info("Каталог загружен: %s обложек", len(self.items))
        except Exception as exc:
            self.warning = f"Не удалось загрузить каталог ({exc}); использую офлайн-запас."
            log.warning(self.warning)
            self.items = [
                item
                for raw in FALLBACK_MEDIA
                if (item := _media_from_json(raw)) is not None
            ]
            self.used_fallback = True
        finally:
            self.loaded = True
        return self.items

    def choose_unused(
        self,
        used_urls: Iterable[str],
        *,
        exclude: Optional[Iterable[str]] = None,
    ) -> MediaItem:
        used = set(used_urls)
        blocked = set(exclude or ())
        items = [
            item
            for item in self.load()
            if item.poster_url not in used and item.poster_url not in blocked
        ]
        if not items:
            raise NoUnusedMedia(
                "Свободных обложек не осталось. Бот не будет повторять уже использованные кадры."
            )
        calm = [item for item in items if not item.is_finale]
        pool = calm or items
        # SystemRandom не зависит от глобального seed и даёт разное настроение.
        return random.SystemRandom().choice(pool)


def _strip_emojis(text: str) -> str:
    pattern = re.compile(
        "["
        "\U0001F1E0-\U0001F1FF"
        "\U0001F300-\U0001F5FF"
        "\U0001F600-\U0001F64F"
        "\U0001F680-\U0001F6FF"
        "\U0001F700-\U0001F77F"
        "\U0001F780-\U0001F7FF"
        "\U0001F800-\U0001F8FF"
        "\U0001F900-\U0001F9FF"
        "\U0001FA00-\U0001FAFF"
        "\u2600-\u27BF"
        "\uFE0F"
        "\u200D"
        "]",
        flags=re.UNICODE,
    )
    return pattern.sub("", text)


def sanitize_post(text: str, *, fallback: str = "") -> str:
    """Приводит ответ модели к 3–5 строкам и одному аккуратному URL."""
    raw = (text or "").strip().replace("\r\n", "\n").replace("\r", "\n")
    tick = chr(96)
    raw = re.sub(r"^" + re.escape(tick * 3) + r"(?:text|markdown)?\s*", "", raw, flags=re.I)
    raw = re.sub(re.escape(tick * 3) + r"\s*$", "", raw)
    raw = raw.replace("**", "").replace("__", "")
    raw = re.sub(r"(?im)^\s*(?:вот|готовый)\s+(?:текст|пост)[^:\n]*:\s*$", "", raw)
    raw = _strip_emojis(raw)
    raw = raw.replace("!", ".").replace("！", ".")
    raw = raw.replace(SITE_LINK + "/", SITE_LINK)
    raw = raw.replace(SITE_LINK, "\n" + SITE_LINK + "\n")
    raw = re.sub(r"#[\wА-Яа-яЁё-]+", "", raw)
    raw = re.sub(r"[ \t]+", " ", raw)
    raw = re.sub(r"\n{3,}", "\n\n", raw).strip()

    lines: List[str] = []
    for line in raw.split("\n"):
        clean = line.strip().strip('"').strip("«»").strip()
        if not clean:
            continue
        if SITE_LINK in clean:
            continue
        clean = re.sub(r"^[-–—•*]\s*", "", clean)
        if clean:
            lines.append(clean)

    # Модель иногда пишет один абзац из нескольких предложений. Разбиваем
    # его на короткие строки, сохраняя 3–5 строк в сумме с ссылкой.
    if len(lines) < 3:
        joined = " ".join(lines).strip()
        sentences = [
            item.strip()
            for item in re.split(r"(?<=[.!?…])\s+", joined)
            if item.strip()
        ]
        if len(sentences) >= 2:
            lines = sentences
    if len(lines) < 2:
        return fallback
    lines = lines[:4]
    body = "\n".join(lines)
    if len(body) > 850:
        body = body[:850].rsplit(" ", 1)[0].rstrip(" ,.;:") + "…"
    return f"{body}\n{SITE_LINK}"


class ChannelPoster:
    def __init__(
        self,
        db: GrowthDB,
        *,
        telegram: Optional[TelegramAPI] = None,
        deepseek: Optional[DeepSeekClient] = None,
        catalog: Optional[MediaCatalog] = None,
        scout: Optional[DribbbleScout] = None,
        media_generator: Optional[MediaGenerator] = None,
        content_pipeline: Optional[ContentPipeline] = None,
        dry_run: bool = False,
    ):
        self.db = db
        self.telegram = telegram
        self.deepseek = deepseek or DeepSeekClient()
        self.catalog = catalog or MediaCatalog()
        self.scout = scout
        self.media_generator = media_generator
        self.content_pipeline = content_pipeline or ContentPipeline(self.deepseek)
        self.last_ai_error = ""
        self.dry_run = dry_run
        self.allow_fallback = env_bool("ALLOW_LOCAL_FALLBACK", True)
        self._lock = threading.Lock()
        self._local_counter = 0

    def _theme(self, slot: Optional[str], index: int = 0) -> str:
        slot_time = slot.rsplit(" ", 1)[-1] if slot else ""
        if slot_time.startswith("23:"):
            return "бессонница и остановка мыслей"
        if slot_time.startswith("21:"):
            return "тишина после перегруза"
        return THEMES[index % len(THEMES)]

    def _local_post(self, theme: str) -> str:
        # Небольшой сдвиг по теме, чтобы два превью подряд не были однообразными.
        offset = sum(ord(ch) for ch in theme) % len(LOCAL_POSTS)
        index = (self._local_counter + offset) % len(LOCAL_POSTS)
        self._local_counter += 1
        return sanitize_post(LOCAL_POSTS[index], fallback=LOCAL_POSTS[index] + "\n" + SITE_LINK)

    def _deepseek_post(self, media: MediaItem, theme: str) -> str:
        user_prompt = (
            f"Тема вечера: {theme}.\n"
            f"Настроение кадра: {media.caption or 'тихая атмосфера'}. "
            "Не называй кадр и не упоминай его название.\n"
            "Напиши один вечерний пост для канала тихого пространства Yoursanctuary. "
            "3–5 строк, каждая с новой строки, без заголовка, без рекламных призывов. "
            "Последняя строка — только https://yoursanctuary.ru. "
            "Верни только текст поста."
        )
        raw = self.deepseek.chat(
            POST_SYSTEM_PROMPT,
            user_prompt,
            temperature=0.95,
            max_tokens=500,
        )
        cleaned = sanitize_post(raw)
        if not cleaned:
            log.warning("Ответ DeepSeek не удалось привести к формату поста")
            return ""
        return cleaned

    def generate_text(self, media: MediaItem, theme: str) -> Dict[str, str]:
        source = "local"
        text = ""
        if self.deepseek.available:
            try:
                text = self._deepseek_post(media, theme)
                source = "deepseek"
            except DeepSeekError as exc:
                log.error("DeepSeek не смог написать пост: %s", exc)
                if not self.allow_fallback:
                    raise
        if not text:
            if not self.allow_fallback and not self.dry_run:
                raise RuntimeError(
                    "DeepSeek недоступен, а локальный запасной режим отключён "
                    "(ALLOW_LOCAL_FALLBACK=false)."
                )
            text = self._local_post(theme)
            source = "local"
        return {"text": text, "source": source}

    def _generated_item(self, reference: Dict[str, Any], generated: GeneratedMedia) -> MediaItem:
        title = str(reference.get("title") or reference.get("id") or "Dark Luxury")
        return MediaItem(
            id=f"dribbble-{reference.get('id')}",
            poster_url=str(reference.get("url") or ""),
            video_url="",
            stage=f"dark_luxury_{generated.kind}",
            title=f"Dark Luxury · {title[:70]}",
            caption=str(reference.get("recipe") or title),
            is_finale=False,
        )

    def _next_angle(self) -> Dict[str, Any]:
        index = self.db.next_marketing_angle(len(MARKETING_ANGLES))
        return MARKETING_ANGLES[index]

    def preview_generated(
        self,
        slot: Optional[str] = None,
        kind: Optional[str] = None,
        composition: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Поиск референса, генерация и двуязычный текст без публикации."""
        if not self.scout or not self.media_generator:
            raise RuntimeError("Dribbble-пайплайн не настроен")
        reference = self.scout.find_reference()
        kind = "photo"
        theme = self._theme(slot)
        angle = self._next_angle()
        screen = {
            "state": "feed",
            "description": (
                "A real live Zero Reels frame from the Yoursanctuary feed, after "
                "several upward swipes and a native touch hold, with the app's own "
                "aura and a short whisper. No external art or overlays."
            ),
        }
        bilingual = self.content_pipeline.generate(
            reference,
            None,
            theme,
            screen=screen,
            angle=angle,
        )
        generated = self.media_generator.generate(
            reference,
            kind,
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
        admin_image = generated.admin_image_path or generated.image_path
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
        if not self.scout or not self.media_generator:
            raise RuntimeError("Dribbble-пайплайн не настроен")
        reference = self.scout.find_reference()
        kind = "photo"
        theme = self._theme(slot)
        angle = self._next_angle()
        screen = {
            "state": "feed",
            "description": (
                "A real live Zero Reels frame from the Yoursanctuary feed, after "
                "several upward swipes and a native touch hold, with the app's own "
                "aura and a short whisper. No external art or overlays."
            ),
        }
        bilingual = self.content_pipeline.generate(
            reference,
            None,
            theme,
            screen=screen,
            angle=angle,
        )
        self.last_ai_error = getattr(self.content_pipeline, "last_error", "")
        generated = self.media_generator.generate(
            reference,
            kind,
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
            video_path=generated.video_path,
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
            "Dribbble-пост #%s опубликован: ref=%s kind=%s provider=%s delivery=%s reddit=%s",
            post_id,
            reference["id"],
            generated.kind,
            generated.provider,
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
            "reddit": reddit_result,
        }

    def admin_test(
        self,
        kind: Optional[str] = None,
        composition: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Generate one new static frame and send it only to the admin DM."""
        if not self.telegram:
            raise RuntimeError("Telegram не настроен")
        result = self.preview_generated(
            kind="photo" if not kind else kind,
            composition=composition,
        )
        generated = result["generation"]
        caption = result["bilingual"].ru_text
        if len(caption) <= 1024:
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
        engine = str(getattr(generated, "engine", "") or "pollinations")
        try:
            self.telegram.send_message(
                self.telegram.admin_chat_id,
                f"Движок: {engine.upper()}",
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

    def preview_posts(self, count: int = 2) -> List[Dict[str, Any]]:
        previews: List[Dict[str, Any]] = []
        exclude: set[str] = set()
        for index in range(count):
            media = self.catalog.choose_unused(set(), exclude=exclude)
            exclude.add(media.poster_url)
            theme = self._theme(None, index)
            generated = self.generate_text(media, theme)
            previews.append(
                {
                    "media": media,
                    "theme": theme,
                    "text": generated["text"],
                    "source": generated["source"],
                }
            )
        return previews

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
            if self.scout and self.media_generator:
                return self._publish_generated(
                    slot,
                    deliver_reddit_kit=deliver_reddit_kit,
                )
            used = self.db.used_media_urls()
            media = self.catalog.choose_unused(used)
            theme = self._theme(slot)
            generated = self.generate_text(media, theme)
            caption = generated["text"]
            result = self.telegram.publish_channel_post(
                caption=caption,
                photo_url=media.poster_url,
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
            log.info(
                "Пост #%s опубликован (%s, медиа %s, текст: %s)",
                post_id,
                result.get("kind"),
                media.id,
                generated["source"],
            )
            return {
                "post_id": post_id,
                "media": media,
                "theme": theme,
                "text": caption,
                "source": generated["source"],
                "delivery": result,
            }


def format_preview_post(index: int, preview: Dict[str, Any]) -> str:
    media: MediaItem = preview["media"]
    source_label = "DeepSeek" if preview["source"] == "deepseek" else "локальный редактор (резерв)"
    return (
        f"\n{'=' * 68}\n"
        f"ПОСТ {index} ДЛЯ @yoursanctuary_ru\n"
        f"{'=' * 68}\n"
        f"Кадр: {media.title} · {media.stage} · {media.id}\n"
        f"Тема: {preview['theme']}\n"
        f"Текст написан: {source_label}\n"
        f"Медиа: {media.poster_url}\n"
        f"{'-' * 68}\n"
        f"{preview['text']}\n"
    )
