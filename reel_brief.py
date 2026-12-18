"""Short owner Reels briefs expanded from agent/brief-templates.md defaults."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

DEFAULT_PLOT = "утренняя спешка"
DEFAULT_TITLE = "Куда ты спешишь?"
DEFAULT_CAPTION = "Куда ты весь день спешишь? Не знаю, я просто не могу остановиться"

_PREFIX = re.compile(r"(?is)^\s*(?:reels|рилс)\s*:\s*")
_MARKER = re.compile(
    r"(?iu)(?<![\w])(титр(?:\s+на\s+кадре)?(?:\s*\([^)]*\))?|подпись|сюжет)\s*:\s*"
)


@dataclass(frozen=True)
class ShortReelBrief:
    prompt: str
    plot: str
    title: str
    caption: str
    supplied_plot: bool
    supplied_title: bool
    supplied_caption: bool


def _unquote(value: str) -> str:
    text = value.strip()
    for left, right in (("«", "»"), ("“", "”"), ('"', '"'), ("'", "'")):
        if len(text) >= 2 and text.startswith(left) and text.endswith(right):
            return text[1:-1].strip()
    return text


def _plot(value: str) -> str:
    text = value.strip()
    return text.rstrip(" .;:\n\t")


def _title(value: str) -> str:
    text = value.strip()
    while text.endswith((".", ";")):
        text = text[:-1].rstrip()
    return _unquote(text)


def _fields(body: str) -> dict[str, str]:
    markers = []
    for match in _MARKER.finditer(body):
        kind = match.group(1).casefold()
        kind = "титр" if kind.startswith("титр") else kind
        markers.append((match.start(), match.end(), kind))
    fields: dict[str, str] = {}
    for position, (_, end, kind) in enumerate(markers):
        stop = markers[position + 1][0] if position + 1 < len(markers) else len(body)
        fields.setdefault(kind, body[end:stop].strip())
    fields["_plot_before"] = body[:markers[0][0]].strip() if markers else body.strip()
    return fields


def _expanded(plot: str, title: str, caption: str) -> str:
    return (
        "Рекламный Reels, 8–12 секунд, 2–8 планов, без публикации.\n"
        f"Сюжет: {plot}.\n"
        f"Титр на кадре (обязателен, читаемый на мобильном): «{title}».\n"
        f"Подпись: {caption}\n"
        "Продуктовая связь: в финале название «Твое пространство» кириллицей.\n"
        "Эмоция: определи по сюжету, титру и подписи; сохрани одну ясную эмоцию и самостоятельный финал.\n"
        "Если после двух поисковых циклов связный сюжет на стоках не собирается, допустим атмосферный монтаж: одна ясная эмоция, объявленный мотив, видимый переход состояния и самостоятельный финал; титр, продукт и формат сохраняются.\n"
        "Поиск: по смысловым темам и открытым бесплатным источникам с прямой загрузкой по официальным ссылкам; не повторять отклонённые наборы.\n"
        "Без CTA и ссылок в подписи; без публикации."
    )


def parse_short_reel_brief(text: str) -> Optional[ShortReelBrief]:
    """Return an expanded brief only for the ``Reels:``/``Рилс:`` short form."""
    raw = str(text or "")
    prefix = _PREFIX.match(raw)
    if not prefix:
        return None
    body = raw[prefix.end():].strip()
    fields = _fields(body)
    plot = _plot(fields.get("сюжет") or fields.get("_plot_before") or "") or DEFAULT_PLOT
    title = _title(fields.get("титр") or "") or DEFAULT_TITLE
    caption = _unquote(fields.get("подпись") or "") or DEFAULT_CAPTION
    return ShortReelBrief(
        prompt=_expanded(plot, title, caption),
        plot=plot,
        title=title,
        caption=caption,
        supplied_plot=bool(fields.get("сюжет") or fields.get("_plot_before")),
        supplied_title=bool(fields.get("титр")),
        supplied_caption=bool(fields.get("подпись")),
    )


def requested_reel_title(text: str) -> Optional[str]:
    """Read an explicit title, including the expanded or long-portrait form."""
    fields = _fields(str(text or ""))
    value = _title(fields.get("титр") or "")
    return value or None
