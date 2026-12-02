"""Автопоиск Dribbble-референсов в эстетике Dark Luxury & Quiet Space.

Dribbble закрывает поиск AWS WAF для серверных IP (HTTP 202), поэтому
бот сначала пробует прямой поиск, а затем — публичный индекс Bing Images
по запросам site:dribbble.com. Ссылки и ID остаются настоящими Dribbble.
"""
from __future__ import annotations

import hashlib
import html
import io
import json
import logging
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Tuple
from urllib.parse import quote_plus, urlparse

import requests
from PIL import Image, ImageStat

from ai_client import DeepSeekClient, DeepSeekError, extract_json_object
from config import env_float, env_int
from db import GrowthDB

log = logging.getLogger(__name__)

DRIBBBLE_QUERIES = [
    "dark luxury mobile app",
    "minimalist dark glassmorphism",
    "meditation sleep dark ui",
    "ambient calm dark interface",
    "tactile dark minimal",
    "warm glow dark aesthetic",
]

EXCLUDE_WORDS = re.compile(
    r"\b(crypto|trading|trader|finance|financial|wallet|bank|banking|nft|token|"
    r"coin|forex|stock|invest|dashboard|admin|table|tables|spreadsheet|landing|"
    r"corporate|business|saas|pricing|agency|banner|advert|ads?|casino|betting|"
    r"cartoon|3d\s*character|mascot|light|white|bright)\b",
    re.IGNORECASE,
)
SHOT_RE = re.compile(r"https?://(?:www\.)?dribbble\.com/shots/(\d+)", re.I)
BING_IMAGES = "https://www.bing.com/images/search"
DRIBBBLE_SEARCH = "https://dribbble.com/search/{slug}"

DRIBBBLE_SYSTEM_PROMPT = (
    "Ты — строгий арт-директор Yoursanctuary. Тебе передают метаданные и "
    "объективную цветовую статистику Dribbble-референса, а не само изображение. "
    "Нужно решить, годится ли референс как источник света, глубины и материала "
    "для чистого художественного кадра Dark Luxury Quiet Space. "
    "ПРИНИМАЙ только если палитра и описание подтверждают: глубокий тёмный или "
    "графитовый фон (около #0A0A0C), матовое полупрозрачное стекло, тактильный "
    "минимализм, мягкое тёплое янтарное/золотое или лунное свечение, атмосфера "
    "покоя, сна, тишины и фокуса, премиальная сдержанность. "
    "СТРОГО ОТКЛОНЯЙ: светлые и белые экраны, крипто-кошельки и финансы, "
    "корпоративные лендинги, таблицы, перегруженные дашборды, кислотный неон, "
    "мультяшных 3D-персонажей, рекламные баннеры, текстовые макеты. "
    "Порог принятия — relevance >= 8 из 10 и accept=true. "
    "Сформулируй image_prompt НА АНГЛИЙСКОМ: 70–120 слов, вертикальный "
    "кинематографичный кадр 9:16, только свет/цвет/материал/глубина/настроение "
    "референса; полностью без текста, цифр, кнопок, интерфейса, телефонов, "
    "логотипов и чужих композиций. "
    "negative_prompt — на английском, через запятую. "
    "recipe — краткое описание световой схемы и материалов на русском. "
    "reason — 1–2 предложения на русском. "
    "Верни строго JSON-объект с ключами: accept, relevance, reason, recipe, "
    "image_prompt, negative_prompt. Без markdown."
)


@dataclass
class ReferenceStats:
    palette: str
    mean_luma: float
    dark_ratio: float
    warm_ratio: float
    width: int
    height: int


class NoReferenceError(RuntimeError):
    pass


def _slug(query: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", query.lower()).strip("-")


def _clean_text(value: Any) -> str:
    text = html.unescape(str(value or ""))
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def _reference_id_from_url(url: str) -> str:
    match = SHOT_RE.search(url or "")
    return match.group(1) if match else ""


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "да", "истина"}


class DribbbleScout:
    def __init__(
        self,
        db: GrowthDB,
        deepseek: DeepSeekClient,
        *,
        session: Optional[requests.Session] = None,
    ):
        self.db = db
        self.deepseek = deepseek
        self.session = session or requests.Session()
        self.session.headers.update(
            {
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/131.0 Safari/537.36"
                ),
                "Accept-Language": "en-US,en;q=0.9",
            }
        )
        self.max_evaluations = max(1, env_int("DRIBBBLE_MAX_EVALUATIONS", 18))
        self.min_relevance = max(1, min(10, env_int("DRIBBBLE_MIN_RELEVANCE", 8)))
        self.max_mean_luma = env_float("DRIBBBLE_MAX_MEAN_LUMA", 82.0)
        self.min_dark_ratio = env_float("DRIBBBLE_MIN_DARK_RATIO", 0.45)
        self._direct_blocked = False

    # ------------------------------------------------------------------
    # Поиск
    # ------------------------------------------------------------------
    def _try_direct_search(self, query: str) -> List[Dict[str, Any]]:
        """Прямой поиск Dribbble; WAF обычно отвечает 202, тогда идём в индекс."""
        if self._direct_blocked:
            return []
        url = DRIBBBLE_SEARCH.format(slug=_slug(query))
        try:
            response = self.session.get(url, timeout=20)
        except requests.RequestException as exc:
            log.info("Dribbble напрямую недоступен: %s", exc)
            self._direct_blocked = True
            return []
        if response.status_code != 200 or "awsWaf" in response.text[:5000]:
            self._direct_blocked = True
            log.info(
                "Dribbble WAF не пускает прямой поиск (HTTP %s), использую Bing-индекс",
                response.status_code,
            )
            return []
        return []

    def _bing_search(self, query: str) -> List[Dict[str, Any]]:
        params = {
            "q": f"dribbble {query}",
            "form": "HDRSC2",
            "first": 1,
            "count": 35,
            "setlang": "en-US",
        }
        try:
            response = self.session.get(BING_IMAGES, params=params, timeout=35)
            response.raise_for_status()
        except requests.RequestException as exc:
            log.warning("Bing Images недоступен для «%s»: %s", query, exc)
            return []
        raw = response.text
        # Bing хранит метаданные каждой картинки в HTML-атрибуте m="" (JSON).
        chunks = re.findall(r'class="iusc"[^>]*m="([^"]+)"', raw)
        results: List[Dict[str, Any]] = []
        for chunk in chunks:
            try:
                data = json.loads(html.unescape(chunk))
            except (ValueError, TypeError):
                continue
            page_url = _clean_text(data.get("purl"))
            image_url = _clean_text(data.get("murl")).replace("{width}", "752").replace(
                "{height}", "1000"
            )
            thumb_url = _clean_text(data.get("turl"))
            ref_id = _reference_id_from_url(page_url)
            if not ref_id or not image_url:
                continue
            title = _clean_text(data.get("t")).removesuffix(" on Dribbble")
            description = _clean_text(data.get("desc"))
            haystack = f"{title} {description}".lower()
            if EXCLUDE_WORDS.search(haystack) or "$" in haystack:
                continue
            if page_url in {item["url"] for item in results}:
                continue
            results.append(
                {
                    "id": ref_id,
                    "url": page_url.split("?")[0],
                    "title": title[:240],
                    "description": description[:800],
                    "query": query,
                    "image_url": image_url,
                    "thumbnail_url": thumb_url,
                    "source": "bing_dribbble_index",
                }
            )
        log.info("Dribbble-поиск «%s»: %s кандидатов", query, len(results))
        return results

    def discover(self) -> List[Dict[str, Any]]:
        candidates: Dict[str, Dict[str, Any]] = {}
        for query in DRIBBBLE_QUERIES:
            self._try_direct_search(query)
            for item in self._bing_search(query):
                candidates.setdefault(item["id"], item)
            time.sleep(0.4)
        ordered = list(candidates.values())
        log.info("Dribbble: собрано уникальных кандидатов %s", len(ordered))
        return ordered

    # ------------------------------------------------------------------
    # Палитра и жёсткие фильтры
    # ------------------------------------------------------------------
    def _download_reference(self, url: str) -> Image.Image:
        response = self.session.get(url, timeout=35, stream=True)
        response.raise_for_status()
        content_type = (response.headers.get("Content-Type") or "").lower()
        if "image" not in content_type:
            raise ValueError(f"не изображение: {content_type}")
        chunks = []
        size = 0
        for chunk in response.iter_content(65536):
            if not chunk:
                continue
            size += len(chunk)
            if size > 12_000_000:
                raise ValueError("референс больше 12 МБ")
            chunks.append(chunk)
        image = Image.open(io.BytesIO(b"".join(chunks))).convert("RGB")
        if image.width < 260 or image.height < 260:
            raise ValueError("слишком маленький референс")
        return image

    def analyze_image(self, url: str) -> ReferenceStats:
        image = self._download_reference(url)
        small = image.copy()
        small.thumbnail((180, 180), Image.Resampling.LANCZOS)
        pixels = list(small.getdata())
        if not pixels:
            raise ValueError("пустое изображение")
        luma_values = [
            0.2126 * r + 0.7152 * g + 0.0722 * b for (r, g, b) in pixels
        ]
        mean_luma = sum(luma_values) / len(luma_values)
        dark_ratio = sum(1 for value in luma_values if value < 42) / len(luma_values)
        bright_pixels = [
            (r, g, b)
            for (r, g, b), value in zip(pixels, luma_values)
            if value > 110
        ]
        warm_ratio = 0.0
        if bright_pixels:
            warm = sum(
                1
                for (r, g, b) in bright_pixels
                if r >= b + 8 and r >= g - 2 and r > 90
            )
            warm_ratio = warm / len(bright_pixels)
        quantized = small.quantize(colors=5, method=Image.Quantize.MEDIANCUT)
        counts = quantized.getcolors(maxcolors=10000) or []
        palette_bytes = quantized.getpalette() or []
        colors = []
        for _, index in sorted(counts, reverse=True)[:5]:
            start = index * 3
            rgb = tuple(palette_bytes[start : start + 3])
            if len(rgb) == 3:
                colors.append(rgb)
        palette = ",".join("#{:02X}{:02X}{:02X}".format(*color) for color in colors)
        return ReferenceStats(
            palette=palette,
            mean_luma=round(mean_luma, 2),
            dark_ratio=round(dark_ratio, 4),
            warm_ratio=round(warm_ratio, 4),
            width=image.width,
            height=image.height,
        )

    def _reject_reason(self, stats: ReferenceStats) -> str:
        if stats.mean_luma > self.max_mean_luma:
            return f"слишком светлый кадр (mean_luma={stats.mean_luma})"
        if stats.dark_ratio < self.min_dark_ratio:
            return f"мало глубоких теней (dark_ratio={stats.dark_ratio})"
        return ""

    def _ask_deepseek(self, item: Dict[str, Any]) -> Dict[str, Any]:
        user_prompt = (
            f"Dribbble reference: {item['url']}\n"
            f"Поисковый запрос: {item['query']}\n"
            f"Название: {item['title']}\n"
            f"Описание: {item['description']}\n"
            f"Палитра (основные цвета): {item['palette']}\n"
            f"Средняя яркость 0–255: {item['mean_luma']}\n"
            f"Доля глубоких теней: {item['dark_ratio']}\n"
            f"Доля тёплых ярких участков: {item['warm_ratio']}\n"
            "Оцени по правилам и верни только JSON."
        )
        raw = self.deepseek.chat(
            DRIBBBLE_SYSTEM_PROMPT,
            user_prompt,
            temperature=0.35,
            max_tokens=900,
        )
        data = extract_json_object(raw)
        relevance_raw = data.get("relevance", 0)
        match = re.search(r"\d+", str(relevance_raw))
        relevance = min(10, max(0, int(match.group(0)))) if match else 0
        accept = _as_bool(data.get("accept")) and relevance >= self.min_relevance
        image_prompt = _clean_text(data.get("image_prompt"))
        negative_prompt = _clean_text(data.get("negative_prompt"))
        if accept and len(image_prompt) < 40:
            accept = False
        return {
            "accept": accept,
            "relevance": relevance,
            "reason": _clean_text(data.get("reason"))[:500],
            "recipe": _clean_text(data.get("recipe"))[:600],
            "image_prompt": image_prompt[:1600],
            "negative_prompt": negative_prompt[:900],
        }

    def find_reference(self) -> Dict[str, Any]:
        existing = self.db.next_reference()
        if existing:
            return existing
        raise NoReferenceError("Нет референса, утверждённого администратором")

    def propose_reference(self) -> Dict[str, Any]:
        existing = self.db.pending_reference()
        if existing:
            return existing

        candidates = self.discover()
        if not candidates:
            raise NoReferenceError("Dribbble-поиск не вернул кандидатов")
        evaluated = 0
        for item in candidates:
            if self.db.reference_seen(item["id"]):
                continue
            if evaluated >= self.max_evaluations:
                break
            try:
                stats = self.analyze_image(item["image_url"])
            except Exception as exc:
                log.info("Референс %s не скачался: %s", item["id"], exc)
                continue
            item.update(
                {
                    "palette": stats.palette,
                    "mean_luma": stats.mean_luma,
                    "dark_ratio": stats.dark_ratio,
                    "warm_ratio": stats.warm_ratio,
                    "width": stats.width,
                    "height": stats.height,
                }
            )
            rejected = self._reject_reason(stats)
            if rejected:
                log.info("Референс %s отклонён по палитре: %s", item["id"], rejected)
                self.db.save_reference(item, status="rejected", reason=rejected)
                continue
            evaluated += 1
            try:
                decision = self._ask_deepseek(item)
            except (DeepSeekError, ValueError, TypeError) as exc:
                log.warning("DeepSeek не оценил референс %s: %s", item["id"], exc)
                continue
            log.info(
                "Dribbble %s: relevance=%s accept=%s",
                item["id"],
                decision["relevance"],
                decision["accept"],
            )
            if decision["accept"]:
                self.db.save_reference(
                    item,
                    status="pending",
                    relevance=decision["relevance"],
                    reason=decision["reason"],
                    recipe=decision["recipe"],
                    image_prompt=decision["image_prompt"],
                    negative_prompt=decision["negative_prompt"],
                )
                saved = self.db.pending_reference()
                if saved:
                    return saved
            else:
                self.db.save_reference(
                    item,
                    status="rejected",
                    relevance=decision["relevance"],
                    reason=decision["reason"],
                )
        raise NoReferenceError(
            f"после {evaluated} оценок не нашлось референса с relevance >= {self.min_relevance}"
        )


def describe_reference(item: Dict[str, Any]) -> str:
    return (
        f"Dribbble #{item.get('id')} · {item.get('title')}\n"
        f"URL: {item.get('url')}\n"
        f"Query: {item.get('query')}\n"
        f"Palette: {item.get('palette')}\n"
        f"mean_luma={item.get('mean_luma')} dark_ratio={item.get('dark_ratio')}\n"
        f"Relevance: {item.get('relevance')}/10\n"
        f"Recipe: {item.get('recipe')}"
    )
