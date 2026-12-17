"""Реальный авто-QA для текста, фото и видео (без самозаполненных JSON-заглушек)."""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from PIL import Image, ImageFilter, ImageStat

from ai_client import DeepSeekError, ModelRouter, TokenBudgetExceeded, extract_json_object
from operator_contract import load_contract
from content_pipeline import EMOJI_RE, TONE_BANNED_RU
from creative_studio.video_qc import qc as run_video_qc
from media_pipeline import extract_contact_sheet, file_sha256
from stock_media import OWNER_REJECTED_SHA256

log = logging.getLogger(__name__)

OBSOLETE_BRAND_RE = re.compile(r"смени\s+мир\s+свайпом", re.IGNORECASE)
LIBRARY_URL_RE = re.compile(r"chatgpt\.com/library", re.IGNORECASE)

TEXT_QA_SYSTEM = (
    "Ты — независимый редактор контроля качества (QA) бренда «Твое пространство» (yoursanctuary.ru).\n"
    "Оцени черновик по поручению владельца. Проверь:\n"
    "1) Выполнено ли поручение по смыслу и формату;\n"
    "2) Нет ли терминов медитации, терапии, лечения, психоанализа, агрессивных CTA, эмодзи или старого слогана;\n"
    "3) Текст живой, естественный, без воды и штампов.\n"
    "В issues включай только конкретные нарушения поручения или регламента, которые действительно требуют исправления; не добавляй необязательные вкусовые замечания. Название «Твое пространство» само по себе не является запрещенным слоганом. Принятый текст должен иметь passed=true и issues=[].\n"
    'Верни строго JSON: {"passed": true/false, "score": 1-10, "issues": ["..."], "fix_hint": "..."}'
)

VISION_QA_SYSTEM = (
    "Ты — независимый визуальный QA-рецензент.\n"
    "Осмотри изображение (или 4-кадровый контакт-лист видео) и проверь:\n"
    "1) Нет ли водяных знаков стоков, чужих логотипов, дефектов кропа или обрезанного текста;\n"
    "2) Читаем ли текст (если присутствует) и выдержана ли эстетика тихого кино/минимализма;\n"
    "3) Подходит ли материал под запрос владельца.\n"
    'Верни строго JSON: {"passed": true/false, "score": 1-10, "watermarks": false, "issues": ["..."], "fix_hint": "..."}'
)


@dataclass
class QAResult:
    passed: bool
    kind: str
    checks: Dict[str, Any] = field(default_factory=dict)
    issues: List[str] = field(default_factory=list)
    fix_hint: str = ""
    artifact_sha256: str = ""


def deterministic_text_checks(text: str, *, max_chars: int = 3700) -> List[str]:
    issues: List[str] = []
    clean = (text or "").strip()
    if not clean:
        return ["Текст пустой"]
    length=len(clean.encode("utf-16-le"))//2 if max_chars<=600 else len(clean)
    if length > max_chars:
        issues.append(f"Превышен лимит длины ({length} > {max_chars})")
    if EMOJI_RE.search(clean):
        issues.append("Обнаружены эмодзи (запрещено стилем)")
    if OBSOLETE_BRAND_RE.search(clean):
        issues.append("Обнаружен устаревший слоган")
    if LIBRARY_URL_RE.search(clean):
        issues.append("Обнаружена закрытая ссылка chatgpt.com/library")
    low = clean.lower()
    for term in TONE_BANNED_RU:
        if term in low:
            issues.append(f"Запрещённая лексика: {term}")
            break
    return issues


def audit_text(
    prompt: str,
    draft_text: str,
    router: Optional[ModelRouter],
    *,
    max_chars: int = 3700,
) -> QAResult:
    issues = deterministic_text_checks(draft_text, max_chars=max_chars)
    checks: Dict[str, Any] = {
        "deterministic": {"passed": not issues, "issues": list(issues), "chars": len((draft_text or "").strip())},
        "ai_qa": {"status": "skipped"},
    }
    fix_hint = "; ".join(issues)

    if router and router.has_text_model and not issues:
        try:
            res = router.complete(
                "qa_text",
                load_contract().prompt(TEXT_QA_SYSTEM, "3"),
                f"Поручение владельца: {prompt[:600]}\n\nЧерновик:\n{draft_text[:2500]}",
                temperature=0.1,
                response_json=True,
            )
            data = extract_json_object(res.text)
            ai_passed = data.get("passed") is True
            score = int(data.get("score") or 0)
            ai_issues = [str(x) for x in (data.get("issues") or []) if str(x).strip()]
            checks["ai_qa"] = {
                "status": "pass" if (ai_passed and score >= 7 and not ai_issues) else "fail",
                "model": res.usage.model,
                "provider": res.usage.provider,
                "score": score,
                "issues": ai_issues,
                "tokens": res.usage.total_tokens,
            }
            if not ai_passed or score < 7 or ai_issues:
                issues.extend(ai_issues or [f"AI-QA оценка ниже порога ({score}/10)"])
                fix_hint = str(data.get("fix_hint") or "; ".join(ai_issues))
        except TokenBudgetExceeded:
            raise
        except (DeepSeekError, ValueError, TypeError) as exc:
            checks["ai_qa"] = {"status": "error", "reason": str(exc)[:180]}

    if checks["ai_qa"].get("status") != "pass" and not issues:
        issues.append("Нет подтверждённого результата проверки текста")
    return QAResult(
        passed=len(issues) == 0,
        kind="text",
        checks=checks,
        issues=issues,
        fix_hint=fix_hint,
    )


def _image_metrics(path: Path) -> Dict[str, Any]:
    with Image.open(path) as im:
        im.verify()
    with Image.open(path) as im:
        im.load()
        w, h = im.size
        rgb = im.convert("RGB")
        gray = rgb.convert("L")
        hist = gray.histogram()
        total = max(1, sum(hist))

        def pct(target: float) -> int:
            acc = 0
            limit = total * target
            for val, count in enumerate(hist):
                acc += count
                if acc >= limit:
                    return val
            return 255

        p10, p50, p90 = pct(0.10), pct(0.50), pct(0.90)
        edge_energy = round(ImageStat.Stat(gray.filter(ImageFilter.FIND_EDGES)).mean[0], 2)
    return {
        "width": w,
        "height": h,
        "luma_p10_p50_p90": [p10, p50, p90],
        "edge_energy": edge_energy,
        "bytes": path.stat().st_size,
    }


def audit_photo(
    image_path: Path | str,
    prompt: str,
    caption: str,
    router: Optional[ModelRouter],
    *,
    expected_size: Tuple[int, int] = (1080, 1350),
    used_hashes: Iterable[str] = (),
) -> QAResult:
    path = Path(image_path)
    issues: List[str] = []
    checks: Dict[str, Any] = {}
    fix_hint = ""

    if not path.is_file() or path.stat().st_size < 10_000:
        return QAResult(passed=False, kind="photo", issues=["Файл изображения отсутствует или слишком мал"])

    sha = file_sha256(path)
    blocked = set(OWNER_REJECTED_SHA256) | {h.lower() for h in used_hashes}
    if sha.lower() in blocked:
        issues.append("Хэш изображения входит в отклонённые или ранее использованные")

    try:
        metrics = _image_metrics(path)
        checks["technical"] = metrics
        if (metrics["width"], metrics["height"]) != expected_size:
            issues.append(f"Неверное разрешение {metrics['width']}x{metrics['height']} вместо {expected_size[0]}x{expected_size[1]}")
        p10, _, p90 = metrics["luma_p10_p50_p90"]
        if p90 < 16:
            issues.append("Изображение почти полностью чёрное")
        if p10 > 242:
            issues.append("Изображение критически пересвечено")
        if metrics["edge_energy"] < 1.2:
            issues.append("Слишком низкая резкость / пустой кадр")
    except Exception as exc:
        issues.append(f"Повреждённый файл изображения: {exc}")

    if caption:
        cap_issues = deterministic_text_checks(caption, max_chars=1024)
        checks["caption"] = {"passed": not cap_issues, "issues": cap_issues}
        issues.extend(cap_issues)

    checks["vision_qa"] = {"status": "skipped_no_vision_key"}
    if router and router.has_vision_model and not issues:
        try:
            vres = router.vision_check(
                VISION_QA_SYSTEM,
                f"Поручение владельца: {prompt[:400]}\nПодпись: {caption[:400]}",
                [path],
            )
            if vres:
                data = extract_json_object(vres.text)
                v_pass = bool(data.get("passed")) and not bool(data.get("watermarks"))
                score = int(data.get("score") or 0)
                v_issues = [str(x) for x in (data.get("issues") or []) if str(x).strip()]
                if data.get("watermarks"):
                    v_issues.append("Обнаружен водяной знак")
                checks["vision_qa"] = {
                    "status": "pass" if (v_pass and score >= 7) else "fail",
                    "model": vres.usage.model,
                    "provider": vres.usage.provider,
                    "score": score,
                    "issues": v_issues,
                    "tokens": vres.usage.total_tokens,
                }
                if not v_pass or score < 7:
                    issues.extend(v_issues or [f"Vision-QA отклонил фото ({score}/10)"])
                    fix_hint = str(data.get("fix_hint") or "; ".join(v_issues))
        except TokenBudgetExceeded:
            raise
        except (DeepSeekError, ValueError, TypeError) as exc:
            checks["vision_qa"] = {"status": "error", "reason": str(exc)[:180]}

    return QAResult(
        passed=len(issues) == 0,
        kind="photo",
        checks=checks,
        issues=issues,
        fix_hint=fix_hint or "; ".join(issues),
        artifact_sha256=sha,
    )


def audit_video(
    video_path: Path | str,
    prompt: str,
    caption: str,
    router: Optional[ModelRouter],
    *,
    workdir: Path | str,
    used_hashes: Iterable[str] = (),
) -> QAResult:
    path = Path(video_path)
    issues: List[str] = []
    checks: Dict[str, Any] = {}
    fix_hint = ""

    if not path.is_file() or path.stat().st_size < 30_000:
        return QAResult(passed=False, kind="video", issues=["Видеофайл отсутствует или повреждён"])

    sha = file_sha256(path)
    blocked = set(OWNER_REJECTED_SHA256) | {h.lower() for h in used_hashes}
    if sha.lower() in blocked:
        issues.append("Хэш видео входит в отклонённые или ранее использованные")

    tech = run_video_qc(path, allow_silent=True, min_duration=4.0, max_duration=60.0)
    checks["technical"] = tech
    if not tech.get("ok"):
        issues.extend([f"Техбрак видео: {code}" for code in tech.get("failures", [])])

    if caption:
        cap_issues = deterministic_text_checks(caption, max_chars=1024)
        checks["caption"] = {"passed": not cap_issues, "issues": cap_issues}
        issues.extend(cap_issues)

    sheet_path = Path(workdir) / "qa_contact_sheet.jpg"
    try:
        extract_contact_sheet(path, sheet_path, frame_count=4)
        sheet_metrics = _image_metrics(sheet_path)
        checks["contact_sheet"] = {"path": str(sheet_path), **sheet_metrics}
        if sheet_metrics["luma_p10_p50_p90"][2] < 16:
            issues.append("Контакт-лист видео слишком тёмный")
    except Exception as exc:
        issues.append(f"Не удалось извлечь кадры видео: {exc}")

    checks["vision_qa"] = {"status": "skipped_no_vision_key"}
    if router and router.has_vision_model and not issues and sheet_path.is_file():
        try:
            vres = router.vision_check(
                VISION_QA_SYSTEM,
                f"Контакт-лист 4 кадров видео Reels (1080x1920). Поручение: {prompt[:400]}\nПодпись: {caption[:400]}",
                [sheet_path],
            )
            if vres:
                data = extract_json_object(vres.text)
                v_pass = bool(data.get("passed")) and not bool(data.get("watermarks"))
                score = int(data.get("score") or 0)
                v_issues = [str(x) for x in (data.get("issues") or []) if str(x).strip()]
                if data.get("watermarks"):
                    v_issues.append("На кадрах обнаружен водяной знак")
                checks["vision_qa"] = {
                    "status": "pass" if (v_pass and score >= 7) else "fail",
                    "model": vres.usage.model,
                    "provider": vres.usage.provider,
                    "score": score,
                    "issues": v_issues,
                    "tokens": vres.usage.total_tokens,
                }
                if not v_pass or score < 7:
                    issues.extend(v_issues or [f"Vision-QA отклонил видео ({score}/10)"])
                    fix_hint = str(data.get("fix_hint") or "; ".join(v_issues))
        except TokenBudgetExceeded:
            raise
        except (DeepSeekError, ValueError, TypeError) as exc:
            checks["vision_qa"] = {"status": "error", "reason": str(exc)[:180]}

    return QAResult(
        passed=len(issues) == 0,
        kind="video",
        checks=checks,
        issues=issues,
        fix_hint=fix_hint or "; ".join(issues),
        artifact_sha256=sha,
    )
