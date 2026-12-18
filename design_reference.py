"""Advisory MDS 3.0 cards for plan selection.

Only the index and the one selected card are read. Cards never add hard
production requirements, alter cuts, rights checks, budgets or receipts.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from config import BASE_DIR

REELS_DIR = BASE_DIR / "agent/design-system/v3/reels"
IMAGES_DIR = BASE_DIR / "agent/design-system/v3/images"
REEL_STYLE_PATH = REELS_DIR / "style/styles.json"

_STOP = {
    "это", "как", "для", "что", "чтобы", "без", "при", "под", "над", "или",
    "если", "есть", "нет", "все", "всю", "всех", "его", "её", "она", "они",
    "оно", "этот", "эта", "эти", "того", "также", "можно", "нужно", "должен",
    "должна", "должно", "близко", "после", "перед", "через", "только", "уже",
    "ещё", "еще", "более", "менее", "очень", "самый", "свой", "свою", "своё",
    "свои", "один", "одна", "одно", "два", "две", "три", "четыре", "пять",
    "the", "and", "for", "with", "from", "into", "onto", "that", "this",
    "these", "those", "are", "was", "were", "has", "have", "had", "not",
    "but", "you", "your", "its", "our", "their", "all", "any", "each",
    "one", "two", "three", "four", "five", "six", "seven", "eight", "nine",
    "owner", "brief", "task", "video", "photo", "reel", "reels", "image",
    "кадр", "кадры", "кадров", "план", "плана", "планов", "план монтажа",
    "поручение", "поручения", "владелец", "владельца", "обязательное",
    "обязательный", "тема", "темы", "сюжет", "сюжета", "история", "истории",
    "формат", "секунд", "секунды", "реклама", "рекламный", "органический",
    "ролик", "ролика", "фото", "изображение", "изображения", "текст", "титр",
    "продукт", "продуктовая", "связь", "финал", "эмоция", "эмоциональная",
    "цель", "цели", "объект", "объекты", "детали", "деталь", "композиция",
    "исходник", "исходники", "исходников", "материал", "материала", "сцена",
    "сцены", "сцену", "смена", "изменение", "состояние", "состояния",
}
_ROLE_MAP = {"opening": "hook", "bridge": "transition", "ending": "resolution"}


def _read_json(path: Path) -> Optional[Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return None


def _as_text(value: Any) -> str:
    if isinstance(value, str):
        return value
    if value is None:
        return ""
    if isinstance(value, dict):
        return " ".join(_as_text(v) for v in value.values())
    if isinstance(value, (list, tuple, set)):
        return " ".join(_as_text(v) for v in value)
    return str(value)


def _forms(word: str) -> set[str]:
    out = {word}
    if len(word) >= 4:
        out.add(word[:3])
    if len(word) >= 5:
        out.add(word[:4])
    return out


def _terms(text: str) -> set[str]:
    normalized = (text or "").casefold().replace("ё", "е")
    words = re.findall(r"[a-zа-я0-9]+", normalized)
    terms: set[str] = set()
    for word in words:
        if len(word) < 3 or word in _STOP:
            continue
        terms.update(_forms(word))
    return terms


def _score(query_terms: set[str], doc_terms: set[str]) -> int:
    return len(query_terms & doc_terms)


def _index(base: Path) -> List[Dict[str, Any]]:
    data = _read_json(base / "index.json")
    if not isinstance(data, list):
        return []
    return [row for row in data if isinstance(row, dict) and row.get("id") and row.get("file")]


def _load_selected(base: Path, row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    relative = Path(str(row["file"]))
    if relative.is_absolute() or ".." in relative.parts:
        return None
    card = _read_json(base / relative)
    if not isinstance(card, dict) or card.get("id") != row.get("id"):
        return None
    return card


def _pick(base: Path, mode: str, text: str) -> Optional[Dict[str, Any]]:
    query = _terms(text)
    if not query:
        return None
    best: Optional[Dict[str, Any]] = None
    best_score = 0
    for row in _index(base):
        if row.get("mode") != mode:
            continue
        doc_text = " ".join(
            _as_text(row.get(key)) for key in ("name", "kind", "arc", "event")
        )
        score = _score(query, _terms(doc_text))
        if score > best_score:
            best = row
            best_score = score
    if best is None or best_score <= 0:
        return None
    return _load_selected(base, best)


def _reel_style(card_id: str) -> Dict[str, Any]:
    styles = _read_json(REEL_STYLE_PATH)
    if not isinstance(styles, dict):
        return {}
    for row in styles.get("cards", []):
        if isinstance(row, dict) and row.get("id") == card_id:
            return {
                key: row.get(key)
                for key in ("profile", "grade", "y", "ink")
                if key in row
            }
    return {}


def _with_style(card: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if card is None:
        return None
    result = dict(card)
    result["style"] = _reel_style(str(card.get("id") or ""))
    return result


def select_reel_template(
    purpose: str,
    task: Any,
    observations: Any = "",
    *,
    plan_text: Any = "",
    template_id: Optional[str] = None,
    base: Optional[Path] = None,
) -> Optional[Dict[str, Any]]:
    """Pick one advisory Reel card after inspections, or allow a free scenario.

    An explicit owner choice of a card id takes precedence over the lexical
    recommendation. The card remains advisory for the planning and renderer.
    """
    root = base or REELS_DIR
    explicit = str(template_id or "").strip().upper()
    match = re.fullmatch(r"R(\d{1,2})", explicit)
    if match:
        explicit = f"R{int(match.group(1)):02d}"
    if explicit:
        for row in _index(root):
            if row.get("id") == explicit:
                card = _load_selected(root, row)
                if card is not None:
                    return _with_style(card)
    mode = "ad" if purpose == "ad" else "organic"
    text = _as_text(task) + " " + _as_text(observations) + " " + _as_text(plan_text)
    return _with_style(_pick(root, mode, text))


def select_image_template(
    purpose: str,
    task: Any,
    observations: Any = "",
    *,
    base: Optional[Path] = None,
) -> Optional[Dict[str, Any]]:
    """Pick one advisory photo card after inspections, or allow a free scenario."""
    mode = "ad" if purpose == "ad" else "organic"
    text = _as_text(task) + " " + _as_text(observations)
    return _pick(base or IMAGES_DIR, mode, text)


def reel_beats_by_role(template: Optional[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    beats: Dict[str, Dict[str, Any]] = {}
    if not isinstance(template, dict):
        return beats
    for beat in template.get("beats", []) or []:
        if not isinstance(beat, dict):
            continue
        role = _ROLE_MAP.get(str(beat.get("role")), str(beat.get("role")))
        if role in ("hook", "transition", "resolution") and role not in beats:
            beats[role] = beat
    return beats


def queries_for_missing_roles(
    template: Optional[Dict[str, Any]], missing_roles: Iterable[str]
) -> List[str]:
    beats = reel_beats_by_role(template)
    out: List[str] = []
    for role in ("hook", "transition", "resolution"):
        if role not in set(missing_roles):
            continue
        beat = beats.get(role)
        query = beat.get("query") if isinstance(beat, dict) else None
        if isinstance(query, str) and query.strip():
            out.append(query.strip())
    return list(dict.fromkeys(out))


def prompt_reference(template: Optional[Dict[str, Any]], kind: str) -> str:
    """Concise advisory block; examples are never refusal criteria."""
    if not isinstance(template, dict):
        return ""
    if kind == "video":
        beats = [
            {
                "role": beat.get("role"),
                "cue": beat.get("cue"),
                "query": beat.get("query"),
                "seconds_hint": beat.get("seconds_hint"),
            }
            for beat in (template.get("beats") or [])
            if isinstance(beat, dict)
        ]
        payload = {
            "id": template.get("id"),
            "name": template.get("name"),
            "arc": template.get("arc"),
            "beats": beats,
            "join": template.get("join"),
            "look": template.get("look"),
            "alt": template.get("alt"),
            "test": template.get("test"),
            "text_position_hint": template.get("text_position_hint"),
            "style": template.get("style") or {},
        }
        return (
            "\nСправочная карта MDS 3.0 для вдохновения (рекомендация, не эталон): "
            + json.dumps(payload, ensure_ascii=False)
            + ". Можно заменить сюжет, объекты, движение, позицию, профиль и цвет под реальные кадры; "
            "seconds_hint относится к примеру и не задаёт длительность. Если карта не подходит, "
            "собери свободный план. Карта не меняет формат вырезок, длительность, бюджет, права и подпись."
        )
    payload = {
        "id": template.get("id"),
        "name": template.get("name"),
        "event": template.get("event"),
        "frame": template.get("frame"),
        "vertical": template.get("vertical"),
        "layout_hints": template.get("layout_hints"),
        "crop_anchor": template.get("crop_anchor"),
        "color_grade": template.get("color_grade"),
    }
    return (
        "\nСправочная карта MDS 3.0 для вдохновения (рекомендация, не эталон): "
        + json.dumps(payload, ensure_ascii=False)
        + ". Можно заменить сцену, кроп, цвет и расположение под реальный кадр и бриф. "
        "Не копируй пример текста и не требуй предметы примера; сохраняй слова владельца. "
        "Если карта не подходит, действуй свободно."
    )
