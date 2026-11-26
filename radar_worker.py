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

SITE_LINK = "https://yoursanctuary.ru"
DEFAULT_SUBREDDITS = ["r/rusAskReddit", "r/Pikabu", "r/askKafka", "r/ru_Anime"]
DEFAULT_RSS_FEEDS = [
    "https://www.psychologies.ru/rss/",
    "https://habr.com/ru/rss/news/?fl=ru",
    "https://vc.ru/rss",
]
DEFAULT_KEYWORDS = [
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
WEIGHTS = {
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
CORE_KEYWORDS = {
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
CRISIS_MARKERS = [
    "суицид",
    "покончить с собой",
    "не хочу жить",
    "хочу умереть",
    "самоповрежд",
    "причинить себе вред",
    "нет смысла жить",
]
REDDIT_QUERY = (
    '"не могу уснуть" OR бессонница OR тревога OR "навязчивые мысли" '
    'OR выгорание OR "устал от телефона" OR перегруз'
)

RADAR_SYSTEM_PROMPT = (
    "Ты — внимательный русскоязычный собеседник. Твоя задача — оценить, уместно ли "
    "в конкретной публичной ветке мягко ответить от первого лица, и подготовить "
    "такой ответ. Ты не психотерапевт, не ставишь диагнозы и не обещаешь лечение. "
    "Оцени релевантность от 0 до 10: насколько человеку, который пишет о бессоннице, "
    "тревоге, навязчивых мыслях, выгорании или перегрузе, будет уместен тёплый "
    "человеческий комментарий с очень мягким упоминанием тихого пространства "
    "yoursanctuary.ru. Упоминание сайта не обязательно и допустимо не более одного "
    "раза, только если оно действительно к месту. "
    "Это должна быть личная история, вопрос или живое обсуждение. Новости, обзоры, "
    "статьи СМИ, подборки и материалы без личного опыта считай неподходящими: "
    "для них relevance не выше 4. "
    "Комментарий: 4–7 предложений, живой русский язык, от первого лица, без давления, "
    "без рекламных штампов, без восклицательных знаков, эмодзи и хэштегов, без "
    "токсичной мотивации и без советов «просто расслабься». "
    "Если в тексте есть угроза жизни, самоповреждение или острая опасность — поставь "
    "relevance 0 и оставь comment пустым. "
    "Верни только JSON-объект с ключами relevance, reason, comment. Без markdown."
)

SLEEP_REPLY = (
    "Я узнаю это состояние: вечером голова вдруг решает пересмотреть всё, что не удалось "
    "закрыть за день, и чем сильнее пытаешься остановиться, тем громче становится. "
    "Мне помогает не бороться, а дать мыслям место: за полчаса до сна выписать всё "
    "крутящееся на бумагу, даже если это кажется ерундой. Потом убрать телефон из "
    "спальни и включить что-то ровное — дождь, шум прибоя, без слов. Не как волшебную "
    "таблетку, скорее как сигнал, что день закончился. Иногда для этого перехода мне "
    "хватает трёх минут на yoursanctuary.ru: там нет ленты, только звук и медленные "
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
    "в одиночку. Иногда я просто включаю тихий фон на yoursanctuary.ru и три минуты "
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
    "yoursanctuary.ru, где нет ленты и уведомлений, и просто слушаю звук."
)

GENERIC_REPLY = (
    "Спасибо, что написали об этом. Иногда самое важное — разрешить себе признать, что "
    "сейчас тяжело, и не требовать от себя немедленного решения. Мне в похожие вечера "
    "помогает одно небольшое действие: убрать телефон подальше, приглушить свет и "
    "посидеть несколько минут в тишине, ничего не анализируя. Не как способ всё "
    "исправить, а как короткая пауза, после которой легче дышать. Если состояние не "
    "проходит, стоит поговорить с близким человеком или специалистом. Иногда я включаю "
    "тихий фон на yoursanctuary.ru — там нет ленты, только медленные кадры и звук."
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
        self.subreddits = env_list("REDDIT_SUBREDDITS", DEFAULT_SUBREDDITS)
        self.rss_feeds = env_list("RADAR_RSS_FEEDS", DEFAULT_RSS_FEEDS)
        self.keywords = env_list("RADAR_KEYWORDS", DEFAULT_KEYWORDS)
        self.max_cards = env_int("RADAR_MAX_CARDS", 4)
        self.max_age_hours = env_int("RADAR_MAX_AGE_HOURS", 96)
        self.max_candidates = env_int("RADAR_MAX_CANDIDATES", 10)
        self.headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/131.0 Safari/537.36 YoursanctuaryRadar/1.0"
            ),
            "Accept": "application/json, application/atom+xml, application/rss+xml, "
            "text/xml;q=0.9, */*;q=0.8",
            "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.6",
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
        )
        response.raise_for_status()
        return response

    def _score_text(self, title: str, body: str) -> Tuple[int, List[str]]:
        haystack = f"{title}\n{body}".lower()
        matched: List[str] = []
        total = 0
        for phrase in self.keywords:
            if phrase.lower() in haystack:
                matched.append(phrase)
                total += WEIGHTS.get(phrase.lower(), 4)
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
        if not _looks_russian(combined):
            return None
        score, matched = self._score_text(title, body)
        if score <= 0:
            return None
        # RSS-ленты часто дают новости и общие статьи. Для них нужен
        # содержательный «сонный» или перегрузочный маркер, а не просто
        # слово «тревога» в заголовке новости.
        if source.startswith("rss:") and not any(
            word in CORE_KEYWORDS for word in matched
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
        )

    def _fetch_reddit(self, subreddit: str) -> List[FeedItem]:
        sub = subreddit.strip()
        if sub.lower().startswith("r/"):
            sub = sub[2:]
        sub = sub.strip("/")
        if not sub:
            return []
        source = f"reddit:{sub}"
        label = f"r/{sub}"
        endpoints = [
            (
                f"https://www.reddit.com/r/{sub}/search.json",
                {
                    "q": REDDIT_QUERY,
                    "restrict_sr": "1",
                    "sort": "new",
                    "t": "week",
                    "limit": 50,
                    "raw_json": 1,
                },
            ),
            (
                f"https://www.reddit.com/r/{sub}/new.json",
                {"limit": 100, "raw_json": 1},
            ),
        ]
        last_error = ""
        for url, params in endpoints:
            try:
                response = self._get(url, params=params, timeout=18)
                if "json" not in (response.headers.get("Content-Type") or "").lower():
                    last_error = "ответ не JSON"
                    continue
                data = response.json()
                children = data.get("data", {}).get("children", [])
                if not isinstance(children, list):
                    last_error = "неожиданная структура Reddit"
                    continue
                items: List[FeedItem] = []
                for child in children:
                    raw = child.get("data", {}) if isinstance(child, dict) else {}
                    if not isinstance(raw, dict):
                        continue
                    permalink = raw.get("permalink") or ""
                    item_url = (
                        f"https://www.reddit.com{permalink}"
                        if permalink.startswith("/")
                        else str(raw.get("url") or "")
                    )
                    item = self._make_item(
                        source=source,
                        source_label=label,
                        external_id=str(raw.get("name") or raw.get("id") or ""),
                        title=str(raw.get("title") or ""),
                        url=item_url,
                        author=str(raw.get("author") or ""),
                        published_raw=raw.get("created_utc"),
                        body=str(raw.get("selftext") or ""),
                    )
                    if item:
                        items.append(item)
                if items:
                    return items
                last_error = "нет совпадений по ключевым словам"
            except requests.RequestException as exc:
                last_error = str(exc)[:180]
            except (ValueError, TypeError) as exc:
                last_error = f"ошибка разбора: {exc}"[:180]
        if last_error:
            self.last_errors.append(f"{label}: {last_error}")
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

    def _fetch_rss(self, feed_url: str) -> List[FeedItem]:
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
                source_label=feed_title[:90],
                external_id=guid or link,
                title=title,
                url=link,
                author=author,
                published_raw=published,
                body=body,
            )
            if item:
                items.append(item)
        return items

    def gather_candidates(self) -> List[FeedItem]:
        self.last_errors = []
        jobs: List[Tuple[str, str]] = []
        for sub in self.subreddits:
            jobs.append(("reddit", sub))
        for feed in self.rss_feeds:
            jobs.append(("rss", feed))
        if not jobs:
            return []
        items: List[FeedItem] = []
        with ThreadPoolExecutor(max_workers=min(8, len(jobs))) as pool:
            futures = {}
            for kind, value in jobs:
                if kind == "reddit":
                    futures[pool.submit(self._fetch_reddit, value)] = f"r/{value.lstrip('r/')}"
                else:
                    futures[pool.submit(self._fetch_rss, value)] = value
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

    def _sanitize_comment(self, comment: str, item: FeedItem) -> str:
        text = (comment or "").strip()
        text = re.sub(r"(?im)^\s*(?:комментарий|ответ|текст)\s*:\s*", "", text)
        text = text.replace("**", "").replace("__", "")
        text = _strip_emojis(text)
        text = text.replace("!", ".").replace("！", ".")
        text = re.sub(r"#[\wА-Яа-яЁё-]+", "", text)
        text = re.sub(r"https?://(?!yoursanctuary\.ru)[^\s]+", "", text, flags=re.I)
        text = re.sub(r"\s+", " ", text).strip().strip('"').strip("«»")
        if len(text) > 1200:
            cut = text[:1200]
            dot = cut.rfind(".")
            text = (cut[: dot + 1] if dot > 700 else cut.rsplit(" ", 1)[0]) + "…"
        if not _looks_russian(text):
            return ""
        return text

    def _evaluate(self, item: FeedItem, *, force_local: bool = False) -> Dict[str, Any]:
        if not self.deepseek.available or force_local:
            if not self.dry_run and not force_local:
                raise DeepSeekError("DEEPSEEK_API_KEY не задан")
            # Локально нельзя надёжно отличить личную ветку от новости,
            # поэтому без DeepSeek живой источник в предпросмотр не берём.
            # Демонстрационные карточки показываются с их собственной оценкой.
            relevance = 9 if item.is_demo else 6
            return {
                "relevance": relevance,
                "reason": self._local_reason(item),
                "comment": self._local_reply(item),
            }

        user_prompt = (
            f"Источник: {item.source_label}\n"
            f"Заголовок: {item.title}\n"
            f"Текст: {item.body[:2200]}\n\n"
            "Оцени уместность и напиши ответ по правилам. "
            "Верни только JSON: relevance, reason, comment."
        )
        raw = self.deepseek.chat(
            RADAR_SYSTEM_PROMPT,
            user_prompt,
            temperature=0.8,
            max_tokens=900,
        )
        data = extract_json_object(raw)
        relevance_raw = data.get("relevance", data.get("score", 0))
        match = re.search(r"\d+", str(relevance_raw))
        relevance = min(10, max(0, int(match.group(0)))) if match else 0
        reason = _strip_emojis(str(data.get("reason") or "")).strip()
        reason = reason.replace("!", ".")[:400]
        comment = self._sanitize_comment(str(data.get("comment") or ""), item)
        if relevance >= 7 and not comment:
            if self.dry_run:
                comment = self._local_reply(item)
            else:
                raise DeepSeekError("DeepSeek не вернул пригодный комментарий")
        if not reason:
            reason = self._local_reason(item)
        return {"relevance": relevance, "reason": reason, "comment": comment}

    def _demo_item(self, raw: Dict[str, Any]) -> FeedItem:
        now = datetime.now(timezone.utc)
        body = str(raw.get("body") or "")
        title = str(raw.get("title") or "")
        score, matched = self._score_text(title, body)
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
            is_demo=True,
        )

    def preview_discussions(self, count: int = 2) -> List[Dict[str, Any]]:
        items = self.gather_candidates()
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
            for raw in DEMO_DISCUSSIONS:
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
        reason = str(evaluation["reason"])
        comment = str(evaluation["comment"])
        return {
            "item": item,
            "relevance": relevance,
            "reason": reason,
            "comment": comment,
            "card": format_admin_card(item, relevance, reason, comment),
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
            for item in items[: self.max_candidates]:
                if sent >= self.max_cards:
                    break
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
                card = format_admin_card(item, relevance, reason, comment)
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
                log.info("Карточка отправлена: %s (%s/10)", item.title[:80], relevance)
            return {"found": len(items), "sent": sent, "skipped": skipped}
        finally:
            self._scan_lock.release()


def format_admin_card(
    item: FeedItem,
    relevance: int,
    reason: str,
    comment: str,
) -> str:
    note = ""
    if item.is_demo:
        note = "\n<i>Демонстрационный пример: живой источник был недоступен.</i>\n"
    excerpt = item.body.replace("\n", " ").strip()
    if len(excerpt) > 240:
        excerpt = excerpt[:240].rsplit(" ", 1)[0] + "…"
    safe_title = html.escape(item.title)
    safe_label = html.escape(item.source_label)
    safe_url = html.escape(item.url)
    safe_reason = html.escape(reason)
    safe_comment = html.escape(comment)
    safe_excerpt = html.escape(excerpt)
    return (
        f"<b>Найдено обсуждение</b> · <b>{relevance}/10</b>{note}\n"
        f"<b>Где:</b> {safe_label}\n"
        f"<b>О чём:</b> {safe_title}\n"
        f"{safe_excerpt}\n\n"
        f"<b>Ссылка:</b> {safe_url}\n"
        f"<b>Почему подходит:</b> {safe_reason}\n\n"
        f"<b>Готовый ответ — скопируйте целиком:</b>\n"
        f"<code>{safe_comment}</code>"
    )


def format_console_card(result: Dict[str, Any]) -> str:
    item: FeedItem = result["item"]
    demo = " · ДЕМО-ПРИМЕР" if item.is_demo else ""
    return (
        f"\n{'-' * 68}\n"
        f"ОБСУЖДЕНИЕ{demo}\n"
        f"{'-' * 68}\n"
        f"Источник: {item.source_label}\n"
        f"Заголовок: {item.title}\n"
        f"Ссылка: {item.url}\n"
        f"Релевантность: {result['relevance']}/10\n"
        f"Почему подходит: {result['reason']}\n"
        f"\nГотовый ответ для копирования:\n"
        f"{result['comment']}\n"
    )
