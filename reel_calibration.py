"""Owner rejection calibration for independent Reel plan review. No model calls."""
from __future__ import annotations
import json
import logging
from pathlib import Path
from config import BASE_DIR

PATH = BASE_DIR / "agent" / "owner-calibration.json"
LOG = logging.getLogger("reel_calibration")


def load(path=PATH):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"schema": 1, "cases": []}
    if not isinstance(data, dict) or not isinstance(data.get("cases"), list):
        return {"schema": 1, "cases": []}
    return data


def prompt_block(kind="video", mode="story", limit=2, *, path=PATH):
    cases = [
        row for row in load(path).get("cases", [])
        if isinstance(row, dict) and row.get("kind") == kind and row.get("owner_verdict") == "rejected"
    ][-limit:]
    lines = []
    for row in cases:
        scores = row.get("reviewer_scores") if isinstance(row.get("reviewer_scores"), dict) else {}
        missed = ", ".join(str(x) for x in (row.get("missed") or []))
        reason = " ".join(str(row.get("calibration") or "").split())[:700]
        task = row.get("task_id") or row.get("id") or "?"
        lines.append(
            f"- {row.get('date', '')}, ролик {task}: рецензент поставил dramaturgy {scores.get('dramaturgy', '?')}, "
            f"владелец отклонил. Пропущено: {missed or 'не указано'}. {reason}"
        )
    if not lines:
        return ""
    ending = (
        "Этот отказ относится к story-режиму. В montage-режиме не требуй буквального сюжета, "
        "но проверяй эмоциональную дугу, мотив, смену состояния и самостоятельный финал; случайный набор красивых кадров недопустим."
        if mode == "montage" else
        "Визуальный ритм и красивое чередование кадров не заменяют причинную связность; проверяй causality_links и обязательный титр."
    )
    return (
        "Калибровка по отказам владельца (отрицательные примеры; не копируй их, применяй критерии строже):\n"
        + "\n".join(lines)
        + "\n" + ending
    )
