"""Радар русскоязычных обсуждений Yoursanctuary Growth.

Ищет свежие ветки в заданных сабреддитах и публичных RSS-лентах,
отбирает их по ключевым словам, просит DeepSeek оценить уместность
и подготовить человечный ответ. Готовую карточку получает админ.
"""
from __future__ import annotations

import hashlib
import html
import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Dict, List, Optional, Sequence, Tuple
from urllib.parse import urlparse
import xml.etree.ElementTree as ET

import requests

from ai_client import DeepSeekClient, DeepSeekError, extract_json_object
from config import env, env_int, env_list
from db import GrowthDB
from telegram_client import TelegramAPI, TelegramError

log = logging.getLogger(__name__)

SITE_LINK = "https://Yoursanctuary"
DEFAULT_SUBREDDITS_EN = [
    "r/insomnia",
    "r/Anxiety",
    "r/nosurf",
    "r/Overthinking",
    "r/digitalminimalism",
]
DEFAULT_SUBREDDITS_RU = ["r/rusAskReddit", "r/Pikabu", "r/askKafka", "r/ru_Anime"]
DEFAULT_SUBREDDITS = DEFAULT_SUBREDDITS_EN + DEFAULT_SUBREDDITS_RU
DEFAULT_RSS_FEEDS = [
    "https://habr.com/ru/rss/hubs/health/?fl=ru",
    "https://www.psychologies.ru/rss/",
    "https://vc.ru/rss",
    "https://habr.com/ru/rss/news/?fl=ru",
]
DEFAULT_KEYWORDS_RU = [
    "не могу уснуть",
    "не могу заснуть",
    "не спится",
    "бессонниц",
    "тревог",
    "навязчив",
    "выгора",
    "устал от телефона",
    "устала от телефона",
    "перегруз",
    "мысли не дают",
    "мысли крутятся",
    "голова не выключается",
    "зависаю в телефоне",
    "прокрастинац",
    "паническ",
]
WEIGHTS_RU = {
    "не могу уснуть": 5,
    "не могу заснуть": 5,
    "не спится": 4,
    "бессонниц": 5,
    "тревог": 4,
    "навязчив": 5,
    "выгора": 4,
    "устал от телефона": 5,
    "устала от телефона": 5,
    "перегруз": 3,
    "мысли не дают": 4,
    "мысли крутятся": 4,
    "голова не выключается": 4,
    "зависаю в телефоне": 4,
    "прокрастинац": 2,
    "паническ": 4,
}
CORE_KEYWORDS_RU = {
    "не могу уснуть",
    "не могу заснуть",
    "не спится",
    "бессонниц",
    "навязчив",
    "выгора",
    "устал от телефона",
    "устала от телефона",
    "перегруз",
    "мысли не дают",
    "мысли крутятся",
    "голова не выключается",
    "зависаю в телефоне",
}
DEFAULT_KEYWORDS_EN = [
    "can't sleep",
    "can’t sleep",
    "cant sleep",
    "cannot sleep",
    "racing thoughts",
    "overstimulated",
    "doomscrolling",
    "burnout",
    "quiet space",
    "scrolling before bed",
    "mind won't stop",
    "mind won’t stop",
]
WEIGHTS_EN = {
    "can't sleep": 5,
    "can’t sleep": 5,
    "cant sleep": 5,
    "cannot sleep": 4,
    "racing thoughts": 5,
    "overstimulated": 4,
    "doomscrolling": 5,
    "burnout": 4,
    "quiet space": 3,
    "scrolling before bed": 4,
    "mind won't stop": 4,
    "mind won’t stop": 4,
}
CORE_KEYWORDS_EN = {
    "can't sleep",
    "can’t sleep",
    "cant sleep",
    "cannot sleep",
    "racing thoughts",
    "overstimulated",
    "doomscrolling",
    "burnout",
    "quiet space",
    "scrolling before bed",
    "mind won't stop",
    "mind won’t stop",
}
CRISIS_MARKERS = [
    "суицид",
    "покончить с собой",
    "не хочу жить",
    "хочу умереть",
    "самоповрежд",
    "причинить себе вред",
    "нет смысла жить",
    "suicide",
    "kill myself",
    "end my life",
    "self-harm",
    "self harm",
    "don't want to live",
    "do not want to live",
]
RADAR_SYSTEM_PROMPT = (
    "Ты — внимательный двуязычный редактор тихого пространства Yoursanctuary. "
    "Паспорт продукта: Yoursanctuary — цифровое интерактивное убежище, "
    "закрытая лента коротких атмосферных видео без слов, лайков, комментариев, "
    "счётчиков и рекламы; пространство чувствует, где человек задержал взгляд, "
    "и мягко меняет свет, звук и ритм. Дверь закрыта два часа, после сессии "
    "остаётся уникальная генеративная картина. Это не соцсеть, не трекер сна, "
    "не медитация с голосом и не курс. "
    "Оцени, уместно ли в публичной ветке мягко ответить от первого лица, и подготовь "
    "ответ. Ты не психотерапевт, не ставишь диагнозы и не обещаешь лечение. "
    "Оцени релевантность 0–10: насколько человеку с бессонницей, тревогой, "
    "навязчивыми мыслями, перегрузом, выгоранием или усталостью от телефона "
    "будет уместен тёплый человеческий комментарий. "
    "Личная история, вопрос или живое обсуждение — да; новости, обзоры и статьи "
    "СМИ без личного опыта — relevance не выше 4. "
    "summary_ru — краткое содержание ветки на русском, 1–2 предложения, независимо "
    "от языка источника. "
    "Для английской ветки comment — 4–7 предложений на естественном литературном "
    "английском, от первого лица. СТРОГО без URL, без доменов и без призывов "
    "«check my profile» или «link in bio». Название Yoursanctuary можно мягко "
    "упомянуть только если это органично поддерживает человека. "
    "Для русской ветки comment — 4–7 предложений на живом русском, от первого лица, "
    "без восклицательных знаков, эмодзи, хэштегов, URL и рекламных штампов. "
    "В обоих случаях: без токсичной мотивации, без советов «попробуй», "
    "«сделай», «надо», «просто расслабься», без слов «продуктивность», "
    "«эффективность», «осознанность», «курс», «лайфхак», без давления, "
    "без рекламных призывов и без упоминания Reddit или Telegram. "
    "Поддерживай человека через принятие усталости от шума и советов, "
    "мягко делясь существованием убежища Yoursanctuary. "
    "Если в тексте есть угроза жизни, самоповреждение или острая опасность — "
    "поставь relevance 0 и оставь comment пустым. "
    "Верни только JSON-объект с ключами relevance, summary_ru, reason, comment. "
    "Без markdown."
)


SLEEP_REPLY = (
    "Я узнаю это состояние: вечером голова вдруг решает пересмотреть всё, что не удалось "
    "закрыть за день, и чем сильнее пытаешься остановиться, тем громче становится. "
    "Мне помогает не бороться, а дать мыслям место: за полчаса до сна выписать всё "
    "крутящееся на бумагу, даже если это кажется ерундой. Потом убрать телефон из "
    "спальни и включить что-то ровное — дождь, шум прибоя, без слов. Не как волшебную "
    "таблетку, скорее как сигнал, что день закончился. Иногда для этого перехода мне "
    "хватает трёх минут на Yoursanctuary: там нет ленты, только звук и медленные "
    "кадры. И если бессонница держится неделями, лучше не оставаться с этим один на "
    "один и обсудить со специалистом — это не слабость, а забота о себе."
)

BURNOUT_REPLY = (
    "Я слышу, как много стоит за этими словами. Когда я выгорал, мне помогало не «взять "
    "себя в руки», а честно признать: я больше не могу в прежнем темпе, и это не лень. "
    "Сначала я разрешил себе делать меньше, чем привык, — без объяснений и оправданий. "
    "Потом выбрал один короткий разговор с человеком, которому доверяю, вместо того "
    "чтобы держать всё в себе. Если сил нет совсем и это длится долго, стоит поговорить "
    "со специалистом: сон, еда и ощущение смысла — не те вещи, которые нужно терпеть "
    "в одиночку. Иногда я просто включаю тихий фон на Yoursanctuary и три минуты "
    "ничего не делаю. Это не лечит, но даёт маленькую паузу, из которой проще сделать "
    "следующий шаг."
)

ANXIETY_REPLY = (
    "Тревога часто говорит очень уверенно, хотя не обязана быть права. Мне в такие "
    "моменты помогает не спорить с ней, а вернуться в тело: почувствовать опору под "
    "ногами, выдохнуть чуть длиннее вдоха, назвать вслух три предмета вокруг. Это не "
    "решает всё сразу, но возвращает меня из бесконечного прокручивания в текущую "
    "минуту. Ещё я стараюсь не проверять телефон каждые пять минут и записывать тревоги "
    "на бумагу: на листе они выглядят менее всесильными. Если это состояние держится "
    "неделями или мешает спать, пожалуйста, не оставайтесь с ним один на один — "
    "специалист здесь не роскошь, а помощь. Иногда для передышки я открываю "
    "Yoursanctuary, где нет ленты и уведомлений, и просто слушаю звук."
)

GENERIC_REPLY = (
    "Спасибо, что написали об этом. Иногда самое важное — разрешить себе признать, что "
    "сейчас тяжело, и не требовать от себя немедленного решения. Мне в похожие вечера "
    "помогает одно небольшое действие: убрать телефон подальше, приглушить свет и "
    "посидеть несколько минут в тишине, ничего не анализируя. Не как способ всё "
    "исправить, а как короткая пауза, после которой легче дышать. Если состояние не "
    "проходит, стоит поговорить с близким человеком или специалистом. Иногда я включаю "
    "тихий фон на Yoursanctuary — там нет ленты, только медленные кадры и звук."
)

EN_SLEEP_REPLY = (
    "I know this state: the room is quiet, but the mind keeps reopening the day. "
    "Sometimes trying harder to stop the thoughts only makes them louder. "
    "What helped me was giving them a place to land: a few lines in a notebook before bed, "
    "then leaving the phone in another room and putting on something even and wordless. "
    "Not a cure, just a signal that the day is allowed to end. "
    "When I need that transition, I sometimes open a small quiet space called Yoursanctuary "
    "and stay there for a few minutes. If insomnia has been going on for weeks, please do not "
    "carry it alone; talking to a doctor is care, not weakness."
)

EN_ANXIETY_REPLY = (
    "Anxiety can sound very certain, even when it is not. "
    "What helps me is not arguing with it but returning to the room: feeling my feet on the floor, "
    "making the exhale a little longer, naming three things I can see. "
    "It does not solve everything, but it brings me back from the endless loop into the present minute. "
    "I also try to write the worries down instead of checking my phone every few minutes. "
    "If this has been going on for weeks or is affecting sleep, please talk to someone you trust "
    "or a professional. I keep a small quiet place called Yoursanctuary for the moments when "
    "I need to step out of the noise without being told to relax."
)

EN_BURNOUT_REPLY = (
    "I hear how much is behind those words. When I burned out, what helped was not "
    "pushing myself harder but admitting that I could not keep the same pace. "
    "I let myself do less without explaining it to everyone, and I chose one short conversation "
    "with someone I trusted instead of carrying all of it alone. "
    "If the exhaustion has lasted a long time, a professional conversation is not an overreaction. "
    "Sometimes I open Yoursanctuary and do nothing for a few minutes; it does not fix the whole "
    "situation, but it gives me a small pause from which the next step is easier."
)

EN_GENERIC_REPLY = (
    "Thank you for saying this out loud. Sometimes the most important thing is to admit that "
    "it is heavy right now and stop demanding an immediate solution. "
    "On evenings like this, one small action helps me: put the phone out of reach, lower the light, "
    "and sit for a few minutes without analysing anything. "
    "Not as a way to fix everything, but as a short pause that makes it easier to breathe. "
    "If the feeling does not pass, please talk to someone you trust or to a professional. "
    "I sometimes spend a few quiet minutes in Yoursanctuary, where there is no feed and no noise."
)

DEMO_DISCUSSIONS = [
    {
        "source": "reddit:rusAskReddit",
        "source_label": "r/rusAskReddit · демонстрационный пример",
        "external_id": "demo-insomnia-thoughts",
        "title": "Как вы боретесь с бесконечным потоком мыслей при засыпании?",
        "url": "https://www.reddit.com/r/rusAskReddit/comments/1cr9xxr/",
        "author": "u/demo_author",
        "body": (
            "Последние недели не могу уснуть: голова начинает прокручивать разговоры, "
            "планы и старые ошибки. Чем сильнее стараюсь остановиться, тем хуже. "
            "Как вы справляетесь с этим?"
        ),
        "local_score": 10,
        "language": "ru",
    },
    {
        "source": "reddit:rusAskReddit",
        "source_label": "r/rusAskReddit · демонстрационный пример",
        "external_id": "demo-burnout-teen",
        "title": "Мне 17 и я жутко устал",
        "url": "https://www.reddit.com/r/rusAskReddit/comments/1dudwao/",
        "author": "u/demo_author",
        "body": (
            "Учусь, готовлюсь к экзаменам, дома просят помочь, а я просто не могу "
            "заставить себя что-то делать. Такое чувство, что я выгорел и всех подвожу."
        ),
        "local_score": 9,
        "language": "ru",
    },
    {
        "source": "reddit:insomnia",
        "source_label": "r/insomnia · демонстрационный пример",
        "external_id": "1y5s3ij",
        "title": (
            "I cant Sleep since one year every Night im awake All Night and i Maybe get "
            "some 2-3 Hours of Sleep in the day but thats it"
        ),
        "url": "https://www.reddit.com/r/insomnia/comments/1y5s3ij/i_cant_sleep_since_one_year_every_night_im_awake/",
        "author": "u/demo_author",
        "body": (
            "I have been awake almost every night for a year. I maybe get two or three "
            "hours during the day, and I am starting to lose my sanity. I would give "
            "anything just to sleep. How do you cope when nothing helps?"
        ),
        "local_score": 10,
        "language": "en",
    },
]


@dataclass
class FeedItem:
    fingerprint: str
    source: str
    source_label: str
    external_id: str
    title: str
    url: str
    author: str
    published_at: str
    body: str
    matched_keywords: List[str] = field(default_factory=list)
    local_score: int = 0
    language: str = "ru"
    is_demo: bool = False

    def as_db_mapping(self) -> Dict[str, Any]:
        return {
            "fingerprint": self.fingerprint,
            "source": self.source,
            "source_label": self.source_label,
            "external_id": self.external_id,
            "title": self.title,
            "url": self.url,
            "author": self.author,
            "published_at": self.published_at,
            "excerpt": self.body[:1200],
            "matched_keywords": self.matched_keywords,
            "local_score": self.local_score,
        }


def _strip_html(value: str) -> str:
    if not value:
        return ""
    value = re.sub(r"(?is)<(script|style).*?>.*?</\1>", " ", value)
    value = re.sub(r"(?s)<[^>]+>", " ", value)
    value = html.unescape(value)
    value = re.sub(r"\s+", " ", value)
    return value.strip()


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
        "]"
    )
    return pattern.sub("", text)


def _looks_russian(text: str) -> bool:
    letters = re.findall(r"[A-Za-zА-Яа-яЁё]", text)
    if not letters:
        return False
    cyrillic = len(re.findall(r"[А-Яа-яЁё]", text))
    return cyrillic / max(1, len(letters)) >= 0.35


def _looks_english(text: str) -> bool:
    letters = re.findall(r"[A-Za-zА-Яа-яЁё]", text)
    if not letters:
        return False
    latin = len(re.findall(r"[A-Za-z]", text))
    cyrillic = len(re.findall(r"[А-Яа-яЁё]", text))
    return latin / max(1, len(letters)) >= 0.65 and cyrillic <= 2


def _parse_datetime(raw: Any) -> Optional[datetime]:
    if raw is None or raw == "":
        return None
    if isinstance(raw, (int, float)):
        try:
            return datetime.fromtimestamp(float(raw), tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    value = str(raw).strip()
    if not value:
        return None
    if value.isdigit():
        return _parse_datetime(int(value))
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except ValueError:
        pass
    try:
        parsed = parsedate_to_datetime(value)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except (TypeError, ValueError):
        return None


def _normalize_url(url: str) -> str:
    return re.sub(r"[?#].*$", "", (url or "").strip())


def make_fingerprint(source: str, external_id: str, url: str) -> str:
    key = f"{source}|{external_id or _normalize_url(url)}"
    return hashlib.sha1(key.encode("utf-8")).hexdigest()


class RadarWorker:
    def __init__(
        self,
        db: GrowthDB,
        *,
        telegram: Optional[TelegramAPI] = None,
        deepseek: Optional[DeepSeekClient] = None,
        dry_run: bool = False,
    ):
        self.db = db
        self.telegram = telegram
        self.deepseek = deepseek or DeepSeekClient()
        self.dry_run = dry_run
        self.subreddits_en = env_list(
            "REDDIT_SUBREDDITS_EN", DEFAULT_SUBREDDITS_EN
        )
        self.subreddits_ru = env_list(
            "REDDIT_SUBREDDITS_RU", DEFAULT_SUBREDDITS_RU
        )
        self.subreddits = list(dict.fromkeys(self.subreddits_en + self.subreddits_ru))
        self.rss_feeds = env_list("RADAR_RSS_FEEDS", DEFAULT_RSS_FEEDS)
        self.keywords_en = env_list("RADAR_KEYWORDS_EN", DEFAULT_KEYWORDS_EN)
        self.keywords_ru = env_list("RADAR_KEYWORDS_RU", DEFAULT_KEYWORDS_RU)
        self.weights_en = dict(WEIGHTS_EN)
        self.weights_ru = dict(WEIGHTS_RU)
        self.max_cards = max(1, env_int("RADAR_MAX_CARDS", 4))
        self.max_per_language = max(1, env_int("RADAR_MAX_PER_LANGUAGE", 2))
        self.max_age_hours = env_int("RADAR_MAX_AGE_HOURS", 96)
        self.max_candidates = env_int("RADAR_MAX_CANDIDATES", 16)
        self.proxy_url = env("PROXY_URL")
        self.proxies = (
            {"http": self.proxy_url, "https": self.proxy_url}
            if self.proxy_url
            else None
        )
        self.reddit_client_id = env("REDDIT_CLIENT_ID")
        self.reddit_client_secret = env("REDDIT_CLIENT_SECRET")
        self._praw_client = None
        self._praw_lock = threading.Lock()
        self._arctic_sem = threading.Semaphore(2)
        self.headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/131.0 Safari/537.36 YoursanctuaryRadar/1.0"
            ),
            "Accept": "application/json, application/atom+xml, application/rss+xml, "
            "text/xml;q=0.9, */*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9,ru-RU;q=0.9",
        }
        self._scan_lock = threading.Lock()
        self.last_errors: List[str] = []

    # ------------------------------------------------------------------
    # Сбор источников
    # ------------------------------------------------------------------
    def _get(self, url: str, *, params: Optional[Dict[str, Any]] = None, timeout: int = 15) -> requests.Response:
        response = requests.get(
            url,
            params=params,
            headers=self.headers,
            timeout=(8, timeout),
            allow_redirects=True,
            proxies=self.proxies,
        )
        response.raise_for_status()
        return response

    def _score_text(
        self,
        title: str,
        body: str,
        language: str = "ru",
    ) -> Tuple[int, List[str]]:
        haystack = f"{title}\n{body}".lower()
        keywords = self.keywords_en if language == "en" else self.keywords_ru
        weights = self.weights_en if language == "en" else self.weights_ru
        matched: List[str] = []
        total = 0
        for phrase in keywords:
            if phrase.lower() in haystack:
                matched.append(phrase)
                total += weights.get(phrase.lower(), 4)
        if matched and any(word in title.lower() for word in matched):
            total += 1
        return min(10, total), matched

    def _make_item(
        self,
        *,
        source: str,
        source_label: str,
        external_id: str,
        title: str,
        url: str,
        author: str,
        published_raw: Any,
        body: str,
        language: str = "ru",
    ) -> Optional[FeedItem]:
        title = _strip_html(title or "").strip()
        body = _strip_html(body or "").strip()
        url = (url or "").strip()
        if not title or not url:
            return None
        combined = f"{title}\n{body}"
        lower = combined.lower()
        if any(marker in lower for marker in CRISIS_MARKERS):
            log.info("Пропуск потенциально кризисной темы: %s", title[:80])
            return None
        if language == "en":
            if not _looks_english(combined):
                return None
        elif not _looks_russian(combined):
            return None
        score, matched = self._score_text(title, body, language=language)
        if score <= 0:
            return None
        # RSS-ленты часто дают новости и общие статьи. Для них нужен
        # содержательный «сонный» или перегрузочный маркер, а не просто
        # слово «тревога» в заголовке новости.
        if (
            language == "ru"
            and source.startswith("rss:")
            and not any(word in CORE_KEYWORDS_RU for word in matched)
        ):
            return None
        published = _parse_datetime(published_raw)
        if published is None:
            published = datetime.now(timezone.utc)
        if published < datetime.now(timezone.utc) - timedelta(hours=self.max_age_hours):
            return None
        if published > datetime.now(timezone.utc) + timedelta(hours=6):
            published = datetime.now(timezone.utc)
        return FeedItem(
            fingerprint=make_fingerprint(source, external_id, url),
            source=source,
            source_label=source_label,
            external_id=external_id,
            title=title[:300],
            url=url,
            author=(author or "").strip()[:100],
            published_at=published.isoformat(timespec="seconds"),
            body=body[:3500],
            matched_keywords=matched,
            local_score=score,
            language=language,
        )

    def _praw_client_or_none(self):
        if not self.reddit_client_id or not self.reddit_client_secret:
            return None
        with self._praw_lock:
            if self._praw_client is not None:
                return self._praw_client
            try:
                import praw
            except ImportError:
                log.warning("PRAW не установлен, Reddit читаю через публичные источники")
                return None
            try:
                session = requests.Session()
                if self.proxies:
                    session.proxies.update(self.proxies)
                kwargs: Dict[str, Any] = {"timeout": 30}
                if self.proxies:
                    kwargs["session"] = session
                client = praw.Reddit(
                    client_id=self.reddit_client_id,
                    client_secret=self.reddit_client_secret,
                    user_agent=(
                        "script:yoursanctuary-growth-radar:1.0 "
                        f"(by /u/{env('REDDIT_USERNAME', 'yoursanctuary')})"
                    ),
                    requestor_kwargs=kwargs,
                    check_for_async=False,
                )
                client.read_only = True
                self._praw_client = client
                return client
            except Exception as exc:
                log.warning("PRAW-клиент не создан: %s", str(exc)[:200])
                return None

    def _make_reddit_item(
        self,
        *,
        sub: str,
        language: str,
        source_id: str,
        title: str,
        body: str,
        permalink: str,
        author: str,
        created: Any,
    ) -> Optional[FeedItem]:
        url = (
            f"https://www.reddit.com{permalink}"
            if permalink.startswith("/")
            else permalink
        )
        return self._make_item(
            source=f"reddit:{sub.lower()}",
            source_label=f"r/{sub}",
            external_id=source_id,
            title=title,
            url=url,
            author=author,
            published_raw=created,
            body=body,
            language=language,
        )

    def _fetch_reddit_praw(self, sub: str, language: str) -> List[FeedItem]:
        client = self._praw_client_or_none()
        if client is None:
            return []
        try:
            with self._praw_lock:
                submissions = list(client.subreddit(sub).new(limit=50))
        except Exception as exc:
            log.info("PRAW r/%s недоступен: %s", sub, str(exc)[:180])
            return []
        items: List[FeedItem] = []
        for submission in submissions:
            if getattr(submission, "stickied", False) or getattr(submission, "over_18", False):
                continue
            author_obj = getattr(submission, "author", None)
            author = getattr(author_obj, "name", "") if author_obj else ""
            item = self._make_reddit_item(
                sub=sub,
                language=language,
                source_id=str(getattr(submission, "name", "") or getattr(submission, "id", "")),
                title=str(getattr(submission, "title", "") or ""),
                body=str(getattr(submission, "selftext", "") or ""),
                permalink=str(getattr(submission, "permalink", "") or ""),
                author=str(author),
                created=getattr(submission, "created_utc", None),
            )
            if item:
                items.append(item)
        return items

    def _fetch_reddit_arctic(self, sub: str, language: str) -> List[FeedItem]:
        posts: List[Dict[str, Any]] = []
        last_error = ""
        for attempt in range(3):
            try:
                with self._arctic_sem:
                    response = self._get(
                        "https://arctic-shift.photon-reddit.com/api/posts/search",
                        params={"subreddit": sub, "limit": 20, "sort": "desc"},
                        timeout=40,
                    )
                payload = response.json()
                posts = payload.get("data", []) if isinstance(payload, dict) else []
                if posts:
                    break
                last_error = "пустая выдача"
            except (requests.RequestException, ValueError, TypeError) as exc:
                last_error = str(exc)[:180]
                time.sleep(3 + attempt * 3)
        if not posts:
            log.info("Arctic Shift r/%s недоступен: %s", sub, last_error[:160])
            return []
        items: List[FeedItem] = []
        for raw in posts[:60]:
            if not isinstance(raw, dict):
                continue
            item = self._make_reddit_item(
                sub=sub,
                language=language,
                source_id=str(raw.get("id") or raw.get("name") or ""),
                title=str(raw.get("title") or ""),
                body=str(raw.get("selftext") or ""),
                permalink=str(raw.get("permalink") or ""),
                author=str(raw.get("author") or ""),
                created=raw.get("created_utc"),
            )
            if item:
                items.append(item)
        return items

    def _fetch_reddit_json(self, sub: str, language: str) -> List[FeedItem]:
        try:
            response = self._get(
                f"https://www.reddit.com/r/{sub}/new.json",
                params={"limit": 100, "raw_json": 1},
                timeout=20,
            )
            if "json" not in (response.headers.get("Content-Type") or "").lower():
                return []
            payload = response.json()
            children = payload.get("data", {}).get("children", [])
        except (requests.RequestException, ValueError, TypeError) as exc:
            log.info("Reddit JSON r/%s недоступен: %s", sub, str(exc)[:160])
            return []
        items: List[FeedItem] = []
        for child in children:
            raw = child.get("data", {}) if isinstance(child, dict) else {}
            if not isinstance(raw, dict) or raw.get("stickied") or raw.get("over_18"):
                continue
            item = self._make_reddit_item(
                sub=sub,
                language=language,
                source_id=str(raw.get("name") or raw.get("id") or ""),
                title=str(raw.get("title") or ""),
                body=str(raw.get("selftext") or ""),
                permalink=str(raw.get("permalink") or ""),
                author=str(raw.get("author") or ""),
                created=raw.get("created_utc"),
            )
            if item:
                items.append(item)
        return items

    def _fetch_reddit_rss(self, sub: str, language: str) -> List[FeedItem]:
        try:
            response = self._get(
                f"https://www.reddit.com/r/{sub}/new/.rss",
                timeout=20,
            )
            root = ET.fromstring(response.content)
        except (requests.RequestException, ET.ParseError) as exc:
            log.info("Reddit RSS r/%s недоступен: %s", sub, str(exc)[:160])
            return []
        items: List[FeedItem] = []
        for entry in root.iter():
            local = entry.tag.rsplit("}", 1)[-1].lower()
            if local not in {"item", "entry"}:
                continue
            title = self._child_text(entry, ["title"])
            link = self._child_link(entry)
            body = self._child_text(entry, ["content", "summary"])
            author = self._child_text(entry, ["creator", "author", "name"])
            published = self._child_text(entry, ["published", "updated", "pubdate"])
            guid = self._child_text(entry, ["guid", "id"])
            if not link and guid.startswith("http"):
                link = guid
            permalink = urlparse(link).path if link else ""
            item = self._make_reddit_item(
                sub=sub,
                language=language,
                source_id=guid or link,
                title=title,
                body=body,
                permalink=permalink,
                author=author,
                created=published,
            )
            if item:
                items.append(item)
        return items

    def _fetch_reddit(self, subreddit: str, language: str = "en") -> List[FeedItem]:
        sub = subreddit.strip()
        if sub.lower().startswith("r/"):
            sub = sub[2:]
        sub = sub.strip("/")
        if not sub:
            return []
        strategies = [
            ("praw", self._fetch_reddit_praw),
            ("arctic", self._fetch_reddit_arctic),
            ("json", self._fetch_reddit_json),
            ("rss", self._fetch_reddit_rss),
        ]
        for name, fetcher in strategies:
            try:
                items = fetcher(sub, language)
            except Exception as exc:
                log.info("Reddit %s r/%s: %s", name, sub, str(exc)[:160])
                continue
            if items:
                log.info("Reddit r/%s: %s совпадений через %s", sub, len(items), name)
                return items
        self.last_errors.append(f"r/{sub}: нет доступных совпадений")
        return []

    @staticmethod
    def _child_text(element: ET.Element, names: Sequence[str]) -> str:
        for child in list(element):
            local = child.tag.rsplit("}", 1)[-1].lower()
            if local in names and (child.text or "").strip():
                return child.text or ""
        return ""

    @staticmethod
    def _child_link(element: ET.Element) -> str:
        for child in list(element):
            local = child.tag.rsplit("}", 1)[-1].lower()
            if local == "link":
                href = child.attrib.get("href")
                if href:
                    return href.strip()
                if (child.text or "").strip():
                    return (child.text or "").strip()
        return ""

    @staticmethod
    def _feed_label(feed_url: str, feed_title: str) -> str:
        host = urlparse(feed_url).netloc.lower()
        title = feed_title.strip()
        if "habr.com" in host:
            if "Здоровье" in title or "/health/" in feed_url:
                return "Habr · Здоровье"
            return "Habr"
        if "psychologies.ru" in host:
            return "Psychologies"
        if "vc.ru" in host:
            return "vc.ru"
        return title[:90] or host

    def _fetch_rss(self, feed_url: str, language: str = "ru") -> List[FeedItem]:
        try:
            response = self._get(feed_url, timeout=18)
        except requests.RequestException as exc:
            self.last_errors.append(f"RSS {urlparse(feed_url).netloc}: {str(exc)[:180]}")
            return []
        try:
            root = ET.fromstring(response.content)
        except ET.ParseError as exc:
            self.last_errors.append(f"RSS {urlparse(feed_url).netloc}: XML {exc}")
            return []
        channel = root.find(".//channel")
        feed_title = ""
        if channel is not None:
            feed_title = _strip_html(self._child_text(channel, ["title"]))
        feed_title = feed_title or urlparse(feed_url).netloc
        source_label = self._feed_label(feed_url, feed_title)
        entries: List[ET.Element] = []
        for element in root.iter():
            local = element.tag.rsplit("}", 1)[-1].lower()
            if local in {"item", "entry"}:
                entries.append(element)
        items: List[FeedItem] = []
        for entry in entries[:80]:
            title = self._child_text(entry, ["title"])
            link = self._child_link(entry)
            body = self._child_text(entry, ["description", "summary", "content", "encoded"])
            author = self._child_text(entry, ["creator", "author", "name"])
            published = self._child_text(
                entry, ["pubdate", "published", "updated", "date", "created"]
            )
            guid = self._child_text(entry, ["guid", "id"])
            if not link and guid.startswith("http"):
                link = guid
            item = self._make_item(
                source=f"rss:{urlparse(feed_url).netloc}",
                source_label=source_label,
                external_id=guid or link,
                title=title,
                url=link,
                author=author,
                published_raw=published,
                body=body,
                language=language,
            )
            if item:
                items.append(item)
        return items

    def gather_candidates(self) -> List[FeedItem]:
        self.last_errors = []
        jobs: List[Tuple[str, str, str]] = []
        for sub in self.subreddits_en:
            jobs.append(("reddit", sub, "en"))
        for sub in self.subreddits_ru:
            jobs.append(("reddit", sub, "ru"))
        for feed in self.rss_feeds:
            jobs.append(("rss", feed, "ru"))
        if not jobs:
            return []
        items: List[FeedItem] = []
        with ThreadPoolExecutor(max_workers=min(10, len(jobs))) as pool:
            futures = {}
            for kind, value, language in jobs:
                if kind == "reddit":
                    clean_sub = value[2:] if value.lower().startswith("r/") else value
                    futures[pool.submit(self._fetch_reddit, value, language)] = (
                        f"r/{clean_sub}"
                    )
                else:
                    futures[pool.submit(self._fetch_rss, value, language)] = value
            for future in as_completed(futures):
                label = futures[future]
                try:
                    found = future.result()
                except Exception as exc:
                    self.last_errors.append(f"{label}: {str(exc)[:180]}")
                    continue
                if found:
                    log.info("Источник %s: %s совпадений", label, len(found))
                    items.extend(found)
        # Дедупликация и приоритет: сначала более точные совпадения, потом свежесть.
        unique: Dict[str, FeedItem] = {}
        for item in items:
            existing = unique.get(item.fingerprint)
            if existing is None or item.local_score > existing.local_score:
                unique[item.fingerprint] = item
        result = sorted(
            unique.values(),
            key=lambda item: (item.local_score, item.published_at),
            reverse=True,
        )
        return result

    # ------------------------------------------------------------------
    # Оценка и ответ
    # ------------------------------------------------------------------
    def _local_reply(self, item: FeedItem) -> str:
        haystack = f"{item.title} {item.body}".lower()
        if item.language == "en":
            if any(word in haystack for word in ["sleep", "insomnia", "awake", "wake"]):
                return EN_SLEEP_REPLY
            if any(word in haystack for word in ["burnout", "exhaust", "tired", "overwhelm"]):
                return EN_BURNOUT_REPLY
            if any(word in haystack for word in ["anxiety", "anxious", "racing", "thought", "overstim"]):
                return EN_ANXIETY_REPLY
            return EN_GENERIC_REPLY
        if any(word in haystack for word in ["бессон", "уснуть", "заснуть", "не спит"]):
            return SLEEP_REPLY
        if any(word in haystack for word in ["выгор", "устал", "нет сил", "перегруз"]):
            return BURNOUT_REPLY
        if any(word in haystack for word in ["тревог", "навязчив", "паник", "мысли"]):
            return ANXIETY_REPLY
        return GENERIC_REPLY

    def _local_reason(self, item: FeedItem) -> str:
        if item.matched_keywords:
            words = ", ".join(item.matched_keywords[:4])
            return f"В ветке есть темы, близкие к тихому пространству: {words}."
        return "Тон и тема ветки допускают бережный человеческий ответ."

    def _local_summary(self, item: FeedItem) -> str:
        if item.language == "en":
            return (
                f"Англоязычная ветка {item.source_label}: "
                f"{item.title[:220]}"
            )
        return item.title[:260]

    def _sanitize_summary(self, summary: str, item: FeedItem) -> str:
        text = (summary or "").strip()
        text = _strip_emojis(text)
        text = text.replace("!", ".").replace("！", ".")
        text = re.sub(r"https?://\S+", "", text)
        text = re.sub(r"\s+", " ", text).strip().strip('"').strip("«»")
        if len(re.findall(r"[А-Яа-яЁё]", text)) < 4:
            return self._local_summary(item)
        return text[:360]

    def _sanitize_comment(self, comment: str, item: FeedItem) -> str:
        text = (comment or "").strip()
        text = re.sub(
            r"(?im)^\s*(?:комментарий|ответ|текст|comment|reply)\s*:\s*", "", text
        )
        text = text.replace("**", "").replace("__", "")
        text = _strip_emojis(text)
        text = text.replace("!", ".").replace("！", ".")
        text = re.sub(r"#[\wА-Яа-яЁё-]+", "", text)
        text = re.sub(r"https?://\S+", "", text)
        text = re.sub(
            r"\b(?:www\.)?yoursanctuary\.(?:ru|com)\b",
            "Yoursanctuary",
            text,
            flags=re.IGNORECASE,
        )
        text = re.sub(
            r"(?i)\b(check (?:out )?my profile|link in bio|dm me|follow me)\b",
            "",
            text,
        )
        text = re.sub(r"\s+", " ", text).strip().strip('"').strip("«»")
        if len(text) > 1200:
            cut = text[:1200]
            dot = cut.rfind(".")
            text = (cut[: dot + 1] if dot > 700 else cut.rsplit(" ", 1)[0]) + "…"
        if item.language == "en":
            if not _looks_english(text):
                return ""
        elif not _looks_russian(text):
            return ""
        return text

    def _evaluate(self, item: FeedItem, *, force_local: bool = False) -> Dict[str, Any]:
        if not self.deepseek.available or force_local:
            if not self.dry_run and not force_local:
                raise DeepSeekError("DEEPSEEK_API_KEY не задан")
            relevance = 9 if item.is_demo else 6
            return {
                "relevance": relevance,
                "summary_ru": self._local_summary(item),
                "reason": self._local_reason(item),
                "comment": self._local_reply(item),
            }

        language_label = "английский" if item.language == "en" else "русский"
        user_prompt = (
            f"Язык ветки: {language_label}\n"
            f"Источник: {item.source_label}\n"
            f"Заголовок: {item.title}\n"
            f"Текст: {item.body[:2400]}\n\n"
            "Оцени уместность и напиши ответ по правилам. "
            "Верни только JSON: relevance, summary_ru, reason, comment."
        )
        raw = self.deepseek.chat(
            RADAR_SYSTEM_PROMPT,
            user_prompt,
            temperature=0.8,
            max_tokens=950,
        )
        data = extract_json_object(raw)
        relevance_raw = data.get("relevance", data.get("score", 0))
        match = re.search(r"\d+", str(relevance_raw))
        relevance = min(10, max(0, int(match.group(0)))) if match else 0
        reason = _strip_emojis(str(data.get("reason") or "")).strip()
        reason = reason.replace("!", ".")[:400]
        summary = self._sanitize_summary(
            str(data.get("summary_ru") or ""),
            item,
        )
        comment = self._sanitize_comment(str(data.get("comment") or ""), item)
        if relevance >= 7 and not comment:
            if self.dry_run:
                comment = self._local_reply(item)
            else:
                raise DeepSeekError("DeepSeek не вернул пригодный комментарий")
        if not reason:
            reason = self._local_reason(item)
        return {
            "relevance": relevance,
            "summary_ru": summary,
            "reason": reason,
            "comment": comment,
        }

    def _demo_item(self, raw: Dict[str, Any]) -> FeedItem:
        now = datetime.now(timezone.utc)
        body = str(raw.get("body") or "")
        title = str(raw.get("title") or "")
        language = str(raw.get("language") or "ru")
        score, matched = self._score_text(title, body, language=language)
        return FeedItem(
            fingerprint=make_fingerprint(
                str(raw["source"]), str(raw["external_id"]), str(raw["url"])
            ),
            source=str(raw["source"]),
            source_label=str(raw["source_label"]),
            external_id=str(raw["external_id"]),
            title=title,
            url=str(raw["url"]),
            author=str(raw.get("author") or ""),
            published_at=(now - timedelta(hours=2)).isoformat(timespec="seconds"),
            body=body,
            matched_keywords=matched,
            local_score=score or int(raw.get("local_score") or 8),
            language=language,
            is_demo=True,
        )

    def preview_discussions(
        self,
        count: int = 2,
        prefer_english: bool = False,
    ) -> List[Dict[str, Any]]:
        items = self.gather_candidates()
        if prefer_english:
            items = sorted(
                items,
                key=lambda item: (
                    0 if item.language == "en" else 1,
                    -item.local_score,
                    item.published_at,
                ),
            )
        results: List[Dict[str, Any]] = []
        seen: set[str] = set()
        for item in items[: self.max_candidates]:
            if len(results) >= count:
                break
            if item.fingerprint in seen:
                continue
            seen.add(item.fingerprint)
            try:
                evaluation = self._evaluate(item)
            except Exception as exc:
                log.warning("Не удалось оценить ветку «%s»: %s", item.title[:60], exc)
                continue
            if int(evaluation["relevance"]) < 7:
                continue
            results.append(self._result(item, evaluation))

        if len(results) < count:
            demos = list(DEMO_DISCUSSIONS)
            if prefer_english:
                demos = sorted(
                    demos,
                    key=lambda raw: 0 if raw.get("language") == "en" else 1,
                )
            for raw in demos:
                if len(results) >= count:
                    break
                item = self._demo_item(raw)
                if item.fingerprint in seen:
                    continue
                try:
                    evaluation = self._evaluate(item)
                except Exception:
                    evaluation = self._evaluate(item, force_local=True)
                results.append(self._result(item, evaluation))
        return results

    def _result(self, item: FeedItem, evaluation: Dict[str, Any]) -> Dict[str, Any]:
        relevance = int(evaluation["relevance"])
        summary = str(evaluation.get("summary_ru") or self._local_summary(item))
        reason = str(evaluation["reason"])
        comment = str(evaluation["comment"])
        return {
            "item": item,
            "relevance": relevance,
            "summary_ru": summary,
            "reason": reason,
            "comment": comment,
            "card": format_admin_card(item, relevance, summary, reason, comment),
        }

    # ------------------------------------------------------------------
    # Рабочий проход
    # ------------------------------------------------------------------
    def scan(self) -> Dict[str, int]:
        if not self.deepseek.available and not self.dry_run:
            log.error("Радар не может работать без DEEPSEEK_API_KEY")
            return {"found": 0, "sent": 0, "skipped": 0}
        if not self._scan_lock.acquire(blocking=False):
            log.info("Радар уже выполняется, пропускаю параллельный запуск")
            return {"found": 0, "sent": 0, "skipped": 0}
        try:
            items = self.gather_candidates()
            log.info(
                "Радар: кандидатов %s, ошибок источников %s",
                len(items),
                len(self.last_errors),
            )
            sent = 0
            skipped = 0
            sent_by_language = {"en": 0, "ru": 0}
            for item in items[: self.max_candidates]:
                if sent >= self.max_cards:
                    break
                if sent_by_language.get(item.language, 0) >= self.max_per_language:
                    continue
                previous = self.db.discussion_status(item.fingerprint)
                if previous in {"sent", "skipped"}:
                    continue
                try:
                    evaluation = self._evaluate(item)
                except Exception as exc:
                    log.error("Оценка ветки «%s» не удалась: %s", item.title[:60], exc)
                    self.db.save_discussion(
                        item.as_db_mapping(),
                        status="failed",
                        error=str(exc)[:800],
                    )
                    continue
                relevance = int(evaluation["relevance"])
                summary = str(evaluation.get("summary_ru") or self._local_summary(item))
                reason = str(evaluation["reason"])
                comment = str(evaluation["comment"])
                if relevance < 7 or not comment:
                    self.db.save_discussion(
                        item.as_db_mapping(),
                        status="skipped",
                        relevance=relevance,
                        reason=reason,
                        draft=comment,
                    )
                    skipped += 1
                    continue
                self.db.save_discussion(
                    item.as_db_mapping(),
                    status="ready",
                    relevance=relevance,
                    reason=reason,
                    draft=comment,
                )
                if not self.telegram:
                    raise RuntimeError("Telegram не настроен")
                card = format_admin_card(item, relevance, summary, reason, comment)
                try:
                    message = self.telegram.send_message(
                        self.telegram.admin_chat_id,
                        card,
                        parse_mode="HTML",
                    )
                except TelegramError as exc:
                    self.db.mark_discussion_failed(item.fingerprint, str(exc))
                    log.error("Не удалось отправить карточку админу: %s", exc)
                    continue
                self.db.mark_discussion_sent(item.fingerprint, message.get("message_id"))
                sent += 1
                sent_by_language[item.language] = sent_by_language.get(item.language, 0) + 1
                log.info(
                    "Карточка отправлена: [%s] %s (%s/10)",
                    item.language,
                    item.title[:80],
                    relevance,
                )
            return {
                "found": len(items),
                "sent": sent,
                "skipped": skipped,
                "sent_en": sent_by_language.get("en", 0),
                "sent_ru": sent_by_language.get("ru", 0),
            }
        finally:
            self._scan_lock.release()


def format_admin_card(
    item: FeedItem,
    relevance: int,
    summary_ru: str,
    reason: str,
    comment: str,
) -> str:
    flag = "🇬🇧" if item.language == "en" else "🇷🇺"
    source = (
        f"Reddit {item.source_label}"
        if item.source.startswith("reddit:")
        else item.source_label
    )
    note = ""
    if item.is_demo:
        note = "\n<i>Демонстрационный пример: живой источник был недоступен.</i>\n"
    safe_flag = html.escape(flag)
    safe_source = html.escape(source)
    safe_summary = html.escape(summary_ru.strip())
    safe_title = html.escape(item.title)
    safe_url = html.escape(item.url)
    safe_reason = html.escape(reason)
    safe_comment = html.escape(comment)
    return (
        f"<b>{safe_flag} {safe_source}</b> | <b>Оценка {relevance}/10</b>{note}\n"
        f"<b>О чём:</b> {safe_summary}\n"
        f"<b>Заголовок:</b> {safe_title}\n\n"
        f"<b>Ссылка:</b> {safe_url}\n"
        f"<b>Почему подходит:</b> {safe_reason}\n\n"
        f"<b>Готовый ответ — скопируйте целиком:</b>\n"
        f"<pre>{safe_comment}</pre>"
    )


def format_console_card(result: Dict[str, Any]) -> str:
    item: FeedItem = result["item"]
    flag = "🇬🇧" if item.language == "en" else "🇷🇺"
    source = (
        f"Reddit {item.source_label}"
        if item.source.startswith("reddit:")
        else item.source_label
    )
    demo = " · ДЕМО-ПРИМЕР" if item.is_demo else ""
    return (
        f"\n{'-' * 68}\n"
        f"{flag} {source} | Оценка {result['relevance']}/10{demo}\n"
        f"{'-' * 68}\n"
        f"О чём: {result.get('summary_ru', item.title)}\n"
        f"Заголовок: {item.title}\n"
        f"Ссылка: {item.url}\n"
        f"Почему подходит: {result['reason']}\n"
        f"\nГотовый ответ для копирования:\n"
        f"{result['comment']}\n"
    )
