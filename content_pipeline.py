"""Двуязычный контент под один сгенерированный кадр.

Русский текст — для Telegram @yoursanctuary_ru (до 800 символов).
Английский заголовок и текст — для личного сабреддита Reddit.
Оба текста пишутся под один и тот же визуальный образ и рецепт референса.
"""
from __future__ import annotations

import hashlib
import html
import logging
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from ai_client import DeepSeekClient, DeepSeekError, extract_json_object

log = logging.getLogger(__name__)

TELEGRAM_LINK = "https://yoursanctuary.ru/?utm_source=telegram&utm_medium=channel"
REDDIT_LINK = "https://yoursanctuary.ru/?utm_source=reddit&utm_medium=post"
MAX_RU = 800
MAX_EN_TITLE = 280
MAX_EN_BODY = 1600
MAX_RU_BODY = 800 - len(TELEGRAM_LINK) - 1

MARKETING_ANGLES = [
    {
        "key": "zero_reels",
        "ru": "Контраст «обычные Reels vs Zero Reels»: анти-лента из 30 кадров без алгоритмов удержания, лайков и выбора.",
        "en": "The contrast between ordinary Reels and Zero Reels: an anti-feed of 30 frames with no retention algorithms, likes or choices.",
        "ru_headline": "Анти-лента, которая закроется сама",
        "ru_subhead": "30 кадров тишины и эмбиента. Без лайков, слов и выбора.",
        "en_headline": "The anti-feed that closes itself",
        "en_subhead": "30 frames of silence and ambience. No likes, words or choices.",
    },
    {
        "key": "hold",
        "ru": "Механика удержания пальца: зажатие экрана замедляет время, приглушает звук и вызывает ауру со шёпотом.",
        "en": "The finger-hold mechanic: holding the screen slows time, softens the sound and awakens a whispering aura.",
        "ru_headline": "Зажми палец, чтобы замедлить время",
        "ru_subhead": "Пространство без единой кнопки подстраивается под твой темп.",
        "en_headline": "Hold a finger to slow time",
        "en_subhead": "A space with no buttons adjusts to the pace you bring.",
    },
    {
        "key": "anti_fix",
        "ru": "Протест против индустрии «починки себя»: место, где не дают советов, не оценивают и не учат жить.",
        "en": "A protest against the self-fixing industry: a place that gives no advice, no scores and no lessons on how to live.",
        "ru_headline": "Здесь не учат жить",
        "ru_subhead": "Никаких советов, оценок и попыток починить тебя.",
        "en_headline": "No one teaches you how to live here",
        "en_subhead": "No advice, no scores, no attempts to fix you.",
    },
    {
        "key": "interactive_dream",
        "ru": "Эффект интерактивного сна: сюрреалистичные сдвиги реальности, зеркальные отражения и свет в тумане.",
        "en": "The interactive-dream effect: surreal shifts of reality, mirrored reflections and light inside fog.",
        "ru_headline": "Сон, который слышит тебя",
        "ru_subhead": "Зеркала, туман и свет, которые меняются от твоего взгляда.",
        "en_headline": "A dream that hears you",
        "en_subhead": "Mirrors, fog and light that change with your gaze.",
    },
    {
        "key": "closed_door",
        "ru": "Ритуал закрытой двери на два часа: приложение само закрывает вход после сессии, чтобы тишина успела осесть.",
        "en": "The two-hour closed-door ritual: the app closes its own entrance after a session so the silence can settle.",
        "ru_headline": "Через 3 минуты дверь закроется на 2 часа",
        "ru_subhead": "Чтобы ты выдохнул, отложил телефон и спокойно уснул.",
        "en_headline": "In 3 minutes the door closes for 2 hours",
        "en_subhead": "So you can exhale, put the phone down and sleep.",
    },
    {
        "key": "gift",
        "ru": "Жест «подарить 3 минуты тишины другу»: передать покой близкому человеку без лишних слов и вопросов.",
        "en": "The gesture of gifting three minutes of silence: passing calm to someone close without extra words or questions.",
        "ru_headline": "Подари 3 минуты тишины",
        "ru_subhead": "Иногда близкому человеку нужен не совет, а немного покоя.",
        "en_headline": "Gift three minutes of silence",
        "en_subhead": "Sometimes someone close needs quiet, not advice.",
    },
    {
        "key": "presence",
        "ru": "Тихое присутствие и слепок сессии: пространство чувствует, где задержался взгляд, и оставляет картину-якорь без соцсетей и счётчиков.",
        "en": "Quiet presence and a session imprint: the space notices where the gaze lingered and leaves an anchor painting, without social feeds or counters.",
        "ru_headline": "Пространство запомнит твой взгляд",
        "ru_subhead": "Без профилей, лайков и счётчиков. Только картина этой сессии.",
        "en_headline": "The space remembers your gaze",
        "en_subhead": "No profiles, likes or counters. Only a painting from this session.",
    },
]

SYSTEM_PROMPT = (
    "Ты — редактор тихого пространства Yoursanctuary. Под один сгенерированный "
    "кадр нужно написать два самостоятельных текста, не переводы друг друга. "
    "ПАСПОРТ ПРОДУКТА: Yoursanctuary — цифровое интерактивное убежище, "
    "https://yoursanctuary.ru. Это не соцсеть, не трекер сна, не медитация "
    "с голосом и не курс саморазвития. Это закрытая лента коротких "
    "атмосферных и сюрреалистичных видео без слов, лайков, комментариев, "
    "счётчиков и рекламы; она работает как интерактивный сон. Пространство "
    "чувствует, где человек задержал взгляд, без оценки, и отвечает мягким "
    "изменением света, звука и ритма. Дверь закрывается на два часа, чтобы "
    "тишина успела осесть, а после сессии остаётся уникальная генеративная "
    "картина момента. Для эмоционально истощённых людей на грани перегруза, "
    "уставших от шума, новостей и попыток их починить. Главная эмоция — "
    "гипнотическое погружение, абсолютное принятие и тихое желание вернуться. "
    "Эстетика: Dark Luxury & Quiet Space, тишина, перегруз, бессонница, "
    "остановка мыслей, бережность к себе, два тихих часа перед сном. "
    "Запрещено: советы и нравоучения («попробуй», «сделай», «надо», "
    "«просто расслабься»), токсичная позитивность, восклицательные знаки, "
    "эмодзи, хэштеги, markdown, рекламные призывы, слова «продуктивность», "
    "«эффективность», «осознанность», «курс», «лайфхак», «уникальный», "
    "«идеальный», «подпишитесь», «переходите», обещания лечения, диагнозы, "
    "канцелярит. "
    "Русский текст: 3–5 коротких строк, строго на русском, не более 800 "
    "символов вместе со ссылкой, ссылка ровно "
    "https://yoursanctuary.ru/?utm_source=telegram&utm_medium=channel "
    "отдельной последней строкой. Не упоминай Reddit и английский. "
    "Английский текст: литературный, естественный английский в духе "
    "When thoughts won't stop / A quiet space before sleep. Заголовок до "
    "280 символов, тело 3–5 коротких абзацев, ссылка ровно "
    "https://yoursanctuary.ru/?utm_source=reddit&utm_medium=post "
    "отдельной последней строкой. Не упоминай Telegram и русский. "
    "Оба текста должны напрямую раскрывать реальный экран приложения на "
    "кадре: если это закрытая дверь — говори о двух часах; если этапы — "
    "о четырёх шагах тишины и пространстве без ленты и счётчиков. "
    "Верни только JSON-объект с ключами ru_text, en_title, en_text. Без markdown."
)

RU_FALLBACKS = [
    (
        "Вечер не требует отчёта за день.\n"
        "Всё, что не сделано, может подождать до утра, а мысли — просто побыть рядом.\n"
        "Иногда тишина начинается с одного медленного выдоха."
    ),
    (
        "Если сегодня было слишком громко, можно закончить день здесь.\n"
        "Не нужно решать всё сразу, чинить себя или заполнять каждую паузу.\n"
        "Свет становится мягче, и этого уже достаточно."
    ),
    (
        "Бессонница часто приходит вместе с разговорами, которые мы не закончили днём.\n"
        "Не обязательно останавливать их силой — дайте им место и немного тишины.\n"
        "Три минуты без экрана иногда честнее, чем час попыток уснуть."
    ),
    (
        "Мысли не обязаны складываться в план до полуночи.\n"
        "Иногда достаточно признать: я устал, мне тревожно, я хочу покоя.\n"
        "С этого начинается не решение, а разрешение себе выдохнуть."
    ),
    (
        "Тишина — это не пустота и не наказание.\n"
        "Это место, где снова становится слышно собственное дыхание.\n"
        "Побудьте в ней немного, ничего не заполняя."
    ),
]

EN_FALLBACKS = [
    (
        "A quiet place for the hours when the mind will not slow down",
        "There is a stretch of evening when the day is over, but the mind has not agreed to stop.\n"
        "You do not have to fix it, explain it, or turn it into a plan.\n"
        "Sometimes a few quiet minutes are enough to let the noise settle.",
    ),
    (
        "Before sleep, you are allowed to stop",
        "The night does not need a summary of everything you failed to finish.\n"
        "Let the unfinished things wait until morning. Let your shoulders remember their own weight.\n"
        "A quiet space is not an escape. It is a place to breathe before the next day begins.",
    ),
    (
        "When thoughts keep circling, give them less room",
        "You cannot force a busy mind into silence, and you do not have to try.\n"
        "Write one thought down. Dim one light. Leave one screen in another room.\n"
        "The rest can wait. Tonight, your only task is to let the day end.",
    ),
    (
        "Two quiet hours before sleep",
        "The last hours of the evening are not a performance and not a countdown.\n"
        "They can be slow, warm, and almost empty, and that is enough.\n"
        "Stay with the quiet until it starts to feel like yours.",
    ),
    (
        "Nothing to solve tonight",
        "Some evenings ask for rest, not answers.\n"
        "Let the thoughts pass without following every one of them.\n"
        "The dark can be soft. You can simply be here.",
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


def _split_short_lines(text: str, minimum: int = 3, maximum: int = 5) -> List[str]:
    text = _clean_common(text)
    lines = [line.strip(" -–—•*") for line in text.split("\n") if line.strip()]
    if len(lines) < minimum:
        joined = " ".join(lines)
        sentences = [part.strip() for part in re.split(r"(?<=[.!?…])\s+", joined) if part.strip()]
        if len(sentences) > len(lines):
            lines = sentences
    if len(lines) > maximum:
        lines = lines[: maximum - 1]
    return [line for line in lines if line]


def _telegram_link(text: str) -> str:
    return f"{text}\n{TELEGRAM_LINK}" if text else TELEGRAM_LINK


def _paragraphs_from_lines(lines: List[str], minimum: int = 2, maximum: int = 3) -> List[str]:
    lines = [line.strip() for line in lines if line.strip()]
    if len(lines) < minimum:
        joined = " ".join(lines)
        sentences = [part.strip() for part in re.split(r"(?<=[.!?…])\s+", joined) if part.strip()]
        if len(sentences) > len(lines):
            lines = sentences
    return lines[:maximum]


def clean_ru_text(text: str, fallback: str) -> str:
    cleaned = _clean_common(text)
    lines = [line.strip(" -–—•*") for line in cleaned.split("\n") if line.strip()]
    if len(lines) < 2:
        cleaned = _clean_common(fallback)
        lines = [line.strip(" -–—•*") for line in cleaned.split("\n") if line.strip()]
    if len(lines) < 2:
        return ""
    headline = re.sub(r"\.+$", "", lines[0].strip()).strip()
    headline = re.sub(r"\s+", " ", headline)[:82].rstrip(" ,;:—-")
    paragraphs = _paragraphs_from_lines(lines[1:], minimum=2, maximum=3)
    if len(paragraphs) < 2:
        return ""
    paragraphs = [html.escape(p, quote=False) for p in paragraphs]
    link = (
        '<a href="https://yoursanctuary.ru/?utm_source=telegram&utm_medium=channel">'
        "yoursanctuary.ru</a>"
    )
    paragraphs[1] = paragraphs[1].rstrip(" .") + " " + link
    result = f"<b>{html.escape(headline, quote=False)}</b>\n\n" + "\n\n".join(paragraphs)
    if len(result) > 1024:
        room = 1024 - len(result)
        paragraphs[1] = paragraphs[1][: max(40, len(paragraphs[1]) + room - 1)].rstrip() + "…"
        result = f"<b>{html.escape(headline, quote=False)}</b>\n\n" + "\n\n".join(paragraphs)
    return result


def clean_en_title(text: str, fallback: str) -> str:
    title = _clean_common(text).replace("\n", " ").strip().strip('"').strip("«»")
    title = re.sub(r"\s+", " ", title)
    title = re.sub(r"\.+$", "", title).strip()
    if not title or len(title) < 8 or len(re.findall(r"[А-Яа-яЁё]", title)) > 0:
        title = fallback
    return title[:MAX_EN_TITLE].rstrip(" ,.;:")


def clean_en_text(text: str, fallback: str) -> str:
    cleaned = _clean_common(text)
    lines = [line.strip(" -–—•*") for line in cleaned.split("\n") if line.strip()]
    if len(lines) < 2:
        cleaned = _clean_common(fallback)
        lines = [line.strip(" -–—•*") for line in cleaned.split("\n") if line.strip()]
    paragraphs = _paragraphs_from_lines(lines, minimum=2, maximum=3)
    if not paragraphs or len(re.findall(r"[А-Яа-яЁё]", " ".join(paragraphs))) > 0:
        return fallback
    link = "[yoursanctuary.ru](https://yoursanctuary.ru/?utm_source=reddit&utm_medium=post)"
    if len(paragraphs) == 1:
        paragraphs.append("")
    paragraphs[1] = paragraphs[1].rstrip(" .") + " " + link
    body = "\n\n".join(p for p in paragraphs if p)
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
    return text[:max_len].rstrip(" ,.;:—-")


class ContentPipeline:
    def __init__(self, deepseek: DeepSeekClient):
        self.deepseek = deepseek
        self.last_error = ""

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
        )
        index = int(hashlib.sha1(seed.encode("utf-8")).hexdigest()[:8], 16) % len(RU_FALLBACKS)
        ru = _telegram_link(RU_FALLBACKS[index])
        en_title, en_body = EN_FALLBACKS[index]
        return BilingualPost(
            ru_text=clean_ru_text(ru, ru),
            en_title=clean_en_title(en_title, en_title),
            en_text=clean_en_text(en_body, f"{en_body}\n{REDDIT_LINK}"),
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
            or "A real screen from the quiet Yoursanctuary app."
        )
        user_prompt = (
            f"Тема вечера: {theme}\n"
            f"Маркетинговый угол: {angle['ru']}\n"
            f"Английское описание угла: {angle['en']}\n"
            f"Dribbble-референс: {reference.get('url', '')}\n"
            f"Рецепт света и материалов: {reference.get('recipe', '')}\n"
            f"Реальный экран приложения на кадре: {screen_description}\n\n"
            "Напиши русский текст для Telegram и английский заголовок с текстом "
            "для Reddit строго в этом маркетинговом угле. Два текста должны быть "
            "самостоятельными, но об одном и том же экране и одной философии. "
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
