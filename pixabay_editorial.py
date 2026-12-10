"""Conceptual Pixabay editorial posts for YOURSANCTUARY (v168).

The visual language is quiet luxury, not nature: minimalist architecture,
dark tunnels, abstract shadows, surrealism, monochrome portraits, dark
sculpture, empty interiors and cinematic noir. Every post picks exactly one
keyword at random, searches the Pixabay image API, downloads the
``largeImageURL`` and pairs it with a 3-4 paragraph text written from the
PR-director prompt.

No landscapes, no forests, no sea, no app screenshots. When Pixabay or the
language model is unavailable the writer falls back to a curated four
paragraph text so the channel never publishes an empty or generic post.
"""
from __future__ import annotations

import io
import json
import logging
import random
import re
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests
from PIL import Image, ImageOps

from config import BASE_DIR, env
from content_pipeline import BilingualPost
from db import GrowthDB

log = logging.getLogger(__name__)

EDITORIAL_VERSION = "168"
PIXABAY_API = "https://pixabay.com/api/"
PIXABAY_PAGE = "https://pixabay.com/photos/"
EDITORIAL_URL = "https://yoursanctuary.ru"
MAX_CAPTION = 1024
MAX_POST_CHARS = 1000
MAX_DOWNLOAD_BYTES = 20_000_000
MIN_IMAGE_SIDE = 800
MAX_IMAGE_SIDE = 2048

# The only queries the editorial bot is allowed to use. One random keyword per
# post; no free-form search and no landscape/nature vocabulary.
CONCEPT_KEYWORDS: Tuple[str, ...] = (
    "minimalist architecture",
    "dark tunnel",
    "abstract shadow",
    "surrealism art",
    "monochrome portrait",
    "sculpture dark",
    "minimalist interior",
    "cinematic noir",
)

KEYWORD_MOTIFS: Dict[str, str] = {
    "minimalist architecture": "стены, в которых нет ничего лишнего",
    "dark tunnel": "коридор, который не обещает выхода",
    "abstract shadow": "тень, которая не просит объяснений",
    "surrealism art": "сон, который помнит больше, чем день",
    "monochrome portrait": "лицо без грима",
    "sculpture dark": "камень, уставший быть статуей",
    "minimalist interior": "пустая комната, в которой слышно себя",
    "cinematic noir": "кадр, в котором свет виноват",
}

# Tags that keep a hit inside the conceptual language.
CONCEPT_TAGS = {
    "abstract", "architecture", "architectural", "art", "building", "cinema",
    "cinematic", "concept", "conceptual", "corridor", "dark", "door", "facade",
    "figure", "film", "hall", "interior", "light", "man", "minimal",
    "minimalist", "monochrome", "noir", "painting", "portrait", "room",
    "sculpture", "shadow", "silhouette", "statue", "surreal", "surrealism",
    "tunnel", "wall", "woman",
}

# Strong nature vocabulary. A hit that carries these tags is rejected unless
# it also carries a conceptual tag (e.g. architecture with a patch of sky).
NATURE_TAGS = {
    "animal", "aurora", "autumn", "beach", "bird", "bloom", "canyon", "cloud",
    "coast", "coastline", "desert", "field", "flower", "fog", "forest",
    "garden", "glacier", "grass", "hill", "horizon", "island", "lake",
    "landscape", "leaf", "meadow", "mist", "moon", "mountain", "nature",
    "ocean", "park", "pine", "plant", "rain", "river", "sea", "sky", "snow",
    "spring", "star", "summer", "sun", "sunrise", "sunset", "tree", "valley",
    "water", "waterfall", "wildlife", "winter", "woodland", "woods",
}

INFO_BUSINESS = (
    "подпишись", "подписывайтесь", "подписка", "курс", "марафон", "успей",
    "только сегодня", "ссылка в шапке", "записывайся", "записаться",
    "продаж", "оффер", "скидк", "бонус", "гайд", "воронк", "прогрев",
    "лидмагнит", "бесплатный вебинар", "наставнич", "коуч", "интенсив",
    "призыв", "жми", "переходи по ссылке",
)

EMOJI_RE = re.compile(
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
    "]"
)


class PixabayError(RuntimeError):
    """Raised when Pixabay cannot provide a usable conceptual image."""


@dataclass(frozen=True)
class PixabayImage:
    keyword: str
    image_id: int
    page_url: str
    image_url: str
    width: int
    height: int
    author: str
    tags: str
    local_path: str = ""

    @property
    def reference_id(self) -> str:
        return f"pixabay-{self.image_id}"


@dataclass
class EditorialMedia:
    """Small GeneratedMedia-compatible wrapper for the Pixabay path."""

    reference_id: str
    kind: str = "photo"
    provider: str = "pixabay"
    image_path: str = ""
    width: int = 0
    height: int = 0
    secondary_image_path: str = ""
    prompt: str = ""
    negative_prompt: str = ""
    seed: int = 0
    screen_state: str = "concept"
    screen_description: str = ""
    screen_ru_path: str = ""
    screen_en_path: str = ""
    composition: int = 0
    engine: str = "pixabay:largeImageURL"
    design: str = "pixabay-editorial"
    layout: Dict[str, Any] = field(default_factory=dict)
    scenes: List[str] = field(default_factory=list)
    quality: Dict[str, Any] = field(default_factory=dict)
    feed_ru_paths: List[str] = field(default_factory=list)
    feed_en_paths: List[str] = field(default_factory=list)
    captions: List[Dict[str, Any]] = field(default_factory=list)
    keyword: str = ""
    image_url: str = ""
    page_url: str = ""
    author: str = ""
    version: str = EDITORIAL_VERSION

    @property
    def bytes(self) -> int:
        path = Path(self.image_path)
        return path.stat().st_size if path.exists() else 0


class PixabayClient:
    """Search and download one conceptual image from Pixabay."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        *,
        session: Optional[requests.Session] = None,
        media_dir: Optional[Path | str] = None,
        timeout: Tuple[int, int] = (10, 60),
    ):
        self.api_key = (api_key if api_key is not None else env("PIXABAY_API_KEY")).strip()
        self.session = session or requests.Session()
        self.media_dir = Path(media_dir or (BASE_DIR / "state" / "media"))
        self.timeout = timeout

    @property
    def available(self) -> bool:
        return bool(self.api_key)

    @staticmethod
    def choose_keyword(rng: Optional[random.Random] = None) -> str:
        return (rng or random.SystemRandom()).choice(CONCEPT_KEYWORDS)

    def search(
        self,
        keyword: str,
        *,
        per_page: int = 30,
        page: int = 1,
    ) -> List[Dict[str, Any]]:
        if not self.available:
            raise PixabayError("PIXABAY_API_KEY не задан")
        if keyword not in CONCEPT_KEYWORDS:
            raise PixabayError(f"Недопустимое ключевое слово: {keyword}")
        params = {
            "key": self.api_key,
            "q": keyword,
            "image_type": "photo",
            "safesearch": "true",
            "order": "popular",
            "per_page": max(3, min(int(per_page), 200)),
            "page": max(1, int(page)),
        }
        headers = {"User-Agent": "YoursanctuaryGrowth/168 (https://yoursanctuary.ru)"}
        last_error = ""
        for attempt in range(3):
            try:
                response = self.session.get(
                    PIXABAY_API,
                    params=params,
                    headers=headers,
                    timeout=self.timeout,
                )
            except requests.RequestException as exc:
                last_error = str(exc)
                if attempt < 2:
                    time.sleep(2 + attempt * 2)
                    continue
                raise PixabayError(f"Pixabay недоступен: {last_error}") from None
            if response.status_code == 400:
                raise PixabayError("Pixabay отклонил API-ключ (400)")
            if response.status_code == 429 or response.status_code >= 500:
                last_error = f"HTTP {response.status_code}"
                if attempt < 2:
                    time.sleep(5 + attempt * 5)
                    continue
                raise PixabayError(f"Pixabay временно недоступен: {last_error}") from None
            if response.status_code >= 400:
                raise PixabayError(f"Pixabay вернул HTTP {response.status_code}")
            try:
                payload = response.json()
            except ValueError:
                raise PixabayError("Pixabay вернул не JSON") from None
            hits = payload.get("hits") if isinstance(payload, dict) else None
            return [hit for hit in (hits or []) if isinstance(hit, dict)]
        raise PixabayError(last_error or "Pixabay не ответил")

    @staticmethod
    def _valid_hit(hit: Dict[str, Any]) -> bool:
        try:
            width = int(hit.get("imageWidth") or 0)
            height = int(hit.get("imageHeight") or 0)
        except (TypeError, ValueError):
            return False
        return bool(
            hit.get("largeImageURL")
            and hit.get("id")
            and width >= MIN_IMAGE_SIDE
            and height >= MIN_IMAGE_SIDE
        )

    @staticmethod
    def is_conceptual(hit: Dict[str, Any]) -> bool:
        tags = str(hit.get("tags") or "").lower()
        if not tags:
            return True
        words = {word.strip() for word in re.split(r"[,;]+", tags) if word.strip()}
        has_concept = bool(words & CONCEPT_TAGS)
        has_nature = bool(words & NATURE_TAGS)
        if has_nature and not has_concept:
            return False
        return True

    def select(
        self,
        keyword: Optional[str] = None,
        *,
        rng: Optional[random.Random] = None,
        per_page: int = 30,
    ) -> PixabayImage:
        keyword = keyword or self.choose_keyword(rng)
        hits = self.search(keyword, per_page=per_page)
        viable = [hit for hit in hits if self._valid_hit(hit) and self.is_conceptual(hit)]
        if not viable:
            viable = [hit for hit in hits if self._valid_hit(hit)]
        if not viable:
            raise PixabayError(f"Pixabay не нашёл концептуальных изображений: {keyword}")
        hit = (rng or random.SystemRandom()).choice(viable)
        page_url = str(hit.get("pageURL") or "")
        if not page_url and hit.get("id"):
            page_url = PIXABAY_PAGE + str(hit["id"]) + "/"
        return PixabayImage(
            keyword=keyword,
            image_id=int(hit.get("id") or 0),
            page_url=page_url,
            image_url=str(hit.get("largeImageURL") or ""),
            width=int(hit.get("imageWidth") or 0),
            height=int(hit.get("imageHeight") or 0),
            author=str(hit.get("user") or "Pixabay"),
            tags=str(hit.get("tags") or ""),
        )

    def download(self, image: PixabayImage, *, media_dir: Optional[Path | str] = None) -> PixabayImage:
        if not image.image_url:
            raise PixabayError("У изображения нет largeImageURL")
        target_dir = Path(media_dir or self.media_dir)
        target_dir.mkdir(parents=True, exist_ok=True)
        headers = {"User-Agent": "YoursanctuaryGrowth/168 (https://yoursanctuary.ru)"}
        try:
            response = self.session.get(
                image.image_url,
                headers=headers,
                timeout=self.timeout,
                stream=True,
            )
            response.raise_for_status()
        except requests.RequestException as exc:
            raise PixabayError(f"Не удалось скачать largeImageURL: {exc}") from None
        content_type = str(response.headers.get("Content-Type") or "").split(";")[0].lower()
        if content_type and not content_type.startswith("image/") and content_type != "application/octet-stream":
            raise PixabayError(f"Pixabay вернул не изображение: {content_type}")
        chunks: List[bytes] = []
        total = 0
        for chunk in response.iter_content(chunk_size=131072):
            if not chunk:
                continue
            total += len(chunk)
            if total > MAX_DOWNLOAD_BYTES:
                raise PixabayError("largeImageURL больше 20 МБ")
            chunks.append(chunk)
        if total < 30_000:
            raise PixabayError("Pixabay вернул слишком маленький файл")
        payload = b"".join(chunks)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        destination = target_dir / f"{stamp}-pixabay-{image.image_id}.jpg"
        try:
            with Image.open(io.BytesIO(payload)) as opened:
                frame = ImageOps.exif_transpose(opened).convert("RGB")
                if min(frame.size) < MIN_IMAGE_SIDE:
                    raise PixabayError(
                        f"Изображение слишком маленькое: {frame.size[0]}x{frame.size[1]}"
                    )
                frame.thumbnail((MAX_IMAGE_SIDE, MAX_IMAGE_SIDE), Image.LANCZOS)
                frame.save(destination, format="JPEG", quality=92, optimize=True, progressive=True)
        except PixabayError:
            raise
        except Exception as exc:
            raise PixabayError(f"Не удалось подготовить изображение: {exc}") from None
        return PixabayImage(
            keyword=image.keyword,
            image_id=image.image_id,
            page_url=image.page_url,
            image_url=image.image_url,
            width=image.width,
            height=image.height,
            author=image.author,
            tags=image.tags,
            local_path=str(destination),
        )

    def fetch_random(
        self,
        keyword: Optional[str] = None,
        *,
        rng: Optional[random.Random] = None,
        media_dir: Optional[Path | str] = None,
    ) -> PixabayImage:
        if not self.available:
            raise PixabayError("PIXABAY_API_KEY не задан")
        if keyword:
            return self.download(self.select(keyword, rng=rng), media_dir=media_dir)
        last_error: Optional[PixabayError] = None
        for _ in range(3):
            try:
                selected = self.select(self.choose_keyword(rng), rng=rng)
                return self.download(selected, media_dir=media_dir)
            except PixabayError as exc:
                last_error = exc
                log.warning("Pixabay попытка не удалась: %s", exc)
        raise last_error or PixabayError("Pixabay не дал изображение")


PR_DIRECTOR_PROMPT = (
    "Ты — PR-директор YOURSANCTUARY (психоанализ Юнга, путь Данте, цифровое убежище). "
    "Напиши пост (3-4 абзаца). Тон: загадочный, Quiet Luxury, без инфобизнеса. "
    "Темы: встреча с Тенью, уход от суеты, отказ от иллюзии выбора. "
    "В конце: https://yoursanctuary.ru"
)

FALLBACK_TEXTS: Dict[str, Tuple[str, ...]] = {
    "minimalist architecture": (
        "Тень не приходит извне. Она уже здесь — в стенах, которые мы считаем своими.",
        "Мы строим вокруг неё свет, стекло и порядок. Но порядок не отменяет встречу.",
        "Отказаться от иллюзии выбора — значит признать: иногда путь один. Через Ад — к Свету.",
        "YOURSANCTUARY — цифровое убежище для тех, кто готов идти внутрь.\n\nhttps://yoursanctuary.ru",
    ),
    "dark tunnel": (
        "У выхода из тоннеля нет обещаний. Есть только свет, который ещё не стал ответом.",
        "Суета предлагает обойти. Тень предлагает пройти.",
        "Мы редко выбираем второй путь. Но именно там заканчивается шум и начинается речь.",
        "YOURSANCTUARY — пространство, где можно не спешить к свету.\n\nhttps://yoursanctuary.ru",
    ),
    "abstract shadow": (
        "Тень не просит объяснений. Она просто занимает место, которое мы оставили.",
        "В суете легко принять её за декорацию. В тишине она становится собеседником.",
        "Встреча с Тенью — не падение. Это отказ от иллюзии, что можно выбрать только свет.",
        "YOURSANCTUARY — цифровое убежище для разговора без свидетелей.\n\nhttps://yoursanctuary.ru",
    ),
    "surrealism art": (
        "Сон помнит больше, чем день. Иногда достаточно одного кадра, чтобы это признать.",
        "Сюжет не складывается в маршрут. Он складывается в вопрос, на который нет быстрого ответа.",
        "Мы уходим от суеты не для того, чтобы сбежать. Мы уходим, чтобы услышать собственную тень.",
        "YOURSANCTUARY — место, где образы не обязаны быть понятными.\n\nhttps://yoursanctuary.ru",
    ),
    "monochrome portrait": (
        "Лицо без грима — уже признание. В нём меньше выбора, чем мы привыкли показывать.",
        "Тень на портрете не портит черты. Она возвращает им глубину.",
        "Отказ от иллюзии выбора начинается с честного взгляда. Не в зеркало — внутрь.",
        "YOURSANCTUARY — цифровое убежище без масок и лишних слов.\n\nhttps://yoursanctuary.ru",
    ),
    "sculpture dark": (
        "Камень устаёт быть статуей. Так же устаём мы — от роли, которую выбрали не мы.",
        "Тень ложится на плечи и не просит её сбросить. Она просит остановиться.",
        "Путь через Ад не требует героизма. Он требует согласия идти.",
        "YOURSANCTUARY — пространство для тех, кто больше не хочет изображать свет.\n\nhttps://yoursanctuary.ru",
    ),
    "minimalist interior": (
        "В пустой комнате слышно себя. Это не всегда приятно, но это честно.",
        "Мы заполняем пространство вещами, планами и чужими голосами. Тень ждёт, когда мы замолчим.",
        "Уход от суеты — не побег. Это способ вернуть себе право на один настоящий выбор.",
        "YOURSANCTUARY — цифровое убежище с минимумом лишнего.\n\nhttps://yoursanctuary.ru",
    ),
    "cinematic noir": (
        "В нуаре свет всегда виноват. Он показывает то, что герой хотел бы оставить в тени.",
        "Кадр не объясняет. Он держит паузу, в которой становится слышно дыхание.",
        "Встреча с Тенью — это не финал. Это первый честный кадр.",
        "YOURSANCTUARY — кинематографичное пространство для неспешного пути.\n\nhttps://yoursanctuary.ru",
    ),
}


def _strip_markup(text: str) -> str:
    value = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    value = re.sub(r"```[a-zA-Z]*", "", value).replace("```", "")
    value = re.sub(r"^\s*#+\s*", "", value, flags=re.MULTILINE)
    value = value.replace("**", "").replace("__", "").replace("*", "")
    value = value.replace("`", "")
    value = EMOJI_RE.sub("", value)
    value = re.sub(r"#[\wА-Яа-яЁё-]+", "", value)
    value = re.sub(r"https?://\S+", "", value)
    value = re.sub(r"^\s*(пост|текст|заголовок)\s*:\s*", "", value, flags=re.IGNORECASE)
    value = re.sub(r"[ \t]+", " ", value)
    value = re.sub(r"\n{3,}", "\n\n", value)
    return value.strip()


def _split_paragraphs(text: str) -> List[str]:
    blocks = [block.strip(" \n\t-–—•*\"«»") for block in re.split(r"\n\s*\n", text) if block.strip()]
    blocks = [re.sub(r"\s+", " ", block).strip() for block in blocks]
    if len(blocks) >= 3:
        return blocks
    sentences = [part.strip() for part in re.split(r"(?<=[.!?…])\s+", " ".join(blocks)) if part.strip()]
    if len(sentences) < 3:
        return blocks
    chunks: List[str] = []
    size = max(1, len(sentences) // 4)
    for start in range(0, len(sentences), size):
        chunk = " ".join(sentences[start:start + size]).strip()
        if chunk:
            chunks.append(chunk)
        if len(chunks) == 4:
            break
    return chunks


def clean_post(text: str, keyword: str) -> str:
    """Normalize a model answer into 3-4 Telegram paragraphs + the URL."""
    value = _strip_markup(text)
    if not value:
        return ""
    lowered = value.lower()
    if any(term in lowered for term in INFO_BUSINESS):
        log.warning("Модель вернула инфобизнес-лексику; использую резервный текст")
        return ""
    paragraphs = _split_paragraphs(value)
    paragraphs = [paragraph for paragraph in paragraphs if len(paragraph) >= 12]
    if len(paragraphs) < 3:
        paragraphs = list(FALLBACK_TEXTS.get(keyword, FALLBACK_TEXTS["abstract shadow"]))[:-1]
    if len(paragraphs) > 4:
        paragraphs = paragraphs[:3] + [" ".join(paragraphs[3:])]
    tail = "\n\n" + EDITORIAL_URL
    limit = MAX_POST_CHARS - len(tail)
    # Keep at least three paragraphs; drop only the extra tail paragraph when
    # the model wrote long blocks, then cut at a sentence boundary if needed.
    while len(paragraphs) > 3 and len("\n\n".join(paragraphs)) > limit:
        paragraphs.pop()
    body = "\n\n".join(paragraphs[:4]).strip()
    if len(body) > limit:
        cut = body.rfind(". ", 0, limit)
        if cut < int(limit * 0.55):
            cut = body.rfind("\n\n", 0, limit)
        if cut >= int(limit * 0.55):
            body = body[:cut + 1].rstrip()
        else:
            body = body[:limit].rstrip(" ,;:—-.") + "…"
    return body + tail


def fallback_text(keyword: str) -> str:
    paragraphs = FALLBACK_TEXTS.get(keyword) or FALLBACK_TEXTS["abstract shadow"]
    return "\n\n".join(paragraphs)


class EditorialWriter:
    """PR-director text: OpenAI when configured, DeepSeek otherwise."""

    def __init__(
        self,
        deepseek: Any = None,
        *,
        session: Optional[requests.Session] = None,
    ):
        from ai_client import DeepSeekClient

        self.deepseek = deepseek or DeepSeekClient()
        self.session = session or requests.Session()
        self.openai_key = env("OPENAI_API_KEY")
        self.openai_model = env("OPENAI_MODEL", "gpt-4o-mini")
        self.openai_base = env("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")

    def _openai_chat(self, user_prompt: str) -> str:
        response = self.session.post(
            f"{self.openai_base}/chat/completions",
            headers={
                "Authorization": f"Bearer {self.openai_key}",
                "Content-Type": "application/json",
            },
            json={
                "model": self.openai_model,
                "messages": [
                    {"role": "system", "content": PR_DIRECTOR_PROMPT},
                    {"role": "user", "content": user_prompt},
                ],
                "temperature": 0.85,
                "max_tokens": 900,
            },
            timeout=(15, 90),
        )
        if response.status_code == 401:
            raise RuntimeError("OpenAI отклонил API-ключ (401)")
        if response.status_code >= 400:
            raise RuntimeError(f"OpenAI HTTP {response.status_code}")
        payload = response.json()
        return str(payload["choices"][0]["message"]["content"] or "")

    def write(self, keyword: str, image: Optional[PixabayImage] = None) -> Tuple[str, str]:
        motif = KEYWORD_MOTIFS.get(keyword, "тишина после шума")
        user_prompt = (
            f"Ключевое изображение: {keyword} ({motif}).\n"
            "Напиши пост из 3-4 абзацев. Без заголовка, списков, эмодзи и хэштегов. "
            "Без призывов подписаться и без инфобизнеса. Не пересказывай изображение буквально. "
            "Последняя строка — https://yoursanctuary.ru"
        )
        source = "fallback"
        try:
            if self.openai_key:
                raw = self._openai_chat(user_prompt)
                source = "openai"
            else:
                raw = self.deepseek.chat(
                    PR_DIRECTOR_PROMPT,
                    user_prompt,
                    temperature=0.85,
                    max_tokens=900,
                    timeout=90,
                )
                source = "deepseek"
            cleaned = clean_post(raw, keyword)
            if cleaned:
                return cleaned, source
            log.warning("Текст модели не прошёл редакционную проверку; резервный текст")
        except Exception as exc:
            log.warning("Генерация текста не удалась (%s); резервный текст", exc)
        return fallback_text(keyword), "fallback"


class PixabayPoster:
    """Build, preview and deliver one Pixabay + PR-director post."""

    def __init__(
        self,
        *,
        db: GrowthDB,
        telegram: Any = None,
        deepseek: Any = None,
        client: Optional[PixabayClient] = None,
        writer: Optional[EditorialWriter] = None,
        media_dir: Optional[Path | str] = None,
    ):
        self.db = db
        self.telegram = telegram
        self.client = client or PixabayClient(media_dir=media_dir)
        self.writer = writer or EditorialWriter(deepseek)
        self.media_dir = Path(media_dir or (BASE_DIR / "state" / "media"))

    @property
    def ready(self) -> bool:
        return self.client.available

    def _unique_image(self, keyword: Optional[str]) -> PixabayImage:
        last: Optional[PixabayImage] = None
        for attempt in range(3):
            image = self.client.fetch_random(keyword, media_dir=self.media_dir)
            last = image
            key = f"pixabay_used:{image.image_id}"
            if not self.db.get_meta(key):
                self.db.set_meta(key, "1")
                return image
            log.info("Pixabay %s уже использовался; повтор %s", image.image_id, attempt + 1)
        if last is None:
            raise PixabayError("Pixabay не дал изображение")
        return last

    def preview(
        self,
        *,
        keyword: Optional[str] = None,
        image: Optional[PixabayImage] = None,
        slot: Optional[str] = None,
    ) -> Dict[str, Any]:
        if image is None:
            image = self._unique_image(keyword)
        text, source = self.writer.write(image.keyword, image)
        media = EditorialMedia(
            reference_id=image.reference_id,
            image_path=image.local_path,
            width=image.width,
            height=image.height,
            prompt=PR_DIRECTOR_PROMPT,
            composition=0,
            layout={"align": "editorial", "keyword": image.keyword},
            scenes=[image.keyword],
            quality={
                "ok": bool(image.local_path and Path(image.local_path).exists()),
                "engine": "pixabay",
                "keyword": image.keyword,
                "source_url": image.image_url,
                "page_url": image.page_url,
                "author": image.author,
                "version": EDITORIAL_VERSION,
            },
            keyword=image.keyword,
            image_url=image.image_url,
            page_url=image.page_url,
            author=image.author,
        )
        angle = {
            "key": image.keyword,
            "ru": image.keyword,
            "en": image.keyword,
            "ru_headline": "Встреча с Тенью",
            "ru_subhead": KEYWORD_MOTIFS.get(image.keyword, ""),
            "en_headline": "Meeting the Shadow",
            "en_subhead": image.keyword,
        }
        reference = {
            "id": image.reference_id,
            "title": image.keyword,
            "url": image.page_url,
            "image_url": image.image_url,
            "status": "approved",
            "format": "photo",
            "source": "pixabay",
            "author": image.author,
        }
        bilingual = BilingualPost(
            ru_text=text,
            en_title="",
            en_text="",
            source=source,
            slide_headline_ru=angle["ru_headline"],
            slide_subhead_ru=angle["ru_subhead"],
            slide_headline_en=angle["en_headline"],
            slide_subhead_en=angle["en_subhead"],
        )
        return {
            "reference": reference,
            "media": media,
            "generation": media,
            "text": text,
            "source": source,
            "bilingual": bilingual,
            "angle": angle,
            "theme": image.keyword,
            "keyword": image.keyword,
            "image": image,
            "version": EDITORIAL_VERSION,
        }

    def _review_buttons(self, text: str, prefix: str, item_id: str) -> None:
        from webhook_bridge import WebhookBridge

        bridge = WebhookBridge.from_env()
        if bridge:
            self.db.persist_cloud_state(env("GITHUB_REF_NAME"))
            bridge.register([(prefix, item_id)])
        self.telegram.api_call(
            "sendMessage",
            {
                "chat_id": self.telegram.admin_chat_id,
                "text": text,
                "reply_markup": json.dumps(
                    {
                        "inline_keyboard": [
                            [
                                {"text": "Утвердить", "callback_data": f"{prefix}:yes:{item_id}"},
                                {"text": "Отклонить", "callback_data": f"{prefix}:no:{item_id}"},
                            ]
                        ]
                    }
                ),
            },
        )

    def admin_test(self) -> Dict[str, Any]:
        if not self.telegram:
            raise RuntimeError("Telegram не настроен")
        preview = self.preview()
        image: PixabayImage = preview["image"]
        caption = preview["bilingual"].ru_text
        if not caption:
            raise RuntimeError("Пустой текст поста")
        caption_id = None
        if len(caption) <= MAX_CAPTION:
            media = self.telegram.send_media_to(
                self.telegram.admin_chat_id,
                image_path=image.local_path,
                caption=caption,
            )
        else:
            media = self.telegram.send_media_to(
                self.telegram.admin_chat_id,
                image_path=image.local_path,
            )
            caption_id = self.telegram.send_message(
                self.telegram.admin_chat_id, caption
            ).get("message_id")
        media_id = media.get("message_id")
        if not media_id:
            raise RuntimeError("Telegram не подтвердил тестовый пост")
        meta = (
            f"Pixabay v{EDITORIAL_VERSION} · {image.keyword}\n"
            f"{image.image_url}\n"
            f"{image.page_url}\n"
            f"Автор: {image.author}"
        )
        text_id = None
        try:
            text_id = self.telegram.send_message(self.telegram.admin_chat_id, meta).get("message_id")
        except Exception as exc:
            log.warning("Не удалось отправить метаданные Pixabay: %s", exc)
        log.info(
            "PIXABAY_TEST_SENT media=%s text=%s keyword=%s image=%s source=%s",
            media_id,
            text_id,
            image.keyword,
            image.image_id,
            preview["source"],
        )
        return {
            "reference": preview["reference"],
            "media": preview["media"],
            "generation": preview["generation"],
            "bilingual": preview["bilingual"],
            "media_message_id": media_id,
            "text_message_id": text_id,
            "caption_message_id": caption_id,
            "keyword": image.keyword,
            "image": image,
            "source": preview["source"],
        }

    def create_draft(self, slot: Optional[str] = None) -> Dict[str, Any]:
        if not self.telegram:
            raise RuntimeError("Telegram не настроен")
        if slot and self.db.review_slot_exists(slot):
            return {"skipped": True, "reason": "draft_exists"}
        preview = self.preview()
        image: PixabayImage = preview["image"]
        caption = preview["bilingual"].ru_text
        if not caption:
            return {"skipped": True, "reason": "caption_invalid"}
        if len(caption) > MAX_CAPTION:
            caption = caption[: MAX_CAPTION - 1].rstrip(" ,;:—-.") + "…"
        draft_id = uuid.uuid4().hex
        if not self.db.save_review_draft(draft_id, slot, image.reference_id, caption):
            return {"skipped": True, "reason": "draft_exists"}
        delivered = self.telegram.send_media_to(
            self.telegram.admin_chat_id,
            image_path=image.local_path,
            caption=caption,
        )
        message_id = delivered.get("message_id")
        if not message_id:
            raise RuntimeError("Telegram draft message ID missing")
        self.db.set_review_message(draft_id, int(message_id))
        self._review_buttons(
            "Черновик v168 · " + image.keyword + " · " + draft_id[:8],
            "draft",
            draft_id,
        )
        return {
            "skipped": True,
            "reason": "draft_pending",
            "draft_id": draft_id,
            "keyword": image.keyword,
            "image_id": image.image_id,
            "source": preview["source"],
        }


def format_pixabay_preview(preview: Dict[str, Any]) -> str:
    image: PixabayImage = preview["image"]
    media: EditorialMedia = preview["media"]
    return (
        "\n" + "=" * 68 + "\n"
        f"КОНЦЕПТУАЛЬНЫЙ ПОСТ v{EDITORIAL_VERSION} · {image.keyword}\n"
        + "=" * 68 + "\n"
        f"Pixabay: {image.image_id} · {image.width}x{image.height} · {image.author}\n"
        f"largeImageURL: {image.image_url}\n"
        f"Страница: {image.page_url}\n"
        f"Локальный файл: {media.image_path}\n"
        f"Текст: {preview['source']}\n"
        + "-" * 68 + "\n"
        + preview["text"] + "\n"
    )
