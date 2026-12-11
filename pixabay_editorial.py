"""Conceptual Pixabay editorial posts for YOURSANCTUARY (v171).

The language model writes only the body of the post: three or four short
mass-market paragraphs, no brand name and no link. The script appends the
brand line and the URL, so those two elements are never left to the model.
Every post starts with one of four opening types chosen by the script.

The text ends with an ``[image: ...]`` tag built from concrete objects
(interior, corridor, window, glass, rain, shadow, architecture, street light,
silhouette). The bot strips the tag, searches Pixabay with it and downloads
the ``largeImageURL``, so the picture supports the copy instead of being
picked blindly.

No landscapes, no forests, no sea, no app screenshots. When the language
model is unavailable the writer picks one of twelve curated simple posts.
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
from typing import Any, Dict, Iterable, List, Optional, Tuple

import requests
from PIL import Image, ImageOps

from config import BASE_DIR, env
from content_pipeline import BilingualPost
from db import GrowthDB

log = logging.getLogger(__name__)

EDITORIAL_VERSION = "171"
PIXABAY_API = "https://pixabay.com/api/"
PIXABAY_PAGE = "https://pixabay.com/photos/"
EDITORIAL_URL = "https://yoursanctuary.ru"
# The only place the brand name is written. The model never sees it and never
# prints it; the script inserts this line between the body and the URL.
BRAND_NAME = "YOURSANCTUARY"
BRAND_LINE = BRAND_NAME
BRAND_RE = re.compile(r"yoursanctuary", re.IGNORECASE)
MAX_CAPTION = 1024
# v171 keeps the 800-character post and reserves room for the brand line and
# the URL that the script appends after the model's body.
MAX_POST_CHARS = 800
FINAL_TAIL = f"\n\n{BRAND_LINE}\n{EDITORIAL_URL}"
BODY_LIMIT = MAX_POST_CHARS - len(FINAL_TAIL)
MAX_DOWNLOAD_BYTES = 20_000_000
MIN_IMAGE_SIDE = 800
MAX_IMAGE_SIDE = 2048

# Stock phrases that made v170 posts sound identical. A body containing any of
# them is discarded and the writer asks the model again.
CLICHE_PHRASES: Tuple[str, ...] = (
    "здесь не нужно выбирать",
    "здесь не нужно ничего выбирать",
    "история идёт сама",
    "история идет сама",
    "без вашего участия",
)

# The body ends with one of these bridges, so the script-owned link does not
# arrive out of nowhere. The model sees these examples; fallbacks pick one too.
BRIDGE_PHRASES: Tuple[str, ...] = (
    "Если вам нужна эта пауза, она уже ждёт вас:",
    "Попробуйте просто посмотреть:",
    "Одна история — и станет тише:",
)


# The only queries the editorial bot is allowed to use. The first seven are
# offered to the model; the last two are conversion targets for the retired
# abstract tags. One query per post; no free-form search.
CONCEPT_KEYWORDS: Tuple[str, ...] = (
    "minimalist interior",
    "empty corridor",
    "dark window",
    "foggy glass",
    "rain on window",
    "abstract dark shadow",
    "minimalist architecture",
    "dark street light",
    "silhouette",
)

PROMPT_KEYWORDS: Tuple[str, ...] = CONCEPT_KEYWORDS[:7]

# The old v169 tags are converted instead of being sent to Pixabay.
LEGACY_TAG_MAP: Dict[str, str] = {
    "minimalist architecture": "minimalist architecture",
    "dark tunnel": "empty corridor",
    "abstract shadow": "silhouette",
    "surrealism art": "foggy glass",
    "monochrome portrait": "silhouette",
    "sculpture dark": "abstract dark shadow",
    "minimalist interior": "minimalist interior",
    "cinematic noir": "dark street light",
}

KEYWORD_MOTIFS: Dict[str, str] = {
    "minimalist interior": "пустая комната, в которой слышно себя",
    "empty corridor": "коридор без лишних дверей",
    "dark window": "окно, в котором темно",
    "foggy glass": "стекло, на котором осел туман",
    "rain on window": "дождь по стеклу",
    "abstract dark shadow": "тень без предмета",
    "minimalist architecture": "стены без ничего лишнего",
    "dark street light": "фонарь на пустой улице",
    "silhouette": "человек на свету",
}

# Lexical cues that tie a tag to something actually present in the body. The
# order is also the inference priority.
TAG_CUES: Dict[str, Tuple[str, ...]] = {
    "empty corridor": ("коридор", "тоннел", "туннел", "проход", "подъезд", "лестниц", "двер"),
    "rain on window": ("дожд", "ливн"),
    "foggy glass": ("туман", "запотел"),
    "dark window": ("окн", "стекл", "подоконник"),
    "silhouette": ("силуэт", "фигур", "человек"),
    "abstract dark shadow": ("тень", "тени", "темн"),
    "dark street light": ("фонар", "улиц", "дорог"),
    "minimalist interior": ("комнат", "интерьер", "квартир", "кресл", "диван", "дом"),
    "minimalist architecture": ("архитектур", "город", "стен", "здан", "фасад", "бетон"),
}

# Tags that keep a hit inside the conceptual language.
CONCEPT_TAGS = {
    "abstract", "architecture", "architectural", "art", "building", "cinema",
    "cinematic", "concept", "conceptual", "corridor", "dark", "door", "facade",
    "figure", "film", "fog", "glass", "hall", "interior", "lamp", "light",
    "man", "minimal", "minimalist", "monochrome", "noir", "painting",
    "portrait", "rain", "room", "sculpture", "shadow", "silhouette", "statue",
    "street", "surreal", "surrealism", "tunnel", "wall", "window", "woman",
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
        headers = {"User-Agent": "YoursanctuaryGrowth/171 (https://yoursanctuary.ru)"}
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
        headers = {"User-Agent": "YoursanctuaryGrowth/171 (https://yoursanctuary.ru)"}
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
    "Ты — PR-директор приложения-убежища. Вместо бесконечной ленты здесь "
    "короткое интерактивное кино: человек перестаёт выбирать и просто смотрит.\n"
    "Аудитория — занятые люди, которые устали от уведомлений, решений и "
    "необходимости всё контролировать. Пиши так, чтобы понял человек после "
    "работы, с телефоном в руке.\n"
    "Формат: 3–4 коротких абзаца, в каждом 1–2 предложения. Одна мысль на "
    "абзац. Тон: Quiet Luxury — спокойный, простой, без давления.\n"
    "Последний абзац тела — короткая фраза-мостик к ссылке, с двоеточием в "
    "конце. Примеры: «Если вам нужна эта пауза, она уже ждёт вас:», "
    "«Попробуйте просто посмотреть:», «Одна история — и станет тише:». "
    "Бренд и ссылку не добавляй — их добавит редактор.\n"
    "Не используй штампы «Здесь не нужно выбирать», «Здесь не нужно ничего "
    "выбирать», «история идёт сама», «без вашего участия» и похожие. Каждый "
    "пост формулируй по-новому.\n"
    "Не упоминай название приложения и не добавляй ссылку: их добавит "
    "редактор. Не пиши «приложение», «сервис» или «платформа» больше одного "
    "раза.\n"
    "Запрещено: философские термины (Юнг, Данте, архетип, психоанализ), "
    "метафоры ради метафор, эмодзи, хэштеги, заголовки, списки, призывы "
    "подписаться, купить или успеть. Не обещай лечение, терапию, улучшение "
    "сна или психологические эффекты. Не начинай текст со слов «Телефон», "
    "«Экран», «Смартфон».\n"
    "Тело поста — не больше 700 символов.\n"
    "В самом конце отдельной строкой укажи тег изображения строго в формате "
    "[image: <тег>]. Выбери ровно один тег из списка: minimalist interior, "
    "empty corridor, dark window, foggy glass, rain on window, abstract dark "
    "shadow, minimalist architecture. Тег выбирай по конкретному предмету или "
    "локации, упомянутой во втором абзаце: окно — dark window, комната — "
    "minimalist interior, коридор — empty corridor, стекло — foggy glass или "
    "rain on window. Не выбирай тег только по общему настроению.\n"
    "Пример тона (не копируй дословно): «Вы устали выбирать. Каждый день — "
    "сотни решений. Отдайте контроль. Просто свайпните.»"
)

IMAGE_TAG_RE = re.compile(
    r"[\[(]\s*image\s*:\s*([^\]\)\n]+?)\s*[\])]", re.IGNORECASE
)

# The model may shorten or paraphrase a tag; map the loose form back onto a
# query the bot is allowed to send to Pixabay.
TAG_ALIASES: Dict[str, str] = {
    "architecture": "minimalist architecture",
    "building": "minimalist architecture",
    "empty room": "minimalist interior",
    "interior": "minimalist interior",
    "room": "minimalist interior",
    "corridor": "empty corridor",
    "hallway": "empty corridor",
    "tunnel": "empty corridor",
    "window": "dark window",
    "rain": "rain on window",
    "fog": "foggy glass",
    "glass": "foggy glass",
    "mist": "foggy glass",
    "shadow": "abstract dark shadow",
    "silhouette": "silhouette",
    "street": "dark street light",
    "lamp": "dark street light",
    "noir": "dark street light",
    "cinema": "dark street light",
}

# Words that pull the copy back into the intellectual register the brief
# retires. A model answer that still leans on them is discarded.
HEAVY_TERMS = (
    "юнг", "данте", "архетип", "психоанализ", "бессознательн", "эзотер",
    "алхими", "символизм", "экзистенц", "трансцендент", "терап", "лечит",
    "медитац",
)

# Four hard-coded openings. The script picks one at random and passes the
# instruction to the model; the cleaner rejects a body that still opens with a
# phone or a screen.
OPENING_TYPES: Tuple[Tuple[str, str], ...] = (
    (
        "question",
        "Начни с вопроса к читателю. Первое предложение — вопрос, например: "
        "«Сколько решений вы приняли сегодня?»",
    ),
    (
        "object",
        "Начни с описания предмета. Первое предложение — конкретный предмет "
        "и деталь, например: «Чашка кофе давно остыла.»",
    ),
    (
        "quote",
        "Начни с короткой реплики от лица пользователя в кавычках, например: "
        "«Я просто хочу, чтобы кто-то решил за меня.»",
    ),
    (
        "weather",
        "Начни с погоды или времени суток, например: «За окном уже стемнело.»",
    ),
)

OPENING_KEYS: Tuple[str, ...] = tuple(key for key, _ in OPENING_TYPES)
FORBIDDEN_OPENINGS: Tuple[str, ...] = (
    "телефон", "экран", "смартфон", "phone", "screen",
)

# Twelve ready bodies keep the channel alive when the model or the network is
# down. The brand line and the URL are appended by finalize_post(), so these
# bodies carry neither.
FALLBACK_POSTS: Tuple[Tuple[str, str], ...] = (
    (
        "silhouette",
        "Сколько решений вы приняли сегодня? Что съесть, что ответить, что "
        "посмотреть. К вечеру голова гудит.\n\n"
        "Можно на несколько минут перестать выбирать. Одно короткое кино, "
        "один жест — и дальше всё идёт без вас.\n\n"
        "Это не побег. Это пауза, после которой проще вернуться.",
    ),
    (
        "dark window",
        "Вы помните, когда в последний раз просто смотрели? Без выбора, без "
        "следующего видео, без решения остаться.\n\n"
        "Несколько минут короткого кино возвращают это ощущение. Смотреть "
        "можно, ничего не решая.\n\n"
        "Иногда этого достаточно.",
    ),
    (
        "minimalist interior",
        "Что останется, если убрать ленту? Несколько минут тишины и одна "
        "история.\n\n"
        "Вы не обязаны ничего листать. Можно открыть и просто смотреть.\n\n"
        "Дальше решение за вами.",
    ),
    (
        "minimalist interior",
        "Чашка кофе давно остыла. На столе всё ещё лежит телефон экраном "
        "вниз.\n\n"
        "В такие минуты выбор становится лишним. Короткое кино идёт само, а "
        "вы просто смотрите.\n\n"
        "Можно ничего не решать.",
    ),
    (
        "foggy glass",
        "На подоконнике лежит раскрытая книга. Страница одна и та же уже "
        "десять минут.\n\n"
        "Мысль не держится за текст, зато держится за сто мелких решений.\n\n"
        "Пауза на несколько минут помогает вернуть внимание к одному.",
    ),
    (
        "dark window",
        "Пульт лежит на подлокотнике, экран телевизора погас. Ряды обложек "
        "больше не тянутся.\n\n"
        "Вместо выбора можно просто включить одну короткую историю.\n\n"
        "Она закончится сама, и ничего не нужно будет решать.",
    ),
    (
        "empty corridor",
        "«Я просто хочу, чтобы кто-то решил за меня» — знакомая мысль после "
        "долгого дня.\n\n"
        "В коротком кино сюжет решает всё сам. Вам остаётся смотреть и "
        "дышать.\n\n"
        "Иногда это и есть отдых.",
    ),
    (
        "rain on window",
        "«Ещё один ролик, и всё» — так заканчивается почти каждый вечер.\n\n"
        "Лента не умеет останавливаться. Короткая история — умеет.\n\n"
        "Попробуйте одну. Без выбора и без счётчика.",
    ),
    (
        "abstract dark shadow",
        "«У меня нет сил выбирать» — это не лень. Это перегруз.\n\n"
        "Когда решений слишком много, помогает не новое решение, а пауза.\n\n"
        "Несколько минут без выбора возвращают ясность.",
    ),
    (
        "dark street light",
        "За окном уже стемнело. В комнате горит только настольная лампа.\n\n"
        "В такой тишине хорошо смотреть короткое кино, где ничего не нужно "
        "решать.\n\n"
        "Одна история, и вечер становится тише.",
    ),
    (
        "rain on window",
        "Дождь стучит по стеклу, и никуда не хочется идти.\n\n"
        "Это хорошее время, чтобы перестать выбирать. Короткое кино идёт "
        "само.\n\n"
        "Смотрите столько, сколько хочется.",
    ),
    (
        "foggy glass",
        "Утро начинается с серого света и чужих уведомлений.\n\n"
        "Ещё до первого решения можно взять паузу. Несколько минут тишины и "
        "один кадр.\n\n"
        "Потом день продолжится.",
    ),
)


# One plain everyday situation per post keeps the copy from repeating the
# same opening line while staying inside the mass-market register.
TOPIC_HINTS: Tuple[str, ...] = (
    "вечер после работы, телефон всё ещё в руке",
    "ночной скроллинг вместо сна",
    "сто вкладок и ни одного решения",
    "выходные, в которые не хочется ничего планировать",
    "очередь уведомлений, на которые не хочется отвечать",
    "поездка в транспорте, где нечем себя занять",
    "утро, которое начинается с чужой ленты",
    "разговор, после которого хочется тишины",
    "дом, где все ждут от вас решения",
    "пауза между задачами, которой всё время не хватает",
    "вечер, когда не хочется выбирать фильм",
    "момент, когда устали быть сильным",
)


def _normalize_tag(value: str) -> str:
    tag = re.sub(r"\s+", " ", (value or "").strip().strip("\"'«»")).lower()
    tag = tag.strip(" .,;:—-")
    if tag in CONCEPT_KEYWORDS:
        return tag
    if tag in LEGACY_TAG_MAP:
        return LEGACY_TAG_MAP[tag]
    for alias, canonical in sorted(TAG_ALIASES.items(), key=lambda item: -len(item[0])):
        if alias in tag:
            return canonical
    return ""


def _normalized_text(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").lower().replace("ё", "е")).strip()


def tag_supports_text(tag: str, text: str) -> bool:
    """True when the body actually names something the tag points at."""
    lowered = _normalized_text(text)
    return any(stem in lowered for stem in TAG_CUES.get(tag, ()))


def _infer_tag(text: str) -> str:
    for tag in TAG_CUES:
        if tag_supports_text(tag, text):
            return tag
    return ""


def resolve_image_tag(
    raw_tag: str,
    text: str = "",
    *,
    rng: Optional[random.Random] = None,
    strict: bool = False,
) -> str:
    """Turn the model's tag into one of the nine allowed Pixabay queries.

    With ``strict`` a tag that has no lexical support in the body is replaced
    by a tag inferred from the body; if nothing can be inferred, an empty
    string is returned so the writer can ask the model again.
    """
    tag = _normalize_tag(raw_tag)
    if tag and (not strict or tag_supports_text(tag, text)):
        return tag
    inferred = _infer_tag(text)
    if inferred:
        return inferred
    if strict:
        return ""
    return (rng or random.SystemRandom()).choice(CONCEPT_KEYWORDS)


def extract_image_tag(text: str) -> Tuple[str, str]:
    """Split a model answer into (copy without the tag, raw tag)."""
    raw = text or ""
    match = IMAGE_TAG_RE.search(raw)
    if not match:
        return raw, ""
    return IMAGE_TAG_RE.sub("", raw), match.group(1).strip()


def fallback_post(
    rng: Optional[random.Random] = None,
    avoid_tags: Iterable[str] = (),
) -> Tuple[str, str]:
    chooser = rng or random.SystemRandom()
    avoid = {tag for tag in avoid_tags if tag in CONCEPT_KEYWORDS}
    candidates = [
        (tag, text) for tag, text in FALLBACK_POSTS if tag not in avoid
    ] or list(FALLBACK_POSTS)
    tag, text = chooser.choice(candidates)
    bridge = chooser.choice(BRIDGE_PHRASES)
    return f"{text}\n\n{bridge}", tag


def _strip_markup(text: str) -> str:
    value = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    value = re.sub(r"```[a-zA-Z]*", "", value).replace("```", "")
    value = re.sub(r"^\s*#+\s*", "", value, flags=re.MULTILINE)
    value = value.replace("**", "").replace("__", "").replace("*", "")
    value = value.replace("`", "")
    value = EMOJI_RE.sub("", value)
    value = re.sub(r"#[\wА-Яа-яЁё-]+", "", value)
    value = re.sub(r"(?im)^\s*[\[(]?\s*image\s*:.*$", "", value)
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
    if len(sentences) == 3:
        return sentences
    if len(sentences) == 4:
        return [" ".join(sentences[:2]), sentences[2], sentences[3]]
    chunks = [
        " ".join(sentences[start:start + 2]).strip()
        for start in range(0, len(sentences), 2)
    ]
    return [chunk for chunk in chunks if chunk][:4]


def _bad_opening(text: str) -> str:
    """Return the forbidden first word of a body, or an empty string."""
    cleaned = (text or "").lstrip(" \n\t\"'«»-—–")
    match = re.match(r"[А-Яа-яЁёA-Za-z]+", cleaned)
    if not match:
        return ""
    word = match.group(0).lower()
    return word if word in FORBIDDEN_OPENINGS else ""


def clean_post(text: str, keyword: str = "") -> str:
    """Normalize a model answer into a 3-4 paragraph body, no brand, no link.

    Returns an empty string when the answer is too thin, carries infobusiness
    vocabulary, still uses the heavy philosophical register, mentions the
    brand or opens with a phone/screen word. The writer then replaces it with
    one of the twelve curated fallbacks.
    """
    body, _ = extract_image_tag(text)
    value = _strip_markup(body)
    if not value:
        return ""
    if BRAND_RE.search(value):
        log.warning("Модель упомянула бренд; бренд добавляет только скрипт")
        return ""
    lowered = value.lower()
    normalized = _normalized_text(value)
    for phrase in CLICHE_PHRASES:
        if _normalized_text(phrase) in normalized:
            log.warning("Модель повторила штамп «%s»; резервный текст", phrase)
            return ""
    for term in INFO_BUSINESS:
        if term in lowered:
            log.warning("Модель вернула инфобизнес-лексику (%s); резервный текст", term)
            return ""
    for term in HEAVY_TERMS:
        if term in lowered:
            log.warning("Модель вернула тяжёлый философский регистр (%s); резервный текст", term)
            return ""
    bad = _bad_opening(value)
    if bad:
        log.warning("Модель начала пост со слова «%s»; резервный текст", bad)
        return ""
    paragraphs = _split_paragraphs(value)
    paragraphs = [paragraph for paragraph in paragraphs if len(paragraph) >= 12]
    if len(paragraphs) < 3:
        log.warning("Модель вернула меньше трёх абзацев (%s); резервный текст", len(paragraphs))
        return ""
    bridge = paragraphs[-1].strip()
    if not bridge.endswith(":"):
        log.warning("Модель не закончила тело фразой-мостиком с двоеточием")
        return ""
    content = paragraphs[:-1]
    if len(content) > 3:
        content = content[:2] + [" ".join(content[2:])]
    if len(content) < 2:
        log.warning("Модель не оставила двух абзацев перед мостиком")
        return ""
    limit = BODY_LIMIT
    # Keep the bridge; trim the content paragraphs before it, never after.
    while len(content) > 2 and len("\n\n".join(content + [bridge])) > limit:
        content.pop()
    text = "\n\n".join(content)
    if len(text) + 2 + len(bridge) > limit:
        allowance = max(40, limit - len(bridge) - 2)
        cut = text.rfind(". ", 0, allowance)
        if cut < int(allowance * 0.55):
            cut = text.rfind("\n\n", 0, allowance)
        if cut >= int(allowance * 0.55):
            text = text[:cut + 1].rstrip()
        else:
            text = text[:allowance - 1].rstrip(" ,;:—-.") + "…"
    body = f"{text}\n\n{bridge}"
    if len(body) > limit:
        log.warning("Тело с мостиком не влезает в лимит (%s)", len(body))
        return ""
    return body


def clean_generated_post(text: str) -> Tuple[str, str]:
    """Clean the copy and return it together with the raw image tag."""
    body, raw_tag = extract_image_tag(text)
    return clean_post(body), raw_tag


def finalize_post(body: str) -> str:
    """Append the only brand line and the URL, both controlled by the script."""
    clean = (body or "").strip()
    if not clean:
        return ""
    return f"{clean}{FINAL_TAIL}"


def choose_opening(
    avoid_openings: Iterable[str] = (),
    *,
    rng: Optional[random.Random] = None,
) -> Tuple[str, str]:
    """Pick one of the four hard-coded openings, avoiding recent ones."""
    avoid = set(avoid_openings)
    candidates = [
        item for item in OPENING_TYPES if item[0] not in avoid
    ] or list(OPENING_TYPES)
    return (rng or random.SystemRandom()).choice(candidates)


@dataclass
class EditorialCopy:
    """One ready-to-publish text plus the image query it asks for."""

    text: str
    source: str
    image_tag: str
    opening: str = ""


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

    def write(
        self,
        hint: str = "",
        avoid_tags: Iterable[str] = (),
        avoid_openings: Iterable[str] = (),
    ) -> EditorialCopy:
        """Write only the body; brand and URL are added by finalize_post()."""
        avoid = [tag for tag in avoid_tags if tag in CONCEPT_KEYWORDS]
        opening_avoid = list(avoid_openings)
        last_error = ""
        for attempt in range(2):
            opening_key, opening_instruction = choose_opening(opening_avoid)
            opening_avoid.append(opening_key)
            user_prompt = (
                "Напиши тело поста для Telegram по правилам выше. "
                "Не добавляй заголовок, подпись или пояснение от себя. "
                "Не упоминай название приложения и не добавляй ссылку — их "
                "добавит редактор.\n"
                f"Начало: {opening_instruction}\n"
                "Не начинай текст со слов «Телефон», «Экран», «Смартфон».\n"
                "Последний абзац — короткая фраза-мостик с двоеточием в конце.\n"
                "Не используй штампы «Здесь не нужно выбирать», «история идёт "
                "сама», «без вашего участия»."
            )
            if hint:
                user_prompt += f"\nНастроение кадра: {hint}."
            else:
                situation = random.SystemRandom().choice(TOPIC_HINTS)
                user_prompt += (
                    f"\nСитуация: {situation}. Не пересказывай её буквально, "
                    "просто держи её в уме."
                )
            if avoid:
                user_prompt += (
                    "\nНе используй эти теги изображения: " + ", ".join(avoid) + "."
                )
            try:
                if self.openai_key:
                    raw = self._openai_chat(user_prompt)
                    source = "openai"
                else:
                    raw = self.deepseek.chat(
                        PR_DIRECTOR_PROMPT,
                        user_prompt,
                        temperature=0.75,
                        max_tokens=900,
                        timeout=90,
                    )
                    source = "deepseek"
                cleaned, raw_tag = clean_generated_post(raw)
                if cleaned:
                    tag = resolve_image_tag(raw_tag, cleaned, strict=True)
                    if tag:
                        return EditorialCopy(
                            text=cleaned,
                            source=source,
                            image_tag=tag,
                            opening=opening_key,
                        )
                    log.warning(
                        "Тег %s не подтверждён текстом; генерирую заново",
                        raw_tag or "—",
                    )
                    last_error = "tag_not_linked"
                else:
                    last_error = "cleaner"
            except Exception as exc:
                last_error = str(exc)
                log.warning("Попытка текста %s не удалась: %s", attempt + 1, exc)
        log.warning("Текст модели не прошёл проверку (%s); резервный текст", last_error)
        text, tag = fallback_post(avoid_tags=avoid)
        return EditorialCopy(text=text, source="fallback", image_tag=tag, opening="")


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
        if not self.client.available:
            raise PixabayError("PIXABAY_API_KEY не задан")
        recent = [
            tag.strip()
            for tag in (self.db.get_meta("pixabay_recent_tags") or "").split(",")
            if tag.strip() in CONCEPT_KEYWORDS
        ]
        recent_openings = [
            key.strip()
            for key in (self.db.get_meta("pixabay_recent_openings") or "").split(",")
            if key.strip() in OPENING_KEYS
        ]
        copy = self.writer.write(
            hint=keyword or "",
            avoid_tags=recent,
            avoid_openings=recent_openings,
        )
        if copy.image_tag in recent:
            log.info(
                "Модель повторила тег %s; оставляю выбор как есть", copy.image_tag
            )
        if image is None:
            target = keyword or copy.image_tag
            try:
                image = self._unique_image(target)
            except PixabayError as exc:
                log.warning(
                    "Pixabay не дал изображение по тегу %s (%s); беру случайный тег",
                    target,
                    exc,
                )
                image = self._unique_image(None)
        used_tag = (
            image.keyword if image.keyword in CONCEPT_KEYWORDS else copy.image_tag
        )
        recent_tags = [used_tag] + [tag for tag in recent if tag != used_tag]
        self.db.set_meta("pixabay_recent_tags", ",".join(recent_tags[:3]))
        if copy.opening:
            recent_openings = [copy.opening] + [
                key for key in recent_openings if key != copy.opening
            ]
            self.db.set_meta(
                "pixabay_recent_openings", ",".join(recent_openings[:3])
            )
        text = finalize_post(copy.text)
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
            "ru_headline": "Тихая пауза",
            "ru_subhead": KEYWORD_MOTIFS.get(image.keyword, ""),
            "en_headline": "A quiet pause",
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
            source=copy.source,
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
            "body": copy.text,
            "source": copy.source,
            "image_tag": copy.image_tag,
            "opening": copy.opening,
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
            "Черновик v171 · " + image.keyword + " · " + draft_id[:8],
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
    tag = preview.get("image_tag") or image.keyword
    opening = preview.get("opening") or "fallback"
    chars = len(preview["text"])
    return (
        "\n" + "=" * 68 + "\n"
        f"КОНЦЕПТУАЛЬНЫЙ ПОСТ v{EDITORIAL_VERSION} · {image.keyword}\n"
        + "=" * 68 + "\n"
        f"Начало: {opening}\n"
        f"Pixabay: {image.image_id} · {image.width}x{image.height} · {image.author}\n"
        f"Тег из текста: {tag}\n"
        f"largeImageURL: {image.image_url}\n"
        f"Страница: {image.page_url}\n"
        f"Локальный файл: {media.image_path}\n"
        f"Текст: {preview['source']}\n"
        f"Символов: {chars} / {MAX_POST_CHARS}\n"
        + "-" * 68 + "\n"
        + preview["text"] + "\n"
    )
