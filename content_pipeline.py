"""Двуязычный контент под живой кадр Zero Reels.

Русский текст — Telegram @yoursanctuary_ru (HTML, до 1024 символов).
Английский заголовок и тело — готовый комплект для Reddit в личку админу.
Семь маркетинговых углов концепции v110 задают смысл, а не призыв: тон
тихой роскоши, без советов, оценок и восклицательных знаков. Полная база
знаний о продукте, аудитории, стоп-листе и визуале — MARKETING_CONCEPT.md.
"""
from __future__ import annotations

import hashlib
import html
import logging
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from ai_client import DeepSeekClient, DeepSeekError, extract_json_object

log = logging.getLogger(__name__)

TELEGRAM_LINK = "https://yoursanctuary.ru/?utm_source=telegram&utm_medium=channel"
REDDIT_LINK = "https://yoursanctuary.ru/?utm_source=reddit&utm_medium=post"
TELEGRAM_LIMIT = 1024
MAX_RU = 900
MAX_EN_TITLE = 280
MAX_EN_BODY = 1600

# Семь маркетинговых углов v110: контраст с Reels, удержание пальца, протест
# против «починки» человека, интерактивный сон, закрытая дверь на два часа,
# подарок трёх минут тишины и слепок сессии.
MARKETING_ANGLES = [
    {
        "key": "zero_reels",
        "ru": "Контраст с обычной лентой: 30 кадров без алгоритмов удержания, лайков и выбора.",
        "en": "The contrast between ordinary Reels and Zero Reels: an anti-feed of 30 frames with no retention algorithms, likes or choices.",
        "ru_headline": "Пространство без алгоритмов удержания",
        "ru_subhead": "30 кадров, которые заканчиваются сами.",
        "ru_body": [
            "Обычная лента держит внимание счётом и рекомендациями. Здесь тридцать кадров идут один за другим и заканчиваются сами.",
            "Ни лайков, ни комментариев, ни счётчиков. Только свет, звук и медленный ритм вечера.",
        ],
        "en_headline": "The feed that closes itself",
        "en_subhead": "30 frames of quiet. No likes, algorithms or choices.",
        "en_body": [
            "An ordinary feed holds attention with numbers and recommendations. Here thirty frames simply arrive, one after another, and end on their own.",
            "No likes, no comments, no counters. Only light, sound and the slow rhythm of an evening.",
        ],
    },
    {
        "key": "hold",
        "ru": "Прикосновение к экрану: кадр замедляется, звук уходит глубже, вокруг пальца проступает тёплый круг.",
        "en": "A touch on the screen: the frame slows, the sound sinks deeper and a warm circle surfaces around the finger.",
        "ru_headline": "Прикосновение, которое замедляет вечер",
        "ru_subhead": "Кадр замедляется, звук уходит глубже, рядом проступает тёплый круг.",
        "ru_body": [
            "Прикосновение на секунду меняет ход кадра: движение становится тягучим, звук оседает. Вокруг пальца проступает тёплый круг света.",
            "В этот момент не нужно ничего решать. Пространство само подстраивается под темп руки.",
        ],
        "en_headline": "A finger holds the hour still",
        "en_subhead": "The frame slows, the sound sinks deeper, a warm circle surfaces.",
        "en_body": [
            "A touch changes the pace of the frame: movement becomes slow and heavy, the sound settles. A warm circle of light appears around the finger.",
            "Nothing has to be decided here. The space adjusts itself to the pace of a hand.",
        ],
    },
    {
        "key": "anti_fix",
        "ru": "Протест против индустрии «починки себя»: место, где не дают советов, не оценивают и не учат жить.",
        "en": "A protest against the self-fixing industry: a place that gives no advice, no scores and no lessons on how to live.",
        "ru_headline": "Место, где не просят исправлять себя",
        "ru_subhead": "Ни советов, ни оценок, ни плана на себя.",
        "ru_body": [
            "Индустрия привыкла предлагать исправления: режим, привычку, ещё один способ стать лучше. Здесь этого нет.",
            "Тебя не оценивают и не ведут к результату. Остаётся тихое место, где можно побыть без задачи.",
        ],
        "en_headline": "No one repairs you here",
        "en_subhead": "No advice, no scores, no plan for yourself.",
        "en_body": [
            "The industry likes to offer corrections: a routine, a habit, one more way to become better. None of that is here.",
            "No one scores you and no one leads you to a result. What remains is a quiet place to stay without a task.",
        ],
    },
    {
        "key": "interactive_dream",
        "ru": "Эффект интерактивного сна: сюрреалистичные сдвиги реальности, зеркальные отражения и свет в тумане.",
        "en": "The interactive-dream effect: surreal shifts of reality, mirrored reflections and light inside fog.",
        "ru_headline": "Сон, который слышит взгляд",
        "ru_subhead": "Свет и звук меняются там, где взгляд задержался дольше.",
        "ru_body": [
            "Пространство замечает, где взгляд остался дольше, и отвечает. Свет становится мягче, звук ближе, кадр будто продолжает мысль.",
            "Ничего не нужно объяснять. Достаточно смотреть, как смотрят на воду или на огонь.",
        ],
        "en_headline": "A dream that hears your gaze",
        "en_subhead": "Light and sound shift where the gaze lingers.",
        "en_body": [
            "The space notices where the gaze has stayed, and answers. Light softens, sound moves closer, the frame seems to continue a thought.",
            "Nothing needs explaining. It is enough to watch the way one watches water or fire.",
        ],
    },
    {
        "key": "closed_door",
        "ru": "Ритуал закрытой двери на два часа: приложение само закрывает вход после сессии, чтобы тишина успела осесть.",
        "en": "The two-hour closed-door ritual: the app closes its own entrance after a session so the silence can settle.",
        "ru_headline": "Дверь закрывается на два часа",
        "ru_subhead": "Чтобы тишина успела осесть после сессии.",
        "ru_body": [
            "Когда сессия заканчивается, вход закрывается сам. Два часа пространство остаётся недоступным — и для тебя, и для шума.",
            "Это не наказание и не ограничение. Просто пауза, которая держит тишину, пока вечер идёт дальше.",
        ],
        "en_headline": "The door closes for two hours",
        "en_subhead": "So the silence can settle after a session.",
        "en_body": [
            "When a session ends, the entrance closes itself. For two hours the space stays out of reach, from you and from the noise.",
            "It is not a punishment and not a restriction. Only a pause that keeps the quiet while the evening keeps going.",
        ],
    },
    {
        "key": "gift",
        "ru": "Жест «подарить 3 минуты тишины другу»: передать покой близкому человеку без лишних слов и вопросов.",
        "en": "The gesture of gifting three minutes of silence: passing calm to someone close without extra words or questions.",
        "ru_headline": "Три минуты тишины в подарок",
        "ru_subhead": "Близкому человеку — без слов и вопросов.",
        "ru_body": [
            "Иногда человеку рядом нужен не совет, а немного покоя. Тихий жест передаёт три минуты пространства, без объяснений и обязательств.",
            "Подарок остаётся у него. Ты просто открываешь дверь и отходишь в сторону.",
        ],
        "en_headline": "Three minutes of silence, gifted",
        "en_subhead": "To someone close, without words or questions.",
        "en_body": [
            "Sometimes a person nearby needs quiet rather than advice. A small gesture passes on three minutes of space, without explanations or obligations.",
            "The gift stays with them. You only open the door and step aside.",
        ],
    },
    {
        "key": "presence",
        "ru": "Тихое присутствие и слепок сессии: пространство чувствует, где задержался взгляд, и оставляет картину-якорь без соцсетей и счётчиков.",
        "en": "Quiet presence and a session imprint: the space notices where the gaze lingered and leaves an anchor painting, without social feeds or counters.",
        "ru_headline": "Тихий след после сессии",
        "ru_subhead": "Картина момента, без профилей и счётчиков.",
        "ru_body": [
            "Пространство запоминает, где задержался взгляд, и оставляет после сессии картину. Не отчёт и не статистику — тихий след вечера.",
            "Её можно сохранить. Больше она нигде не появится и никому не покажет твой вечер.",
        ],
        "en_headline": "An imprint of a quiet session",
        "en_subhead": "A painting of the moment, without profiles or counters.",
        "en_body": [
            "The space remembers where the gaze lingered and leaves a painting after the session. Not a report, not a statistic, only a quiet trace of the evening.",
            "It can be kept. It will not appear anywhere else and will not show your evening to anyone.",
        ],
    },
]

ANGLE_COUNT = len(MARKETING_ANGLES)


def angle_at(index: int) -> Dict[str, Any]:
    """Вернуть угол ротации по индексу; индекс зацикливается по семи углам."""
    return MARKETING_ANGLES[int(index) % ANGLE_COUNT]


SYSTEM_PROMPT = (
    "Ты — редактор тихого пространства Yoursanctuary. Под один живой кадр "
    "приложения нужно написать два самостоятельных текста, не переводы друг "
    "друга. "
    "ПАСПОРТ ПРОДУКТА: Yoursanctuary — цифровое интерактивное убежище, "
    "https://yoursanctuary.ru. Это не соцсеть, не трекер сна, не медитация с "
    "голосом и не курс саморазвития. Это закрытая лента коротких атмосферных "
    "и сюрреалистичных видео без слов, лайков, комментариев, счётчиков и "
    "рекламы; она работает как интерактивный сон. Пространство чувствует, где "
    "человек задержал взгляд, без оценки, и отвечает мягким изменением света, "
    "звука и ритма. Дверь закрывается на два часа, чтобы тишина успела осесть, "
    "а после сессии остаётся уникальная генеративная картина момента. Для "
    "эмоционально истощённых людей на грани перегруза, уставших от шума, "
    "новостей и попыток их починить. Главная эмоция — гипнотическое "
    "погружение, абсолютное принятие и тихое желание вернуться. "
    "КАДР НА СЛАЙДЕ: это настоящий живой экран ленты Yoursanctuary, снятый на "
    "телефоне после нескольких свайпов и сенсорного удержания пальцем. На нём "
    "видно атмосферный кадр видео, собственный шёпот приложения из 2–4 слов и "
    "мягкую ауру вокруг места касания. Никаких бейджей и заглушек на экране "
    "нет. Текст должен говорить о том же состоянии, которое показывает кадр, и "
    "не описывать интерфейс как кнопки или меню. "
    "Эстетика: Dark Luxury & Quiet Space, тишина, перегруз, бессонница, "
    "остановка мыслей, бережность к себе, два тихих часа перед сном. "
    "Запрещено: советы и нравоучения («попробуй», «сделай», «надо», "
    "«просто расслабься»), токсичная позитивность, восклицательные знаки, "
    "эмодзи, хэштеги, markdown, рекламные призывы, слова «продуктивность», "
    "«эффективность», «осознанность», «курс», «лайфхак», «уникальный», "
    "«идеальный», «подпишитесь», «переходите», обещания лечения, диагнозы, "
    "канцелярит. Тон — тихая роскошь и спокойное утверждение. "
    "Канцелярит и технические термины запрещены: не «механика удержания», не "
    "«задержка пальца», не «функционал», не «интерфейс», не «свайп». Пиши "
    "языком состояний: «прикосновение, которое замедляет вечер», «тишина "
    "начинается с одного касания», «пространство без алгоритмов удержания». "
    "Русский текст: заголовок без точки, затем пустая строка, затем два "
    "коротких абзаца с воздухом между ними. Английский текст: литературный, "
    "естественный английский, заголовок до 280 символов и тело из двух-трёх "
    "коротких абзацев. Оба текста должны раскрывать маркетинговый угол и "
    "состояние кадра, а не продавать функции. "
    "Верни только JSON-объект с ключами ru_text, en_title, en_text, "
    "ru_headline, ru_subhead, en_headline, en_subhead. Без markdown."
)

# Запасные тексты на случай недоступности DeepSeek — по каждому углу.
RU_FALLBACKS = [
    (
        "Обычная лента держит внимание счётом и рекомендациями.\n"
        "Здесь тридцать кадров идут один за другим и заканчиваются сами.\n"
        "Ни лайков, ни комментариев. Только свет, звук и медленный вечер."
    ),
    (
        "Прикосновение на секунду меняет ход кадра.\n"
        "Движение становится тягучим, звук оседает, вокруг пальца проступает тёплый круг.\n"
        "В этот момент не нужно ничего решать."
    ),
    (
        "Индустрия привыкла предлагать исправления.\n"
        "Здесь не оценивают и не ведут к результату.\n"
        "Остаётся тихое место, где можно побыть без задачи."
    ),
    (
        "Пространство замечает, где взгляд остался дольше.\n"
        "Свет становится мягче, звук ближе, кадр будто продолжает мысль.\n"
        "Ничего не нужно объяснять."
    ),
    (
        "Когда сессия заканчивается, вход закрывается сам.\n"
        "Два часа пространство остаётся недоступным — и для тебя, и для шума.\n"
        "Это не наказание, а пауза, которая держит тишину."
    ),
    (
        "Иногда человеку рядом нужен не совет, а немного покоя.\n"
        "Тихий жест передаёт три минуты пространства, без объяснений.\n"
        "Подарок остаётся у него."
    ),
    (
        "Пространство запоминает, где задержался взгляд.\n"
        "После сессии остаётся картина — тихий след вечера, а не отчёт.\n"
        "Её можно сохранить."
    ),
]

EN_FALLBACKS = [
    (
        "The feed that closes itself",
        "An ordinary feed holds attention with numbers and recommendations.\n"
        "Here thirty frames simply arrive and end on their own.\n"
        "No likes, no comments, only light and sound.",
    ),
    (
        "A finger holds the hour still",
        "A touch changes the pace of the frame.\n"
        "Movement becomes slow, the sound settles, a warm circle appears around the finger.\n"
        "Nothing has to be decided here.",
    ),
    (
        "No one repairs you here",
        "The industry likes to offer corrections.\n"
        "No one scores you here and no one leads you to a result.\n"
        "What remains is a quiet place to stay without a task.",
    ),
    (
        "A dream that hears your gaze",
        "The space notices where the gaze has stayed.\n"
        "Light softens, sound moves closer, the frame continues a thought.\n"
        "Nothing needs explaining.",
    ),
    (
        "The door closes for two hours",
        "When a session ends, the entrance closes itself.\n"
        "For two hours the space stays out of reach, from you and from the noise.\n"
        "Not a punishment, only a pause.",
    ),
    (
        "Three minutes of silence, gifted",
        "Sometimes a person nearby needs quiet rather than advice.\n"
        "A small gesture passes on three minutes of space, without explanations.\n"
        "The gift stays with them.",
    ),
    (
        "An imprint of a quiet session",
        "The space remembers where the gaze lingered.\n"
        "A painting remains after the session, a quiet trace rather than a report.\n"
        "It can be kept.",
    ),
]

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

TONE_BANNED_RU = (
    "попробуй",
    "попробуйте",
    "сделай",
    "сделайте",
    "просто расслабься",
    "подпишись",
    "подпишитесь",
    "переходи",
    "переходите",
    "лайфхак",
    "продуктивность",
    "эффективность",
    "осознанность",
    "уникальный",
    "идеальный",
    # Канцелярит и технический язык — только язык состояний.
    "механика",
    "задержк",
    "функционал",
    "интерфейс",
    "свайп",
    "скролл",
    "юзабилити",
)
TONE_BANNED_EN = (
    "try this",
    "try now",
    "you should",
    "you must",
    "just relax",
    "sign up",
    "click here",
    "game changer",
    "hack",
    "mechanic",
    "functionality",
    "interface",
    "swipe",
    "scroll",
)


@dataclass
class BilingualPost:
    ru_text: str
    en_title: str
    en_text: str
    source: str
    slide_headline_ru: str = ""
    slide_subhead_ru: str = ""
    slide_headline_en: str = ""
    slide_subhead_en: str = ""

    def as_mapping(self) -> Dict[str, str]:
        return {
            "ru_text": self.ru_text,
            "en_title": self.en_title,
            "en_text": self.en_text,
            "content_source": self.source,
        }


def _clean_common(value: str) -> str:
    text = (value or "").replace("\r\n", "\n").replace("\r", "\n")
    text = EMOJI_RE.sub("", text)
    text = text.replace("!", ".").replace("！", ".")
    text = text.replace("**", "").replace("__", "")
    text = re.sub(r"#[\wА-Яа-яЁё-]+", "", text)
    text = re.sub(r"https?://\S+", "", text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _tone_problem(text: str, language: str) -> str:
    lowered = text.lower()
    banned = TONE_BANNED_RU if language == "ru" else TONE_BANNED_EN
    for term in banned:
        if term in lowered:
            return term
    if "!" in text:
        return "!"
    return ""


def _paragraphs(text: str, minimum: int = 2, maximum: int = 2) -> List[str]:
    lines = [line.strip(" -–—•*") for line in text.split("\n") if line.strip()]
    if len(lines) < minimum:
        joined = " ".join(lines)
        lines = [part.strip() for part in re.split(r"(?<=[.!?…])\s+", joined) if part.strip()]
    return [line for line in lines if line][:maximum]


def _telegram_html(headline: str, paragraphs: List[str], link: str) -> str:
    head = f"<b>{html.escape(headline, quote=False)}</b>"
    body = "\n\n".join(html.escape(p, quote=False) for p in paragraphs)
    return f"{head}\n\n{body}\n\n{link}"


def _fit_telegram(headline: str, paragraphs: List[str], link: str, limit: int) -> str:
    """Подрезать абзацы под лимит, сохранив заголовок и воздух.

    Сначала уходит хвост второго абзаца, затем первого; заголовок и ссылка
    остаются нетронутыми.
    """
    body = list(paragraphs)
    result = _telegram_html(headline, body, link)
    if len(result) <= limit:
        return result
    for index in range(len(body) - 1, -1, -1):
        overflow = len(_telegram_html(headline, body, link)) - limit
        if overflow <= 0:
            break
        keep = max(24, len(body[index]) - overflow - 2)
        body[index] = body[index][:keep].rstrip(" ,;:—-") + "…"
    return _telegram_html(headline, body, link)


def clean_ru_text(text: str, fallback: str) -> str:
    """Build the Telegram HTML: bold headline, two airy paragraphs, link."""
    cleaned = _clean_common(text)
    lines = [line.strip(" -–—•*") for line in cleaned.split("\n") if line.strip()]
    if not lines:
        cleaned = _clean_common(fallback)
        lines = [line.strip(" -–—•*") for line in cleaned.split("\n") if line.strip()]
    if not lines:
        return ""
    headline = re.sub(r"\.+$", "", lines[0].strip()).strip()
    headline = re.sub(r"\s+", " ", headline)[:82].rstrip(" ,;:—-")
    paragraphs = _paragraphs("\n".join(lines[1:]), minimum=2, maximum=2)
    if len(paragraphs) < 2:
        return ""
    if _tone_problem(headline, "ru") or _tone_problem(" ".join(paragraphs), "ru"):
        return ""
    link = (
        '<a href="https://yoursanctuary.ru/?utm_source=telegram&utm_medium=channel">'
        "yoursanctuary.ru</a>"
    )
    result = _fit_telegram(headline, paragraphs, link, MAX_RU)
    if len(result) > TELEGRAM_LIMIT:
        result = _fit_telegram(headline, paragraphs, link, TELEGRAM_LIMIT)
    return result


def clean_en_title(text: str, fallback: str) -> str:
    title = _clean_common(text).replace("\n", " ").strip().strip('"').strip("«»")
    title = re.sub(r"\s+", " ", title)
    title = re.sub(r"\.+$", "", title).strip()
    if not title or len(title) < 8 or len(re.findall(r"[А-Яа-яЁё]", title)) > 0:
        title = fallback
    if _tone_problem(title, "en"):
        title = fallback
    return title[:MAX_EN_TITLE].rstrip(" ,.;:")


def clean_en_text(text: str, fallback: str) -> str:
    cleaned = _clean_common(text)
    lines = [line.strip(" -–—•*") for line in cleaned.split("\n") if line.strip()]
    if len(lines) < 2:
        cleaned = _clean_common(fallback)
        lines = [line.strip(" -–—•*") for line in cleaned.split("\n") if line.strip()]
    paragraphs = _paragraphs("\n".join(lines), minimum=2, maximum=3)
    if not paragraphs or len(re.findall(r"[А-Яа-яЁё]", " ".join(paragraphs))) > 0:
        return fallback
    if _tone_problem(" ".join(paragraphs), "en"):
        fallback_paragraphs = _paragraphs(fallback, minimum=2, maximum=3)
        paragraphs = fallback_paragraphs or paragraphs
    link = "[yoursanctuary.ru](https://yoursanctuary.ru/?utm_source=reddit&utm_medium=post)"
    body = "\n\n".join(paragraphs)
    body = f"{body}\n\n{link}"
    if len(body) > MAX_EN_BODY:
        body = body[:MAX_EN_BODY].rsplit(" ", 1)[0].rstrip() + "…"
    return body


def _clean_slide(value: str, fallback: str, *, max_len: int, cyrillic: bool) -> str:
    text = _clean_common(value).replace("\n", " ").strip().strip('"').strip("«»")
    text = re.sub(r"\.+$", "", text).strip()
    text = re.sub(r"\s+", " ", text)
    if not text or len(text) < 4:
        text = fallback
    if cyrillic:
        if not re.search(r"[А-Яа-яЁё]", text):
            text = fallback
    elif re.search(r"[А-Яа-яЁё]", text):
        text = fallback
    if _tone_problem(text, "ru" if cyrillic else "en"):
        text = fallback
    return text[:max_len].rstrip(" ,.;:—-")


def studio_background_prompt(reference: Dict[str, Any]) -> str:
    """Use only colour cues from the approved reference for the background."""
    if reference.get("status") != "approved":
        return ""
    palette = re.findall(r"#[0-9a-fA-F]{6}\b", str(reference.get("palette") or ""))[:5]
    colours = ", ".join(palette) or "charcoal black, muted warm grey and brown"
    direction = str(reference.get("image_prompt") or "").strip()[:600]
    return (
        "Photorealistic empty studio background for a portrait editorial photograph. "
        f"Very dark matte wall, subtle natural surface texture and soft diffuse light in {colours}. "
        f"{direction} "
        "Keep the edges and corners nearly black with an even, unobstructed centre. "
        "The background is an empty surface only. No phones, screens, interfaces, objects, "
        "people, text, lettering, logos or watermarks."
    )


class ContentPipeline:
    def __init__(self, deepseek: DeepSeekClient):
        self.deepseek = deepseek
        self.last_error = ""

    def _angle_bodies(self, angle: Dict[str, Any]) -> tuple[List[str], List[str]]:
        ru = angle.get("ru_body") or []
        en = angle.get("en_body") or []
        return list(ru), list(en)

    def _fallback(
        self,
        reference: Dict[str, Any],
        generated: Any,
        angle: Optional[Dict[str, Any]] = None,
    ) -> BilingualPost:
        angle = angle or MARKETING_ANGLES[0]
        seed = (
            str(reference.get("id") or "")
            + "|"
            + str(getattr(generated, "prompt", "") or "")[:200]
            + "|"
            + str(reference.get("recipe") or "")
            + "|"
            + str(angle.get("key") or "")
        )
        index = int(hashlib.sha1(seed.encode("utf-8")).hexdigest()[:8], 16) % len(RU_FALLBACKS)
        ru_body, en_body = self._angle_bodies(angle)
        ru_text = (
            f"{angle['ru_headline']}\n" + "\n".join(ru_body) if ru_body else RU_FALLBACKS[index]
        )
        en_title = angle["en_headline"]
        en_text = "\n".join(en_body) if en_body else EN_FALLBACKS[index][1]
        ru_clean = clean_ru_text(ru_text, RU_FALLBACKS[index])
        if not ru_clean:
            ru_clean = clean_ru_text(RU_FALLBACKS[index], RU_FALLBACKS[index])
        return BilingualPost(
            ru_text=ru_clean,
            en_title=clean_en_title(en_title, en_title),
            en_text=clean_en_text(en_text, EN_FALLBACKS[index][1]),
            source="local",
            slide_headline_ru=angle["ru_headline"],
            slide_subhead_ru=angle["ru_subhead"],
            slide_headline_en=angle["en_headline"],
            slide_subhead_en=angle["en_subhead"],
        )

    def generate(
        self,
        reference: Dict[str, Any],
        generated: Any,
        theme: str,
        screen: Optional[Dict[str, Any]] = None,
        angle: Optional[Dict[str, Any]] = None,
    ) -> BilingualPost:
        angle = angle or MARKETING_ANGLES[0]
        fallback = self._fallback(reference, generated, angle)
        self.last_error = ""
        if not self.deepseek.available:
            return fallback
        screen_description = str(
            (screen or {}).get("description")
            or getattr(generated, "screen_description", "")
            or "A real live frame from the quiet Yoursanctuary feed."
        )
        user_prompt = (
            f"Тема вечера: {theme}\n"
            f"Маркетинговый угол: {angle['ru']}\n"
            f"Английское описание угла: {angle['en']}\n"
            f"Dribbble-референс: {reference.get('url', '')}\n"
            f"Рецепт света и материалов: {reference.get('recipe', '')}\n"
            f"Живой кадр приложения на слайде: {screen_description}\n\n"
            "Напиши русский текст для Telegram и английский заголовок с текстом "
            "для Reddit строго в этом маркетинговом угле. Два текста должны быть "
            "самостоятельными, но об одном и том же кадре и одной философии. "
            "Русский текст: заголовок без точки, пустая строка, два коротких "
            "абзаца с воздухом. Без ссылки — её добавит вёрстка. "
            "Отдельно дай короткий редакционный заголовок и подзаголовок для "
            "слайда 1080x1350 на русском и английском. "
            "Верни JSON с ключами ru_text, en_title, en_text, ru_headline, "
            "ru_subhead, en_headline, en_subhead."
        )
        try:
            raw = self.deepseek.chat(
                SYSTEM_PROMPT,
                user_prompt,
                temperature=0.9,
                max_tokens=1400,
            )
            data = extract_json_object(raw)
            ru = clean_ru_text(str(data.get("ru_text") or ""), fallback.ru_text)
            if not ru:
                ru = fallback.ru_text
            en_title = clean_en_title(str(data.get("en_title") or ""), fallback.en_title)
            en_text = clean_en_text(str(data.get("en_text") or ""), fallback.en_text)
            slide_headline_ru = _clean_slide(
                str(data.get("ru_headline") or ""),
                angle["ru_headline"],
                max_len=62,
                cyrillic=True,
            )
            slide_subhead_ru = _clean_slide(
                str(data.get("ru_subhead") or ""),
                angle["ru_subhead"],
                max_len=110,
                cyrillic=True,
            )
            slide_headline_en = _clean_slide(
                str(data.get("en_headline") or ""),
                angle["en_headline"],
                max_len=62,
                cyrillic=False,
            )
            slide_subhead_en = _clean_slide(
                str(data.get("en_subhead") or ""),
                angle["en_subhead"],
                max_len=110,
                cyrillic=False,
            )
            return BilingualPost(
                ru_text=ru,
                en_title=en_title,
                en_text=en_text,
                source="deepseek",
                slide_headline_ru=slide_headline_ru,
                slide_subhead_ru=slide_subhead_ru,
                slide_headline_en=slide_headline_en,
                slide_subhead_en=slide_subhead_en,
            )
        except (DeepSeekError, ValueError, TypeError, KeyError) as exc:
            self.last_error = str(exc)
            log.warning("Двуязычный DeepSeek-текст не сработал: %s", exc)
            return fallback
