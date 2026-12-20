"""План поиска и монтажа нового Reels по поручению владельца."""
from __future__ import annotations

import json
import re
from collections import Counter
from typing import Any, TypedDict

from ai_client import DeepSeekError, ModelRouter, TokenBudgetExceeded
from operator_contract import load_contract


class Scene(TypedDict):
    role: str
    cue: str
    query: str
    seconds_hint: int
    subjects: list[str]
    setting: list[str]
    exclude: list[str]
    people: bool


def shot_scenes(scenes: list[Scene], count: int) -> list[Scene]:
    """В коротком монтаже сохраняем начало и финал, в длинном делим сцены на планы."""
    return [scenes[round(i * (len(scenes) - 1) / (count - 1))] for i in range(count)]


def edit_plan(shots: list[Scene]) -> list[dict[str, float]]:
    counts = Counter(s["role"] for s in shots)
    weights = [s["seconds_hint"] / counts[s["role"]] for s in shots]
    return [{"weight": weight, "start_fraction": 0.15} for weight in weights]


def scene_search(shots: list[Scene], attempt: int, available: list[str]) -> tuple[list[str], dict[str, Scene]]:
    """Повторяем поиск для недостающих планов. Сохраняем связь запроса со сценой."""
    required = Counter(s["role"] for s in shots)
    missing = required - Counter(available)
    original = {s["query"]: s for s in shots}
    queries: list[str] = []
    scenes: dict[str, Scene] = {}
    for index, (query, scene) in enumerate(original.items()):
        count = (missing or required)[scene["role"]]
        if not count:
            continue
        if attempt:
            terms = scene["subjects"]
            context = scene["setting"] or [w for w in query.split() if w not in terms] or query.split()
            for offset in range(len(terms)):
                subject = terms[(index + attempt - 1 + offset) % len(terms)]
                variant = f"{subject} {context[0]}"
                if subject != context[0] and variant not in original and variant not in scenes:
                    query = variant
                    break
        scenes[query] = scene
        queries.extend([query] * count)
    return queries, scenes


ROLES = {
    "opening": "Первый видимый жест или движение сразу раскрывает тему.",
    "bridging": "Переход через связанную деталь, смену масштаба или продолжение движения.",
    "ending": "Самостоятельный финал с видимым изменением состояния.",
}

SYSTEM = """Ты режиссёр коротких вертикальных Reels проекта «Твое пространство».
Составь выполнимый план из трёх сцен для поиска реальных стоковых видео. Верни JSON.
Соблюдай тему, порядок событий, обязательные объекты и запреты владельца во всех сценах.
Если задана жизненная ситуация, передай эмоциональный подтекст через узнаваемое действие
и его последствия. Избегай метафорических перебивок и смены героев. Если заказан пейзаж,
передай эмоцию через свет и движение в самом пейзаже, без посторонних людей и предметов.
Для свободной темы придумай одну узнаваемую жизненную ситуацию с эмоциональным подтекстом.
Удерживай общую локацию, сезон, время суток и свет, кроме явно заданных переходов.
Каждый query выполняется отдельно. В каждом повтори ключевой объект и важные условия,
включая время суток. Варьируй действие, деталь или крупность. Самые важные слова ставь
первыми. Используй короткую английскую фразу, отделяя слова пробелом.
Крупность, стиль и работу камеры указывай только в cue. Не включай запрещённые объекты,
абстракции и отрицания в запросы. Каждый кадр должен существовать
как отдельная стоковая съёмка. Распредели секунды по заданной длине, по умолчанию 12.
Титр передаёт ощущение одной естественной короткой русской фразой, без длительности,
пересказа задания и технических слов. Вторую строку оставляй пустой, если её не просили.
Сток фильтруется по двум общим спискам английских слов. Для subjects подбери от 1 до 6 точных
названий главного объекта и синонимов. Каждое слово само по себе должно
однозначно указывать на тему. Исключи абстракции, настроение, фон и свет из subjects.
В setting укажи варианты одного явно требуемого условия света или сезона, общего для
всего ролика. Если оно меняется или не задано, верни []. Для «сосны зимой» подходят
subjects=["pine","pines","conifer","evergreen"], setting=["winter","snow","snowy","frost"].
Каждый query должен включать слово из subjects и при наличии слово из setting.
Ставь people=true только в сцене с людьми."""


def _object(properties: dict[str, Any]) -> dict[str, Any]:
    return {"type": "object", "properties": properties,
            "required": list(properties), "additionalProperties": False}


QUERY_PATTERN = r"^[a-z]+( [a-z]+)+$"
CAMERA_TERMS = re.compile(r"\b(?:(?:wide|medium|long|macro) shot|close ?up|slow motion|vertical|cinematic|footage)\b")
WORDS = {"type": "array", "items": {"type": "string", "pattern": "^[a-z]+$"}, "maxItems": 8}
SCENE_SCHEMA = _object({
    "cue": {"type": "string", "pattern": "^[А-Яа-яЁё].+", "description": "Коротко по-русски опиши видимое действие и крупность."},
    "query": {"type": "string", "pattern": QUERY_PATTERN,
              "description": "Поиск на стоке. Предмет и конкретное действие или деталь через пробел. Без типа плана."},
    "people": {"type": "boolean", "description": "Нужны ли люди в кадре по замыслу. Для чистого пейзажа false."},
    "seconds_hint": {"type": "integer", "minimum": 1, "maximum": 18,
                     "description": "Желаемая длительность сцены в секундах."},
    "exclude": {**WORDS, "description": "Запрещённые объекты и уже завершённые действия. Английские слова для исключения клипов или []."},
})
SCHEMA = _object({
    "setting_source": {"type": "string", "description": "Одно слово из поручения о свете, времени суток или сезоне на исходном языке. Без перевода. Если не задано, пустая строка."},
    "concept": {"type": "string", "description": "Общий замысел и эмоциональная перемена одной фразой."},
    "subjects": {**WORDS, "minItems": 1, "description": "Альтернативные названия ключевого объекта на английском. Одно из них обязательно в каждом клипе."},
    "setting": {**WORDS, "description": "Синонимы одного обязательного условия света, времени суток или сезона на английском. Если не задано, пустой список."},
    **{role: {"$ref": "#/$defs/scene"} for role in ROLES},
    "visual_title": {"type": "string", "description": "Титр на русском, 1–5 слов. Пусто при запрете текста."},
    "visual_subtitle": {"type": "string", "description": "Подзаголовок до 6 слов или пустая строка."},
    "brand_connection": {"type": "string", "description": "Связь с продуктом для рекламы, иначе пустая строка."},
})
SCHEMA["$defs"] = {"scene": SCENE_SCHEMA}


def _words(words: Any) -> list[str]:
    if not isinstance(words, list) or len(words) > 8 or not all(
        isinstance(w, str) and re.fullmatch(r"[a-z]+", w) for w in words
    ):
        raise ValueError("Укажи короткие списки отдельных английских слов.")
    return list(dict.fromkeys(words))


def _parse_plan(text: str, prompt: str) -> dict[str, Any]:
    data = json.loads(text)
    if not isinstance(data, dict) or data.keys() != SCHEMA["properties"].keys():
        raise ValueError("Верни все поля сценария по схеме.")
    subjects, setting = _words(data.pop("subjects")), _words(data.pop("setting"))
    source = data.pop("setting_source")
    if not isinstance(source, str):
        raise ValueError("Верни цитату об условиях съёмки или пустую строку.")
    source = source.casefold().removeprefix("поручение владельца:").strip(" «».")
    if not source or (source not in prompt.casefold() and source not in setting):
        setting = []
    if not subjects:
        raise ValueError("Укажи главный объект.")
    fields = {key: value for key, value in data.items() if key not in ROLES}
    if not all(isinstance(v, str) for v in fields.values()) or not fields["concept"].strip():
        raise ValueError("Заполни замысел и используй строки для текстовых полей.")

    scenes: list[Scene] = []
    for role in ROLES:
        row = data[role]
        if not isinstance(row, dict) or row.keys() != SCENE_SCHEMA["properties"].keys():
            raise ValueError(f"Заполни все поля сцены {role}.")
        cue, query, seconds = row["cue"], row["query"], row["seconds_hint"]
        if not isinstance(cue, str) or not re.match(r"^[А-Яа-яЁё].+", cue) or type(seconds) is not int or not 1 <= seconds <= 18:
            raise ValueError(f"Для {role} нужны описание и целая длительность от 1 до 18.")
        query = " ".join(query.lower().split()) if isinstance(query, str) else ""
        if len(query) > 90 or len(query.split()) > 8 or not re.fullmatch(QUERY_PATTERN, query):
            raise ValueError(f"Для {role} нужны 2–8 английских слов без пунктуации.")
        terms = CAMERA_TERMS.sub("", query).split()
        if len(terms) >= 2:
            query = " ".join(terms)
        if type(row["people"]) is not bool:
            raise ValueError("Укажи, нужны ли люди в кадре.")
        required = set(subjects + setting + query.split())
        exclude = [word for word in _words(row["exclude"]) if word not in required]
        scenes.append(Scene(role=role, cue=cue.strip(), query=query, seconds_hint=seconds,
                            subjects=subjects, setting=setting, exclude=exclude, people=row["people"]))
    queries = [scene["query"] for scene in scenes]
    if len(set(queries)) != len(queries):
        raise ValueError("Для трёх сцен нужны разные поисковые фразы.")
    return {**fields, "scenes": scenes, "stock_queries": queries, "kind": "video",
            "aspect": "9:16", "complex": False, "needs_text_caption": True}


def plan_reel(prompt: str, router: ModelRouter, signals: dict[str, Any], hint: str = "") -> dict[str, Any]:
    """Один вызов маршрутизатора и одна повторная попытка при ошибке формата."""
    roles = "\n".join(f"{role} — {description}" for role, description in ROLES.items())
    system = load_contract().prompt(f"{SYSTEM}\n{roles}\n{hint}", "3")
    task = "Поручение владельца: " + prompt
    if signals:
        task += "\nФактические сигналы Reels: " + json.dumps(signals, ensure_ascii=False)
    task += (
        "\nВерни три разных сцены. В query пиши обычные английские слова через пробел. "
        "Предпочтительны 2–4 слова. Никогда не склеивай слова. "
        'Для чая достаточно subjects=["tea"], запросы "tea leaves", "pouring tea", "tea cup". '
        "В ending исключи завершённое действие из bridging через exclude, если действие сменилось. "
        "Закат, рассвет, ночь, снег из поручения относятся к setting, не к subjects. "
        "Если их или других условий света и сезона нет, setting=[]. "
        "Оставь подзаголовок пустым, если его не заказали."
    )
    correction = ""
    for _ in range(2):
        try:
            response = router.complete("route", system, task + correction, response_schema=SCHEMA, max_tokens=900)
        except TokenBudgetExceeded:
            raise
        except DeepSeekError:
            raise RuntimeError("Не удалось получить сценарий. Попробуйте ещё раз позже.") from None
        try:
            return {**_parse_plan(response.text, prompt), "reel_signals": signals}
        except json.JSONDecodeError:
            correction = "\nВерни только корректный JSON по схеме."
        except ValueError as error:
            correction = "\n" + str(error)
    raise RuntimeError("Не удалось составить три разные сцены. Уточните тему и повторите запрос.")
