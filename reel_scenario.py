"""План поиска и монтажа нового Reels по поручению владельца."""
from __future__ import annotations

import json
import re
from typing import Any, TypedDict

from ai_client import DeepSeekError, ModelRouter, TokenBudgetExceeded
from operator_contract import load_contract
from reel_control import shot_count


class Scene(TypedDict):
    role: str
    cue: str
    query: str
    fallback_query: str
    seconds_hint: int
    subjects: list[str]
    context: list[str]
    setting: list[str]
    exclude: list[str]
    people: bool


def edit_plan(shots: list[Scene]) -> list[dict[str, float]]:
    return [{"weight": s["seconds_hint"], "start_fraction": 0.15} for s in shots]


def _retry_query(scene: Scene, used: set[str], *, broaden: bool) -> str:
    """В последнем поиске убираем детали из запроса, сохраняя проверку условий по описанию."""
    subjects, context = scene["subjects"], scene["context"]
    fallback = scene["fallback_query"].split()
    for group in (subjects, context):
        if group and not set(group).intersection(fallback):
            fallback.append(group[0])
    variants = [" ".join(fallback)]
    details = context or scene["setting"] or [w for w in scene["query"].split() if w not in subjects]
    variants.extend(f"{subject} {detail}" for detail in details for subject in subjects if subject != detail)
    if broaden:
        variants.sort(key=lambda query: len(query.split()))
        variants.extend(subjects)
    return next((q for q in variants if q not in used), scene["query"])


def scene_search(shots: list[Scene], attempt: int, available: list[str],
                 searched: set[str] | None = None) -> tuple[list[str], dict[str, Scene]]:
    """Ищем только недостающие планы. Если хронометража мало, ищем замены."""
    missing = [s for s in shots if s["role"] not in available]
    used = {s["query"] for s in shots} | (searched or set())
    scenes: dict[str, Scene] = {}
    for scene in missing or shots:
        query = _retry_query(scene, used, broaden=attempt >= 2) if attempt else scene["query"]
        used.add(query)
        scenes[query] = scene
    return list(scenes), scenes


ROLES = {
    "opening": "Первый видимый жест или движение сразу раскрывает тему.",
    "bridging": "Переход через связанную деталь, смену масштаба или продолжение движения.",
    "ending": "Самостоятельный финал с видимым изменением состояния.",
}

SYSTEM = """Ты режиссёр коротких вертикальных Reels проекта «Твое пространство».
Составь индивидуальный выполнимый план для поиска реальных стоковых видео.
Не используй архивные карточки R01–R12, их сюжеты, стиль и поисковые фразы; работай по поручению владельца.
Предпочитай естественный кинематографический свет, мягкий контраст, сохранённые детали теней и светов, реалистичные цвета; не ищи клипы с искусственным HDR, стоковым глянцем или сильными декоративными фильтрами. Каждое поле сцены — один
отдельный клип. Следуй теме, порядку событий, обязательным объектам и запретам владельца.
Покажи узнаваемую жизненную ситуацию и эмоциональную перемену через жест и его последствие.
Не требуй совпадения лиц разных актёров. Если возможно, покажи героев
целиком в одном плане. В остальных покажи связанные детали, силуэты или следы действия
в том же месте. Не меняй состав героев. Сохрани явно заданные действия.
В пейзаже передавай эмоцию через свет, движение и смену масштаба, без лишних героев.
Сохраняй место и время действия, если их изменение не заказали. Не придумывай сезон или время суток.
Различай соседние планы по видимому событию или детали. В финале покажи результат.
Ищи каждый клип независимо. Пиши короткие разные фразы по 2–5 отдельных английских слов.
Предмет и действие ставь первыми, без терминов камеры и отрицаний. Повтори нужные условия.
Для пары на пляже разделяй объект и место:
subject="couple", subject_synonym="lovers", context="beach", context_synonym="shore", query="couple walking beach".
Руки и пляж не синонимы пары. Для отдельного плана волн допустим другой главный объект.
Для «закрывает ноутбук» subject="laptop", context="closing".
Второстепенные детали оставляй только в query. Не делай придуманные детали обязательными.
Распредели секунды по длительности брифа, по умолчанию 12. Титр — короткая естественная
русская фраза без технических слов. Подзаголовок только по просьбе владельца."""


def _object(properties: dict[str, Any]) -> dict[str, Any]:
    return {"type": "object", "properties": properties,
            "required": list(properties), "additionalProperties": False}


QUERY_PATTERN = r"^[a-z]+( [a-z]+)+$"
CAMERA_TERMS = re.compile(r"\b(?:(?:wide|medium|long|macro) shot|close ?up|slow motion|vertical|cinematic|footage)\b")
WORDS = {"type": "array", "items": {"type": "string", "pattern": "^[a-z]+$"}, "maxItems": 8}
OPTIONAL_WORD = {"type": "string", "pattern": "^[a-z]*$"}
SCENE_SCHEMA = _object({
    "cue": {"type": "string", "pattern": "^[А-Яа-яЁё].+", "description": "Коротко по-русски опиши видимое действие и крупность."},
    "query": {"type": "string", "pattern": QUERY_PATTERN,
              "description": "Поиск на стоке. Предмет и конкретное действие или деталь через пробел. Без типа плана."},
    "fallback_query": {"type": "string", "pattern": "^[a-z]+ [a-z]+$",
                       "description": "Два ключевых слова для той же сцены."},
    "subject": {**WORDS["items"], "description": "Главный конкретный объект этого плана. Одно английское слово."},
    "subject_synonym": {**OPTIONAL_WORD, "description": "Точный синоним объекта или пустая строка. Не действие и не деталь."},
    "context": {**OPTIONAL_WORD, "description": "Слово из query, только если второе условие обязательно по брифу (место, объект или действие). Иначе пустая строка."},
    "context_synonym": {**OPTIONAL_WORD, "description": "Точный синоним context или пустая строка."},
    "people": {"type": "boolean", "description": "Допустимы люди, включая руки и силуэты. Для чистого пейзажа false."},
    "seconds_hint": {"type": "integer", "minimum": 1, "maximum": 18,
                     "description": "Желаемая длительность сцены в секундах."},
    "exclude": {**WORDS, "description": "Запрещённые объекты и уже завершённые действия. Английские слова для исключения клипов или []."},
})
PLAN_FIELDS = {
    "setting_source": {"type": "string", "description": "Одно слово из поручения о свете, времени суток или сезоне на исходном языке. Без перевода. Если не задано, пустая строка."},
    "concept": {"type": "string", "description": "Общий замысел и эмоциональная перемена одной фразой."},
    "setting": {**WORDS, "description": "Синонимы одного обязательного условия света, времени суток или сезона на английском. Если не задано, пустой список."},
    "visual_title": {"type": "string", "description": "Титр на русском, 1–5 слов. Пусто при запрете текста."},
    "visual_subtitle": {"type": "string", "description": "Подзаголовок до 6 слов или пустая строка."},
    "brand_connection": {"type": "string", "description": "Связь с продуктом для рекламы, иначе пустая строка."},
}


def _schema(roles: tuple[str, ...]) -> dict[str, Any]:
    schema = _object({**PLAN_FIELDS, **{role: {"$ref": "#/$defs/scene"} for role in roles}})
    schema["$defs"] = {"scene": SCENE_SCHEMA}
    return schema


SCHEMA = _schema(tuple(ROLES))


def _words(words: Any) -> list[str]:
    if not isinstance(words, list) or len(words) > 8 or not all(
        isinstance(w, str) and re.fullmatch(r"[a-z]+", w) for w in words
    ):
        raise ValueError("Укажи короткие списки отдельных английских слов.")
    return list(dict.fromkeys(words))


def _alternatives(row: dict[str, Any], key: str) -> list[str]:
    """Синоним дополняет условие, каждое условие проверяется отдельно."""
    term, synonym = row[key], row[f"{key}_synonym"]
    if term == "" and key == "context" and synonym == "":
        return []
    return _words([term] if synonym == "" else [term, synonym])


def _search_phrase(raw: Any, role: str) -> str:
    query = " ".join(raw.lower().split()) if isinstance(raw, str) else ""
    if len(query) > 90 or len(query.split()) > 8 or not re.fullmatch(QUERY_PATTERN, query):
        raise ValueError(f"Для {role} нужны 2–8 английских слов без пунктуации.")
    terms = CAMERA_TERMS.sub("", query).split()
    return " ".join(terms) if len(terms) >= 2 else query


def _parse_plan(text: str, prompt: str, roles: tuple[str, ...]) -> dict[str, Any]:
    data = json.loads(text)
    if not isinstance(data, dict) or data.keys() != PLAN_FIELDS.keys() | set(roles):
        raise ValueError("Верни все поля сценария по схеме.")
    setting = _words(data.pop("setting"))
    source = data.pop("setting_source")
    if not isinstance(source, str):
        raise ValueError("Верни цитату об условиях съёмки или пустую строку.")
    source = source.casefold().removeprefix("поручение владельца:").strip(" «».")
    if not source or source not in prompt.casefold():
        setting = []
    fields = {key: value for key, value in data.items() if key not in roles}
    if not all(isinstance(v, str) for v in fields.values()) or not fields["concept"].strip():
        raise ValueError("Заполни замысел и используй строки для текстовых полей.")

    scenes: list[Scene] = []
    for role in roles:
        row = data[role]
        if not isinstance(row, dict) or row.keys() != SCENE_SCHEMA["properties"].keys():
            raise ValueError(f"Заполни все поля сцены {role}.")
        cue, seconds = row["cue"], row["seconds_hint"]
        if not isinstance(cue, str) or not re.match(r"^[А-Яа-яЁё].+", cue) or type(seconds) is not int or not 1 <= seconds <= 18:
            raise ValueError(f"Для {role} нужны описание и целая длительность от 1 до 18.")
        query = _search_phrase(row["query"], role)
        fallback = _search_phrase(row["fallback_query"], role)
        if type(row["people"]) is not bool:
            raise ValueError("Укажи, нужны ли люди в кадре.")
        subjects, context = _alternatives(row, "subject"), _alternatives(row, "context")
        if set(subjects).intersection(context):
            raise ValueError(f"Для {role} раздели основной объект и обязательное окружение.")
        required = set(subjects + context + setting + query.split())
        exclude = [word for word in _words(row["exclude"]) if word not in required]
        scenes.append(Scene(role=role, cue=cue.strip(), query=query, fallback_query=fallback, seconds_hint=seconds,
                            subjects=subjects, context=context, setting=setting, exclude=exclude, people=row["people"]))
    queries = [scene["query"] for scene in scenes]
    if len(set(queries)) != len(queries):
        raise ValueError("Для каждого плана нужна отдельная поисковая фраза.")
    return {**fields, "scenes": scenes, "stock_queries": queries, "kind": "video",
            "aspect": "9:16", "complex": False, "needs_text_caption": True}


def plan_reel(prompt: str, router: ModelRouter, signals: dict[str, Any], hint: str = "",
              *, revision: str = "") -> dict[str, Any]:
    """Один вызов маршрутизатора и одна повторная попытка при ошибке формата."""
    count = shot_count(prompt)
    count = 3 if count is None else count
    if not 2 <= count <= 8:
        raise RuntimeError("Укажите 2–8 планов для ролика.")
    bridges = tuple("bridging" if i == 1 else f"bridging_{i}" for i in range(1, count - 1))
    roles = ("opening", *bridges, "ending")
    schema = SCHEMA if count == 3 else _schema(roles)
    directions = "\n".join(f"{role} — {ROLES[role.split('_')[0]]}" for role in roles)
    system = load_contract().prompt(f"{SYSTEM}\n{directions}\n{hint}", "3")
    task = "Поручение владельца: " + prompt
    if revision:
        task += "\n" + revision
    if signals:
        task += "\nФактические сигналы Reels: " + json.dumps(signals, ensure_ascii=False)
    task += f"\nПланов ровно {count}. Порядок: {', '.join(roles)}. Разные действия или детали в каждом плане."
    correction = ""
    for _ in range(2):
        try:
            response = router.complete("route", system, task + correction, response_schema=schema,
                                       max_tokens=900 + max(0, count - 3) * 180)
        except TokenBudgetExceeded:
            raise
        except DeepSeekError:
            raise RuntimeError("Не удалось получить сценарий. Попробуйте ещё раз позже.") from None
        try:
            return {**_parse_plan(response.text, prompt, roles), "reel_signals": signals}
        except json.JSONDecodeError:
            correction = "\nВерни только корректный JSON по схеме."
        except ValueError as error:
            correction = "\n" + str(error)
    raise RuntimeError("Не удалось составить сценарий из разных сцен. Уточните тему и повторите запрос.")
