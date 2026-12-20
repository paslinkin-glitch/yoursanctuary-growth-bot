"""Fail-closed adapter for the owner's immutable OPERATOR.md."""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

MANIFEST_PATH = Path(__file__).resolve().parent / "agent" / "OPERATOR.md"
# Only the owner's newer explicit architectural choices override the old runtime references.
RUNTIME_NOTE = (
    "Актуальное техническое решение владельца: запуск по команде Telegram без "
    "часового расписания; существующий DeepSeek и временный режим ручной визуальной оценки согласно §6 при отключённом Cloudflare. Не подключать "
    "новые платные API. Художественные требования, запреты и правила допуска "
    "OPERATOR.md сохраняются. Недоступную функцию не имитировать."
)

@dataclass(frozen=True)
class Contract:
    sha256: str
    sections: dict[str, str]

    def prompt(self, base: str, *keys: str) -> str:
        return (
            base + "\n\n" + RUNTIME_NOTE +
            "\nОбязательные дословные разделы действующего регламента (приоритет над сокращенным промптом):\n" +
            "\n\n".join(self.sections[k] for k in keys)
        )

@lru_cache(maxsize=1)
def load_contract() -> Contract:
    raw = MANIFEST_PATH.read_bytes()
    document = raw.decode("utf-8")
    sections = {}
    pattern = r"(?m)^#{2,3} (\d+(?:\.\d+)?)(?:[.–—\s])"
    matches = list(re.finditer(pattern, document))
    for i, match in enumerate(matches):
        key = match.group(1)
        if key in sections:
            raise RuntimeError("Повтор раздела в OPERATOR.md: " + key)
        end = matches[i + 1].start() if i + 1 < len(matches) else len(document)
        sections[key] = document[match.start():end].strip()
    required = {"1", "3", "4", "5.1", "6", "6.1", "7", "8", "9"}
    if not required <= sections.keys() or any(len(sections[k]) < 100 for k in required):
        raise RuntimeError("OPERATOR.md отсутствует или неполон: производство запрещено")
    return Contract(hashlib.sha256(raw).hexdigest(), sections)

# Owner-approved photo rule: a no-title exception must be explicit in the owner's command.
def photo_no_text_exception(prompt: str) -> str:
    raw=str(prompt or "")
    # Общий предлог в перечислении «без людей, музыки и титров».
    other = r"(?:людей|человека|персонажей|лиц|музыки|звука|голоса|речи|озвучки|логотипов|бренда)"
    listing = rf"(?:{other}(?:\s*,\s*|\s+(?:и|или)\s+))*"
    m=re.search(rf"(?iu)\b(?:без\s+{listing}(?:(?:каких[- ]либо|любых|всяких)\s+)?(?:текста|надпис(?:и|ей)|типографики|титр(?:а|ов)|заголовк(?:а|ов))|никак(?:ого|их|ой)\s+(?:текста|надписей|типографики|титров|заголовков)|не\s+(?:добавляй(?:те)?|накладывай(?:те)?|используй(?:те)?|пиши(?:те)?)\s+(?:на\s+(?:фото|изображении|картинке)\s+)?(?:текст|надписи|типографику|титры|заголовок))\b",raw)
    if not m:return ""
    # A request to omit only the chat caption is not permission to omit the visual title.
    if re.match(r"(?iu)\s+(?:в\s+подписи|под\s+(?:фото|изображением)|в\s+(?:сообщении|описании))",raw[m.end():]):return ""
    return m.group(0)

def photo_title_valid(value: str) -> bool:
    t=" ".join(str(value or "").split())
    return bool(t and len(t)<=60 and len(t.split())<=6 and re.search(r"[А-Яа-яЁё]",t) and
        not re.search(r"(?iu)смени\s+мир\s+свайпом|yoursanctuary|медитаци|терапи|психоанализ",t) and
        t.casefold().strip("«»\". !?") not in {"титр","заголовок","название","твое пространство","твоё пространство"})

def text_gate_passed(result) -> bool:
    """No technical-only pass when the actual AI reviewer is absent or failed."""
    review = result.checks.get("ai_qa", {})
    return result.passed and review.get("status") == "pass" and not review.get("issues")

def media_blocker(router) -> str:
    """The current runner cannot prove the full §6/6.1/7 gate.
    Never silently substitute a four-frame preview or technical check for it.
    """
    prefix="Модель не видит медиа; " if not getattr(router,"has_vision_model",False) else "Обычная модель не поддерживает полный визуальный допуск; "
    return (prefix+"не подтверждён полный независимый допуск медиа: "
            "лицензии и история источников, контроль точного файла и доставка по §4–7 манифеста")
