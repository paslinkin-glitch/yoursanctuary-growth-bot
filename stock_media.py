"""Мульти-источниковый поиск и загрузка бесплатных стоковых фото и видео.

Реализует работу с прописанными в репозитории бесплатными стоками (Pexels,
Pixabay, Unsplash, Mixkit, Coverr, Pikwizard, Vecteezy, Vidsplay, Motion Array,
MotionElements, Magnific, Videezy, Dareful, Beachfront B-Roll, Wikimedia Commons,
National Park Service), проверку лицензий, magic bytes и защиту от дублей.
"""
from __future__ import annotations

import hashlib
import html
import ipaddress
import json
import logging
import math
import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence
from urllib.parse import quote_plus, urljoin, urlsplit

import requests

from config import BASE_DIR, env

log = logging.getLogger(__name__)

# Все 15+ бесплатных источников из регламента репозитория + локальные студийные сцены.
STOCK_SOURCES: List[Dict[str, Any]] = [
    {"id": "pixabay", "name": "Pixabay", "kinds": ("photo", "video"), "mode": "api_key_or_public", "license": "Pixabay Content License"},
    {"id": "pexels", "name": "Pexels", "kinds": ("photo", "video"), "mode": "api_key", "license": "Pexels License"},
    {"id": "unsplash", "name": "Unsplash", "kinds": ("photo",), "mode": "api_key_or_public", "license": "Unsplash License"},
    {"id": "stocksnap", "name": "StockSnap via Openverse", "kinds": ("photo",), "mode": "public_api", "license": "CC0 1.0"},
    {"id": "flickr", "name": "Flickr CC0 via Openverse", "kinds": ("photo",), "mode": "public_api", "license": "CC0 1.0"},
    {"id": "wordpress", "name": "WordPress Photo Directory via Openverse", "kinds": ("photo",), "mode": "public_api", "license": "CC0 1.0"},
    {"id": "wikimedia", "name": "Wikimedia Commons", "kinds": ("photo", "video"), "mode": "public_api", "license": "CC0 / Public Domain / CC BY"},
    {"id": "mixkit", "name": "Mixkit", "kinds": ("video",), "mode": "public_web", "license": "Mixkit Stock Video Free License"},
    {"id": "coverr", "name": "Coverr", "kinds": ("video",), "mode": "public_web", "license": "Coverr Free License"},
    {"id": "vidsplay", "name": "Vidsplay", "kinds": ("video",), "mode": "public_web", "license": "Vidsplay Free License"},
    {"id": "dareful", "name": "Dareful", "kinds": ("video",), "mode": "public_web", "license": "CC BY 4.0"},
    {"id": "beachfront", "name": "Beachfront B-Roll", "kinds": ("video",), "mode": "public_web", "license": "CC BY 3.0"},
    {"id": "nps", "name": "National Park Service", "kinds": ("video", "photo"), "mode": "public_web", "license": "Public Domain"},
    {"id": "pikwizard", "name": "Pikwizard", "kinds": ("video", "photo"), "mode": "catalog_only", "license": "Pikwizard Free License"},
    {"id": "vecteezy", "name": "Vecteezy", "kinds": ("video", "photo"), "mode": "catalog_only", "license": "Vecteezy Free License"},
    {"id": "videezy", "name": "Videezy", "kinds": ("video",), "mode": "catalog_only", "license": "Videezy Free License"},
    {"id": "motionarray", "name": "Motion Array Free", "kinds": ("video",), "mode": "catalog_only", "license": "Motion Array Free"},
    {"id": "motionelements", "name": "MotionElements Free", "kinds": ("video",), "mode": "catalog_only", "license": "MotionElements Free"},
    {"id": "magnific", "name": "Magnific / Freepik", "kinds": ("video", "photo"), "mode": "catalog_only", "license": "Freepik Free License"},
]

# Owner-authorized open video catalogs whose official pages link directly to
# the original MP4. They still require an exact license receipt and visual
# inspection before a clip can enter a plan.
PUBLIC_VIDEO_PROVIDERS = ("mixkit", "coverr", "vidsplay", "dareful", "beachfront", "nps")

OWNER_REJECTED_SHA256 = {
    "b6bcb358a1e1b1301d9f48909fbcc58d379269e499ed882881c2176de12e0d12",
    "2ba2c9f7a552e1a63a41e7b1f7f94b548b7710ad254b08ae888872973c33d889",
    "9fc4b5a5ba4a2ac611b0f3739830b4ec1b22d8e93fe838d08e0c3fb2a54ee26e",
}

MAX_BYTES = {"photo": 35 * 1024 * 1024, "video": 180 * 1024 * 1024}
USER_AGENT = "YoursanctuaryGrowth/2.0 (+https://yoursanctuary.ru)"
BAD_LICENSE_MARKERS = ("noncommercial", "non-commercial", "-nc", "fair use", "all rights reserved", "restricted", "editorial")
MIN_VIDEO_DURATION = 3.0
MIN_VIDEO_SHORT_SIDE = 540
AI_GENERATION_MARKERS = ("user-ai-generation",)


@dataclass
class StockCandidate:
    provider: str
    kind: str  # "photo" | "video"
    title: str
    page_url: str
    download_url: str
    license_name: str
    author: str
    width: int = 0
    height: int = 0
    duration: float = 0.0
    tags: str = ""
    local_path: str = ""
    sha256: str = ""
    bytes_size: int = 0
    license_url: str = ""
    origin_verified: bool = False
    orientation: str = ""
    ai_generated: bool = False
    author_id: str = ""
    collection_id: str = ""


def stock_group_keys(candidate):
    """Provider-scoped real creator/collection metadata, not the platform name."""
    provider=str(getattr(candidate,"provider","") or "").casefold()
    if not provider:return set()
    keys=set()
    author_id=str(getattr(candidate,"author_id","") or "").strip().casefold()
    author=str(getattr(candidate,"author","") or "").strip().casefold()
    collection=str(getattr(candidate,"collection_id","") or "").strip().casefold()
    if author_id and author_id!=provider:keys.add((provider,"author_id",author_id))
    elif author and author not in {provider,"unknown","anonymous","n/a","none"}:keys.add((provider,"author",author))
    if collection and collection not in {provider,"unknown","n/a","none"}:keys.add((provider,"collection",collection))
    return keys

def _creator_metadata(value):
    if isinstance(value,dict):
        return str(value.get("name") or value.get("username") or ""),str(value.get("id") or value.get("@id") or "")
    return (value,"") if isinstance(value,str) else ("","")

def _collection_metadata(value):
    ident=value.get("collectionId") or value.get("collection_id")
    return str(ident) if isinstance(ident,(str,int)) and not isinstance(ident,bool) else ""


@dataclass
class StockSearchResult:
    candidates: List[StockCandidate] = field(default_factory=list)
    search_log: List[Dict[str, Any]] = field(default_factory=list)


def portrait_clip(width, height, duration):
    return 0 < width < height and math.isfinite(duration) and duration >= MIN_VIDEO_DURATION


def video_orientation(width: int, height: int) -> str:
    w, h = int(width or 0), int(height or 0)
    if w <= 0 or h <= 0:
        return ""
    return "portrait" if h > w else "landscape" if w > h else "square"


def parse_video_duration(value: Any) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value or "").strip()
    if not text:
        return 0.0
    try:
        return float(text)
    except ValueError:
        pass
    match = re.fullmatch(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?", text, re.I)
    if not match:
        return 0.0
    hours, minutes, seconds = (float(part) if part else 0.0 for part in match.groups())
    return hours * 3600 + minutes * 60 + seconds


def _ai_generation_marker(*values: Any) -> bool:
    text = " ".join(str(value or "") for value in values).casefold()
    return any(marker in text for marker in AI_GENERATION_MARKERS)


def _url_quality(url: str, provider: str) -> int:
    path = urlsplit(str(url or "")).path.casefold()
    if provider == "coverr":
        match = re.search(r"/(\d{3,4})p\.mp4$", path)
    elif provider == "mixkit":
        match = re.search(r"-(\d{3,4})\.mp4$", path)
    else:
        return 0
    return int(match.group(1)) if match else 0


def _quality_dimensions(quality: int, width_hint: int = 0, height_hint: int = 0) -> tuple[int, int]:
    side = int(quality or 0)
    aw, ah = int(width_hint or 0), int(height_hint or 0)
    if side <= 0:
        return 0, 0
    if aw <= 0 or ah <= 0:
        return side, side
    if ah > aw:
        return side, round(side * ah / aw)
    if aw > ah:
        return round(side * aw / ah), side
    return side, side


def reel_pixels(width, height):
    """Native detail retained by the 9:16 cover crop before upscaling."""
    return min(width, height * 9 // 16)


def video_file_quality_issues(meta: Dict[str, Any]) -> List[str]:
    issues: List[str] = []
    duration = float(meta.get("duration") or 0)
    width = int(meta.get("width") or 0)
    height = int(meta.get("height") or 0)
    if duration < MIN_VIDEO_DURATION:
        issues.append(f"длительность {duration:.2f} с < {MIN_VIDEO_DURATION:g} с")
    if min(width, height) < MIN_VIDEO_SHORT_SIDE:
        issues.append(f"разрешение {width}×{height}; короткая сторона < {MIN_VIDEO_SHORT_SIDE}")
    elif width > height and reel_pixels(width,height) < MIN_VIDEO_SHORT_SIDE:
        issues.append(f"После кадрирования 9:16 остаётся менее {MIN_VIDEO_SHORT_SIDE} пикселей по ширине")
    return issues


def video_pre_download_issues(candidate: StockCandidate) -> List[str]:
    """Reject known-bad clip metadata before spending bandwidth on the file."""
    issues: List[str] = []
    if getattr(candidate, "ai_generated", False) or _ai_generation_marker(
        candidate.page_url, candidate.download_url, candidate.title
    ):
        issues.append("AI-исходник (isAiGenerated или slug user-ai-generation)")
    duration = float(getattr(candidate, "duration", 0) or 0)
    if duration > 0 and duration < MIN_VIDEO_DURATION:
        issues.append(f"длительность {duration:.2f} с < {MIN_VIDEO_DURATION:g} с")
    width = int(getattr(candidate, "width", 0) or 0)
    height = int(getattr(candidate, "height", 0) or 0)
    if width > 0 and height > 0 and min(width, height) < MIN_VIDEO_SHORT_SIDE:
        issues.append(f"разрешение {width}×{height}; короткая сторона < {MIN_VIDEO_SHORT_SIDE}")
    quality = _url_quality(candidate.download_url, candidate.provider)
    if width > height > 0 and reel_pixels(width,height) < MIN_VIDEO_SHORT_SIDE:
        issues.append("Недостаточная ширина после кадрирования 9:16")
    if quality and quality < MIN_VIDEO_SHORT_SIDE:
        issues.append(f"разрешение варианта {quality}p < {MIN_VIDEO_SHORT_SIDE}")
    return issues


def _json_ld_videos(html_text: str) -> List[Dict[str, Any]]:
    videos: List[Dict[str, Any]] = []
    for match in re.finditer(r'<script[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', html_text, re.S | re.I):
        try:
            data = json.loads(html.unescape(match.group(1)))
        except (ValueError, TypeError):
            continue
        def walk(node: Any) -> None:
            if isinstance(node, dict):
                if node.get("@type") == "VideoObject":
                    videos.append(node)
                for value in node.values():
                    if isinstance(value, (dict, list)):
                        walk(value)
            elif isinstance(node, list):
                for value in node:
                    walk(value)
        walk(data)
    return videos


def _mixkit_id_from_url(url: str) -> str:
    text = str(url or "").split("#", 1)[0].split("?", 1)[0]
    match = re.search(r"/videos/(\d+)/", text) or re.search(r"-(\d+)/?$", text)
    return match.group(1) if match else ""


def _mixkit_cards(html_text: str) -> Dict[str, Dict[str, Any]]:
    cards: Dict[str, Dict[str, Any]] = {}
    markers = list(re.finditer(r'data-algolia-analytics-object-id="video-(\d+)"', html_text))
    for index, marker in enumerate(markers):
        end = markers[index + 1].start() if index + 1 < len(markers) else min(len(html_text), marker.start() + 12000)
        block = html_text[marker.start():end]
        item_id = marker.group(1)
        image = re.search(r"<img\b[^>]*>", block, re.S)
        width = height = 0
        if image:
            width_match = re.search(r'\bwidth="(\d+)"', image.group(0), re.I)
            height_match = re.search(r'\bheight="(\d+)"', image.group(0), re.I)
            width = int(width_match.group(1)) if width_match else 0
            height = int(height_match.group(1)) if height_match else 0
        page_path = ""
        for href in re.findall(r'href="(/free-stock-video/[^"?#]+)"', block):
            if href.rstrip("/").split("/")[-1].endswith("-" + item_id):
                page_path = href
                break
        title_match = re.search(r'class="item-grid-video-player__overlay-video-title">(.*?)</span>', block, re.S)
        title = ""
        if title_match:
            title = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", title_match.group(1)))).strip()
        cards[item_id] = {
            "title": title,
            "page_url": urljoin("https://mixkit.co", page_path) if page_path else "",
            "width": width,
            "height": height,
        }
    return cards


def _mixkit_variants(html_text: str) -> Dict[str, Dict[int, str]]:
    variants: Dict[str, Dict[int, str]] = defaultdict(dict)
    for match in re.finditer(r"https://assets\.mixkit\.co/videos/(\d+)/\1-(\d+)\.mp4", html_text):
        variants[match.group(1)][int(match.group(2))] = html.unescape(match.group(0))
    return variants


def _mixkit_candidates_from_html(html_text: str, query: str, license_name: str) -> List[StockCandidate]:
    cards = _mixkit_cards(html_text)
    variants = _mixkit_variants(html_text)
    out: List[StockCandidate] = []
    seen: set[str] = set()
    for video in _json_ld_videos(html_text):
        if video.get("encodingFormat") not in (None, "video/mp4"):
            continue
        notice = str(video.get("copyrightNotice") or "")
        if "restricted" in notice.casefold() or video.get("isAccessibleForFree") is not True:
            continue
        if "free" not in notice.casefold() and "videofree" not in str(video.get("license") or "").casefold():
            continue
        content_url = str(video.get("contentUrl") or "")
        page_url = str(video.get("@id") or "").split("#", 1)[0]
        item_id = _mixkit_id_from_url(content_url) or _mixkit_id_from_url(page_url)
        if not item_id or item_id in seen:
            continue
        candidate_urls = [content_url, *variants.get(item_id, {}).values()]
        high_res = [url for url in candidate_urls if _url_quality(url, "mixkit") >= MIN_VIDEO_SHORT_SIDE]
        if not high_res:
            continue
        download_url = max(high_res, key=lambda url: _url_quality(url, "mixkit"))
        card = cards.get(item_id, {})
        title = str(video.get("name") or card.get("title") or query)
        page_url = str(card.get("page_url") or page_url)
        quality = _url_quality(download_url, "mixkit")
        width, height = _quality_dimensions(quality, card.get("width", 0), card.get("height", 0))
        duration = parse_video_duration(video.get("duration"))
        creator,creator_id=_creator_metadata(video.get("creator") or video.get("author"))
        out.append(
            StockCandidate(
                provider="mixkit",
                kind="video",
                title=title,
                page_url=page_url,
                download_url=download_url,
                license_name=license_name,
                author=creator or "mixkit",
                author_id=creator_id,
                collection_id=_collection_metadata(video),
                width=width,
                height=height,
                duration=duration,
                tags=title,
                origin_verified=True,
                orientation=video_orientation(width, height),
                ai_generated=False,
            )
        )
        seen.add(item_id)
        if len(out) >= 32:
            break
    return out


def _coverr_candidates_from_html(html_text: str, query: str, license_name: str) -> List[StockCandidate]:
    match = re.search(r'<script[^>]*id=["\']ng-state["\'][^>]*>(.*?)</script>', html_text, re.S | re.I)
    if not match:
        return []
    try:
        state = json.loads(match.group(1))
    except (ValueError, TypeError):
        return []
    hits = ((state.get("search_coverr_videos") or {}).get("hits") or [])
    out: List[StockCandidate] = []
    for hit in hits:
        if not isinstance(hit, dict):
            continue
        urls = hit.get("urls") if isinstance(hit.get("urls"), dict) else {}
        slug = str(hit.get("slug") or "")
        if not slug:
            continue
        raw_urls = []
        for key in ("mp4Download", "mp4"):
            url = str(urls.get(key) or "")
            quality = _url_quality(url, "coverr")
            if url and (quality == 0 or quality >= MIN_VIDEO_SHORT_SIDE):
                raw_urls.append((key, url, quality))
        if not raw_urls:
            # mp4Preview is intentionally never used as a source.
            continue
        _, download_url, quality = max(raw_urls, key=lambda row: (row[2], row[0] == "mp4Download"))
        page_url = f"https://coverr.co/videos/{slug}"
        if hit.get("isAiGenerated") is True or hit.get("isPremium") is True or _ai_generation_marker(
            slug, hit.get("baseFilename", ""), download_url, page_url
        ):
            continue
        width = int(hit.get("maxWidth") or 0)
        height = int(hit.get("maxHeight") or 0)
        if width and height and min(width, height) < MIN_VIDEO_SHORT_SIDE:
            continue
        if not (width and height):
            aspect = str(hit.get("aspectRatio") or "")
            aw = ah = 0
            if re.fullmatch(r"\d+:\d+", aspect):
                aw, ah = (int(part) for part in aspect.split(":", 1))
            width, height = _quality_dimensions(quality, aw, ah)
        duration = parse_video_duration(hit.get("duration"))
        if hit.get("isVertical") is False or width > height or (0 < duration < MIN_VIDEO_DURATION):
            continue
        if height <= width and hit.get("isVertical") is not True:
            continue
        orientation = "portrait"
        creator,creator_id=_creator_metadata(hit.get("creator") or hit.get("author") or hit.get("user"))
        out.append(
            StockCandidate(
                provider="coverr",
                kind="video",
                title=str(hit.get("title") or query),
                page_url=page_url,
                download_url=download_url,
                license_name=license_name,
                author=creator or "Coverr",
                author_id=creator_id,
                collection_id=_collection_metadata(hit),
                width=width,
                height=height,
                duration=duration,
                tags=" ".join(str(tag) for tag in (hit.get("tags") or []) if tag),
                origin_verified=hit.get("isAiGenerated") is False,
                orientation=orientation,
                ai_generated=False,
            )
        )
        if len(out) >= 8:
            break
    return out


def enrich_video_candidate(candidate: StockCandidate, session: Any, timeout: tuple[int, int] = (6, 15)) -> StockCandidate:
    """Read the official Mixkit clip card before any file is downloaded."""
    if candidate.provider != "mixkit" or float(candidate.duration or 0) > 0:
        return candidate
    if not candidate.page_url:
        raise RuntimeError("У клипа Mixkit нет официальной страницы для проверки метаданных")
    response = session.get(
        candidate.page_url,
        headers={"User-Agent": "Mozilla/5.0 (compatible; YoursanctuaryBot/2.0)"},
        timeout=timeout,
    )
    if response.status_code != 200:
        raise RuntimeError(f"Mixkit detail HTTP {response.status_code}")
    item_id = _mixkit_id_from_url(candidate.page_url)
    videos = _json_ld_videos(response.text)
    video = next(
        (row for row in videos if item_id and (
            _mixkit_id_from_url(str(row.get("@id") or "")) == item_id
            or _mixkit_id_from_url(str(row.get("contentUrl") or "")) == item_id
        )),
        None,
    )
    if video is None and len(videos) == 1:
        video = videos[0]
    if video is None:
        raise RuntimeError("Карточка Mixkit не содержит подтверждённой длительности")
    notice = str(video.get("copyrightNotice") or "")
    if "restricted" in notice.casefold():
        raise RuntimeError("Mixkit Restricted License не допускается")
    duration = parse_video_duration(video.get("duration"))
    if duration <= 0:
        raise RuntimeError("Карточка Mixkit не содержит подтверждённой длительности")
    candidate.duration = duration
    return candidate


def is_safe_public_https_url(raw_url: str) -> bool:
    try:
        parsed = urlsplit(str(raw_url or "").strip())
    except ValueError:
        return False
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        return False
    host = parsed.hostname.lower().strip("[]")
    if host in {"localhost", "127.0.0.1", "::1"} or host.endswith(".local") or host.endswith(".internal"):
        return False
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            return False
    except ValueError:
        pass
    return True


def verify_media_signature(head: bytes, kind: str) -> Optional[str]:
    if len(head) < 12:
        return None
    if kind == "photo":
        if head[:3] == b"\xff\xd8\xff":
            return "jpg"
        if head[:8] == b"\x89PNG\r\n\x1a\n":
            return "png"
        if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
            return "webp"
        return None
    if head[4:8] == b"ftyp":
        return "mp4"
    if head[:4] == b"\x1a\x45\xdf\xa3":
        return "webm"
    return None


def load_catalog_exclusions(catalog_path: Optional[Path] = None) -> tuple[set[str], set[str]]:
    path = catalog_path or (BASE_DIR / "agent" / "material-catalog.json")
    used_hashes = set(OWNER_REJECTED_SHA256)
    used_urls: set[str] = set()
    if not path.is_file():
        return used_hashes, used_urls
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return used_hashes, used_urls
    for entry in data.get("entries") or []:
        for h in entry.get("source_sha256s") or []:
            if isinstance(h, str):
                used_hashes.add(h.lower())
        if isinstance(entry.get("artifact_sha256"), str):
            used_hashes.add(entry["artifact_sha256"].lower())
        for ref in entry.get("source_refs") or []:
            if isinstance(ref, str):
                used_urls.add(ref.rstrip("/").lower())
    for legacy in data.get("legacy_uninspected") or []:
        if isinstance(legacy.get("artifact_sha256"), str):
            used_hashes.add(legacy["artifact_sha256"].lower())
    return used_hashes, used_urls


def download_stock_file(
    url: str,
    kind: str,
    dest_dir: Path,
    stem: str,
    *,
    session: Optional[requests.Session] = None,
    timeout: tuple[int, int] = (10, 60),
    allowed_hosts: Optional[set[str]] = None,
) -> tuple[Path, str, int]:
    if kind not in MAX_BYTES:
        raise ValueError(f"Неизвестный тип стока: {kind}")
    if not is_safe_public_https_url(url):
        raise RuntimeError(f"Небезопасный URL стока: {url}")

    sess = session or requests.Session()
    headers = {"User-Agent": USER_AGENT}
    if allowed_hosts:
        current=url
        for _ in range(4):
            if urlsplit(current).hostname not in allowed_hosts or not is_safe_public_https_url(current):
                raise RuntimeError("Неофициальный адрес при загрузке источника")
            resp=sess.get(current,headers=headers,timeout=timeout,stream=True,allow_redirects=False)
            if resp.status_code in {301,302,303,307,308}:
                loc=resp.headers.get("Location")
                resp.close()
                if not loc:raise RuntimeError("Пустое перенаправление")
                current=urljoin(current,loc)
                continue
            break
        else:raise RuntimeError("Слишком много перенаправлений")
    else:
        resp=sess.get(url,headers=headers,timeout=timeout,stream=True,allow_redirects=True)
    with resp:
        final_url = resp.url or url
        if not is_safe_public_https_url(final_url):
            raise RuntimeError("Небезопасный редирект стока")
        if resp.status_code != 200:
            raise RuntimeError(f"HTTP {resp.status_code}")
        content_len = resp.headers.get("Content-Length")
        if content_len and content_len.isdigit() and int(content_len) > MAX_BYTES[kind]:
            raise RuntimeError("Размер стока превышает лимит")

        dest_dir.mkdir(parents=True, exist_ok=True)
        tmp_path = dest_dir / f"{stem}.part"
        total = 0
        head = bytearray()
        digest = hashlib.sha256()
        try:
            with tmp_path.open("wb") as fh:
                for chunk in resp.iter_content(chunk_size=131072):
                    if not chunk:
                        continue
                    total += len(chunk)
                    if total > MAX_BYTES[kind]:
                        raise RuntimeError("Файл стока превысил лимит размера")
                    if len(head) < 16:
                        need = 16 - len(head)
                        head.extend(chunk[:need])
                    digest.update(chunk)
                    fh.write(chunk)
            ext = verify_media_signature(bytes(head), kind)
            if not ext:
                raise RuntimeError("Файл стока не прошёл проверку сигнатуры magic bytes")
            if total < (15_000 if kind == "photo" else 40_000):
                raise RuntimeError("Файл стока подозрительно маленький")
            final_path = dest_dir / f"{stem}.{ext}"
            if final_path.exists():
                final_path.unlink()
            tmp_path.replace(final_path)
            return final_path, digest.hexdigest(), total
        except Exception:
            tmp_path.unlink(missing_ok=True)
            raise


class StockAggregator:
    """Поиск по прописанным стокам с честным логом каждого провайдера."""

    def __init__(
        self,
        *,
        session: Optional[requests.Session] = None,
        pixabay_key: Optional[str] = None,
        pexels_key: Optional[str] = None,
        unsplash_key: Optional[str] = None,
        used_hashes: Optional[Iterable[str]] = None,
        used_urls: Optional[Iterable[str]] = None,
    ):
        self.session = session or requests.Session()
        self.pixabay_key = (pixabay_key if pixabay_key is not None else env("PIXABAY_API_KEY")).strip()
        self.pexels_key = (pexels_key if pexels_key is not None else env("PEXELS_API_KEY")).strip()
        self.unsplash_key = (unsplash_key if unsplash_key is not None else env("UNSPLASH_ACCESS_KEY")).strip()
        cat_hashes, cat_urls = load_catalog_exclusions()
        self.used_hashes = cat_hashes | {h.lower() for h in (used_hashes or ())}
        self.used_urls = cat_urls | {u.rstrip("/").lower() for u in (used_urls or ())}

    def _is_excluded(self, page_url: str, download_url: str) -> bool:
        p_norm = (page_url or "").rstrip("/").lower()
        d_norm = (download_url or "").rstrip("/").lower()
        return (bool(p_norm) and p_norm in self.used_urls) or (bool(d_norm) and d_norm in self.used_urls)

    def _search_pixabay(self, query: str, kind: str) -> List[StockCandidate]:
        if not self.pixabay_key:
            raise RuntimeError("PIXABAY_API_KEY не задан")
        endpoint = "https://pixabay.com/api/" if kind == "photo" else "https://pixabay.com/api/videos/"
        params: Dict[str, Any] = {
            "key": self.pixabay_key,
            "q": query,
            "safesearch": "true",
            "order": "popular",
            "per_page": 40 if kind=="photo" else 100,
        }
        if kind == "photo":
            params["image_type"] = "photo"
        else:
            params["video_type"]="film"
        resp = self.session.get(endpoint, params=params, headers={"User-Agent": USER_AGENT}, timeout=(8, 25))
        if resp.status_code != 200:
            raise RuntimeError(f"Pixabay HTTP {resp.status_code}")
        hits = (resp.json() or {}).get("hits") or []
        out: List[StockCandidate] = []
        for hit in hits:
            if not isinstance(hit, dict):
                continue
            page_url = str(hit.get("pageURL") or "")
            if kind == "photo":
                if hit.get("type")!="photo":continue
                dl = str(hit.get("imageURL") or hit.get("fullHDURL") or hit.get("largeImageURL") or "")
                w, h = int(hit.get("imageWidth") or 0), int(hit.get("imageHeight") or 0)
                if not dl or min(w, h) < 700:
                    continue
                dur = 0.0
            else:
                if hit.get("type")!="film":continue
                videos = hit.get("videos") or {}
                stream = videos.get("medium") or videos.get("large") or {}
                dl = str(stream.get("url") or "")
                w, h = int(stream.get("width") or 0), int(stream.get("height") or 0)
                dur = float(hit.get("duration") or 0)
                if not dl or h < 720 or not portrait_clip(w,h,dur):
                    continue
            if self._is_excluded(page_url, dl):
                continue
            origin_url=str(hit.get("previewURL") or dl) if kind=="photo" else dl
            historical=bool(re.search(r"cdn\.pixabay\.com/(?:photo|video)/(?:19[0-9]{2}|20(?:0[0-9]|1[0-9]|20|21))/",origin_url))
            flags=[hit[k] for k in ("ai_generated","aiGenerated","isAiGenerated") if k in hit]
            ai_generated=any(v is True for v in flags)
            origin_verified=not ai_generated and (historical or (bool(flags) and all(v is False for v in flags)))
            out.append(
                StockCandidate(
                    provider="pixabay",
                    kind=kind,
                    title=str(hit.get("tags") or query),
                    page_url=page_url,
                    download_url=dl,
                    license_name="Pixabay Content License",
                    author=str(hit.get("user") or ""),
                    author_id=str(hit.get("user_id") or ""),
                    collection_id=_collection_metadata(hit),
                    width=w,
                    height=h,
                    duration=dur,
                    tags=str(hit.get("tags") or ""),
                    origin_verified=origin_verified,
                    orientation=video_orientation(w,h) if kind=="video" else "",
                    ai_generated=ai_generated,
                )
            )
        return out

    def _search_pexels(self, query: str, kind: str) -> List[StockCandidate]:
        if not self.pexels_key:
            raise RuntimeError("PEXELS_API_KEY не задан")
        endpoint = "https://api.pexels.com/v1/search" if kind == "photo" else "https://api.pexels.com/videos/search"
        resp = self.session.get(
            endpoint,
            params={"query": query, "per_page": 30, "orientation": "portrait"},
            headers={"Authorization": self.pexels_key, "User-Agent": USER_AGENT},
            timeout=(8, 25),
        )
        if resp.status_code != 200:
            raise RuntimeError(f"Pexels HTTP {resp.status_code}")
        data = resp.json() or {}
        out: List[StockCandidate] = []
        if kind == "photo":
            for item in data.get("photos") or []:
                src = item.get("src") or {}
                dl = str(src.get("large2x") or src.get("large") or src.get("original") or "")
                page_url = str(item.get("url") or "")
                w, h = int(item.get("width") or 0), int(item.get("height") or 0)
                ai_generated = any(item.get(key) is True for key in ("is_ai_generated", "isAiGenerated", "ai_generated"))
                if ai_generated or not dl or min(w, h) < 700 or self._is_excluded(page_url, dl):
                    continue
                out.append(
                    StockCandidate(
                        provider="pexels",
                        kind="photo",
                        title=str(item.get("alt") or query),
                        page_url=page_url or dl,
                        download_url=dl,
                        license_name="Pexels License",
                        author=str(item.get("photographer") or ""),
                        origin_verified=True,
                        width=w,
                        height=h,
                        orientation=video_orientation(w,h),
                        ai_generated=False,
                    )
                )
        else:
            for item in data.get("videos") or []:
                dur = float(item.get("duration") or 0)
                ai_generated = any(item.get(key) is True for key in ("is_ai_generated", "isAiGenerated", "ai_generated"))
                if ai_generated or dur < MIN_VIDEO_DURATION:
                    continue
                files = [f for f in (item.get("video_files") or []) if f.get("file_type") == "video/mp4" and f.get("link")]
                files.sort(key=lambda f: (abs(int(f.get("height") or 0) - 1920), -int(f.get("width") or 0)))
                picked = next((f for f in files if portrait_clip(int(f.get("width") or 0), int(f.get("height") or 0), dur)
                               and int(f.get("height") or 0) >= 720
                               and reel_pixels(int(f.get("width") or 0), int(f.get("height") or 0)) >= MIN_VIDEO_SHORT_SIDE), None)
                if not picked:
                    continue
                page_url = str(item.get("url") or "")
                dl = str(picked.get("link") or "")
                if self._is_excluded(page_url, dl):
                    continue
                user = item.get("user") or {}
                w, h = int(picked.get("width") or 0), int(picked.get("height") or 0)
                out.append(
                    StockCandidate(
                        provider="pexels",
                        kind="video",
                        title=page_url.rstrip("/").split("/")[-1].replace("-", " ") or query,
                        page_url=page_url or dl,
                        download_url=dl,
                        license_name="Pexels License",
                        author=str(user.get("name") or ""),
                        author_id=str(user.get("id") or ""),
                        collection_id=_collection_metadata(item),
                        origin_verified=True,
                        width=w,
                        height=h,
                        duration=dur,
                        orientation=video_orientation(w,h),
                        ai_generated=False,
                    )
                )
        return out

    def _search_unsplash(self, query: str, kind: str) -> List[StockCandidate]:
        if kind != "photo":
            return []
        headers = {"User-Agent": USER_AGENT}
        if self.unsplash_key:
            url = "https://api.unsplash.com/search/photos"
            headers["Authorization"] = f"Client-ID {self.unsplash_key}"
        else:
            raise RuntimeError("UNSPLASH_ACCESS_KEY не задан")
        resp = self.session.get(
            url,
            params={"query": query, "per_page": 12},
            headers=headers,
            timeout=(8, 20),
        )
        if resp.status_code != 200:
            raise RuntimeError(f"Unsplash HTTP {resp.status_code}")
        results = (resp.json() or {}).get("results") or []
        out: List[StockCandidate] = []
        for item in results:
            urls = item.get("urls") or {}
            dl = str(urls.get("regular") or urls.get("full") or "")
            links = item.get("links") or {}
            page_url = str(links.get("html") or "")
            w, h = int(item.get("width") or 0), int(item.get("height") or 0)
            if not dl or min(w, h) < 700 or self._is_excluded(page_url, dl):
                continue
            user = item.get("user") or {}
            out.append(
                StockCandidate(
                    provider="unsplash",
                    kind="photo",
                    title=str(item.get("alt_description") or query),
                    page_url=page_url or dl,
                    download_url=dl,
                    license_name="Unsplash License",
                    author=str(user.get("name") or ""),
                    width=w,
                    height=h,
                )
            )
        return out

    def _search_wikimedia(self, query: str, kind: str) -> List[StockCandidate]:
        ftype = "bitmap" if kind == "photo" else "video"
        params = {
            "action": "query",
            "generator": "search",
            "gsrnamespace": "6",
            "gsrsearch": f"{query} filetype:{ftype}",
            "gsrlimit": "24" if kind=="photo" else "12",
            "prop": "imageinfo",
            "iiprop": "url|size|mime|extmetadata|timestamp",
            "format": "json",
        }
        resp = self.session.get(
            "https://commons.wikimedia.org/w/api.php",
            params=params,
            headers={"User-Agent": USER_AGENT},
            timeout=(8, 25),
        )
        if resp.status_code != 200:
            raise RuntimeError(f"Wikimedia HTTP {resp.status_code}")
        pages = ((resp.json() or {}).get("query") or {}).get("pages") or {}
        out: List[StockCandidate] = []
        for page in pages.values():
            infos = page.get("imageinfo") or []
            if not infos:
                continue
            info = infos[0]
            mime = str(info.get("mime") or "").lower()
            dl = str(info.get("url") or "")
            page_url = str(info.get("descriptionurl") or dl)
            w, h = int(info.get("width") or 0), int(info.get("height") or 0)
            dur = float(info.get("duration") or 0)
            if kind == "photo":
                if mime not in {"image/jpeg", "image/png", "image/webp"} or min(w, h) < 700:
                    continue
            else:
                if mime not in {"video/mp4", "video/webm"} or max(w, h) < 640 or (dur and dur < 3.0):
                    continue
            meta = info.get("extmetadata") or {}
            lic = str((meta.get("LicenseShortName") or {}).get("value") or "").strip()
            lic_low = lic.lower()
            if not lic or any(bad in lic_low for bad in BAD_LICENSE_MARKERS):
                continue
            if not any(ok in lic_low for ok in ("cc0", "public domain", "cc by", "cc-by")):
                continue
            author_raw = str((meta.get("Artist") or {}).get("value") or "")
            author = re.sub(r"<[^>]+>", "", author_raw).strip()[:80]
            if not author:continue
            if self._is_excluded(page_url, dl):
                continue
            out.append(
                StockCandidate(
                    provider="wikimedia",
                    kind=kind,
                    title=str(page.get("title") or query),
                    page_url=page_url,
                    download_url=dl,
                    license_name=lic,
                    license_url=str((meta.get("LicenseUrl") or {}).get("value") or "").replace("http://","https://",1),
                    author=author,
                    origin_verified=bool(re.match(r"(?:19[0-9]{2}|20(?:0[0-9]|1[0-9]|20|21))-",str(info.get("timestamp") or ""))),
                    width=w,
                    height=h,
                    duration=dur,
                )
            )
        return out

    def _search_openverse_photos(self, query: str, kind: str, provider: str) -> List[StockCandidate]:
        """Discover real CC0 photographs from named upstream providers; validate the item page later."""
        if kind != "photo":
            return []
        resp = self.session.get(
            "https://api.openverse.org/v1/images/",
            params={"q": query, "source": provider, "license": "cc0", "category": "photograph", "page_size": 30},
            headers={"User-Agent": USER_AGENT},
            timeout=(6, 15), allow_redirects=False,
        )
        if resp.status_code != 200:
            raise RuntimeError(f"Openverse {provider} HTTP {resp.status_code}")
        out = []
        for item in (resp.json() or {}).get("results") or []:
            if not isinstance(item, dict) or item.get("provider") != provider or item.get("source") != provider:
                continue
            if item.get("license") != "cc0" or str(item.get("license_version")) != "1.0" or item.get("license_url") != "https://creativecommons.org/publicdomain/zero/1.0/":
                continue
            if item.get("category") not in (None, "photograph"):
                continue
            page = str(item.get("foreign_landing_url") or "")
            dl = str(item.get("url") or "")
            author = str(item.get("creator") or "").strip()
            title = str(item.get("title") or query)
            tags = " ".join(str(t.get("name") or "") for t in (item.get("tags") or []) if isinstance(t,dict))
            if not author or not is_safe_public_https_url(page) or not is_safe_public_https_url(dl) or self._is_excluded(page, dl):
                continue
            if re.search(r"(?i)\b(?:ai.generated|generative ai|midjourney|stable diffusion|dall.e)\b", title+" "+tags):
                continue
            try:
                w,h = int(item.get("width") or 0),int(item.get("height") or 0)
            except (TypeError,ValueError):
                continue
            if w and h and min(w,h)<700:
                continue
            out.append(StockCandidate(provider,"photo",title,page,dl,"CC0 1.0",author,width=w,height=h,tags=tags,license_url=item["license_url"]))
        return out

    def _search_stocksnap(self, query: str, kind: str) -> List[StockCandidate]:
        return self._search_openverse_photos(query, kind, "stocksnap")

    def _search_flickr(self, query: str, kind: str) -> List[StockCandidate]:
        return self._search_openverse_photos(query, kind, "flickr")

    def _search_wordpress(self, query: str, kind: str) -> List[StockCandidate]:
        return self._search_openverse_photos(query, kind, "wordpress")

    def _search_public_video_catalog(self, provider_id: str, query: str) -> List[StockCandidate]:
        tokens = re.findall(r"[a-z0-9]+", query.lower())
        stop = {"a", "an", "the", "on", "in", "at", "of", "and", "or", "with", "for", "to", "by", "from"}
        fillers = {"calm", "quiet", "minimalist", "warm", "empty", "dark", "soft", "slow", "gentle", "peaceful"}
        meaningful = [t for t in tokens if t not in stop and t not in fillers]
        if not meaningful:
            meaningful = [t for t in tokens if t not in stop]
        mixkit_kw = (meaningful or tokens or ["nature"])[0]
        configs = {
            "mixkit": {
                "url": f"https://mixkit.co/free-stock-video/{mixkit_kw}/",
                "pattern": r"https://assets\.mixkit\.co/videos/[A-Za-z0-9/_-]+\.mp4",
                "license": "Mixkit Stock Video Free License",
            },
            "coverr": {
                "url": f"https://coverr.co/s?q={quote_plus(query)}&orientation=vertical",
                "pattern": r"https://cdn\.coverr\.co/videos/[A-Za-z0-9/_-]+\.mp4",
                "license": "Coverr Free License",
            },
            "vidsplay": {
                "url": f"https://www.vidsplay.com/?s={quote_plus(query)}",
                "pattern": r"https://www\.vidsplay\.com/wp-content/uploads/[A-Za-z0-9/_-]+\.mp4",
                "license": "Vidsplay Free License",
            },
            "dareful": {
                "url": f"https://dareful.com/?s={quote_plus(query)}",
                "pattern": r"https://[A-Za-z0-9.-]*dareful\.com/[A-Za-z0-9/_-]+\.mp4",
                "license": "CC BY 4.0",
            },
            "beachfront": {
                "url": f"https://www.beachfrontbroll.com/search?q={quote_plus(query)}",
                "pattern": r"https://(?:www\.)?beachfrontbroll\.com/[A-Za-z0-9/_.-]+\.mp4",
                "license": "CC BY 3.0",
            },
            "nps": {
                "url": "https://www.nps.gov/yose/learn/photosmultimedia/videos.htm",
                "pattern": r"https://www\.nps\.gov/[A-Za-z0-9/_.-]+\.mp4",
                "license": "Public Domain (NPS)",
            },
        }
        cfg = configs.get(provider_id)
        if not cfg:
            return []
        resp = self.session.get(
            cfg["url"],
            headers={"User-Agent": "Mozilla/5.0 (compatible; YoursanctuaryBot/2.0)"},
            timeout=(6, 15),
        )
        if resp.status_code != 200:
            raise RuntimeError(f"{provider_id} HTTP {resp.status_code}")
        if provider_id == "coverr":
            found = _coverr_candidates_from_html(resp.text, query, cfg["license"])
            return [cand for cand in found if not self._is_excluded(cand.page_url, cand.download_url)]
        if provider_id == "mixkit":
            found = _mixkit_candidates_from_html(resp.text, query, cfg["license"])
            return [cand for cand in found if not self._is_excluded(cand.page_url, cand.download_url)]
        urls = list(dict.fromkeys(re.findall(cfg["pattern"], resp.text)))
        out: List[StockCandidate] = []
        for mp4_url in urls[:8]:
            full_url = urljoin(cfg["url"], mp4_url)
            if not is_safe_public_https_url(full_url) or self._is_excluded(cfg["url"], full_url):
                continue
            if _ai_generation_marker(mp4_url, full_url, cfg["url"]):
                continue
            out.append(
                StockCandidate(
                    provider=provider_id,
                    kind="video",
                    title=query,
                    page_url=cfg["url"],
                    download_url=full_url,
                    license_name=cfg["license"],
                    author=provider_id,
                    origin_verified=True,
                    ai_generated=False,
                )
            )
        return out

    def _search_mixkit(self, query: str, kind: str) -> List[StockCandidate]:
        return self._search_public_video_catalog("mixkit", query) if kind == "video" else []

    def _search_coverr(self, query: str, kind: str) -> List[StockCandidate]:
        return self._search_public_video_catalog("coverr", query) if kind == "video" else []

    def _search_vidsplay(self, query: str, kind: str) -> List[StockCandidate]:
        return self._search_public_video_catalog("vidsplay", query) if kind == "video" else []

    def _search_dareful(self, query: str, kind: str) -> List[StockCandidate]:
        return self._search_public_video_catalog("dareful", query) if kind == "video" else []

    def _search_beachfront(self, query: str, kind: str) -> List[StockCandidate]:
        return self._search_public_video_catalog("beachfront", query) if kind == "video" else []

    def _search_nps(self, query: str, kind: str) -> List[StockCandidate]:
        return self._search_public_video_catalog("nps", query) if kind == "video" else []

    def search(self, query: str, kind: str, *, min_providers: int = 2) -> StockSearchResult:
        res = StockSearchResult()
        adapters: List[tuple[str, Callable[[], List[StockCandidate]]]] = [
            ("pixabay", lambda: self._search_pixabay(query, kind)),
            ("pexels", lambda: self._search_pexels(query, kind)),
        ]
        if kind == "photo":
            adapters.append(("unsplash", lambda: self._search_unsplash(query, kind)))
        if kind == "photo":
            adapters.extend([("stocksnap", lambda: self._search_stocksnap(query, kind)), ("wordpress", lambda: self._search_wordpress(query, kind)), ("flickr", lambda: self._search_flickr(query, kind))])
        adapters.append(("wikimedia", lambda: self._search_wikimedia(query, kind)))
        if kind == "video":
            for provider_id in PUBLIC_VIDEO_PROVIDERS:
                adapters.append((
                    provider_id,
                    lambda p=provider_id: self._search_public_video_catalog(p, query),
                ))
        # These open catalogs are now owner-authorized; license URL, source
        # page, exact file URL and independent visual inspection still apply.

        successful_providers = 0
        for provider_id, fn in adapters:
            try:
                found = fn()
                res.search_log.append({
                    "provider": provider_id,
                    "query": query,
                    "kind": kind,
                    "status": "ok" if found else "empty",
                    "count": len(found),
                })
                if found:
                    successful_providers += 1
                    res.candidates.extend(found)
                # Если нашли достаточно кандидатов минимум на 2 источниках, экономим время.
                if successful_providers >= min_providers and len(res.candidates) >= 6:
                    break
            except Exception as exc:
                res.search_log.append({
                    "provider": provider_id,
                    "query": query,
                    "kind": kind,
                    "status": "unavailable",
                    "reason": type(exc).__name__,
                })

        # Фиксируем остальные прописанные источники, требующие браузера/платного доступа, для прозрачного отчёта.
        checked_ids = {entry["provider"] for entry in res.search_log}
        for spec in STOCK_SOURCES:
            if spec["id"] not in checked_ids and kind in spec["kinds"] and spec["mode"] == "catalog_only":
                res.search_log.append({
                    "provider": spec["id"],
                    "query": query,
                    "kind": kind,
                    "status": "skipped_no_api",
                    "reason": "requires browser/manual catalog access",
                })
        return res

    def acquire_photos(
        self,
        queries: Sequence[str],
        dest_dir: Path,
        *,
        limit: int = 2,
    ) -> tuple[List[StockCandidate], List[Dict[str, Any]]]:
        acquired: List[StockCandidate] = []
        logs: List[Dict[str, Any]] = []
        seen_urls: set[str] = set()
        for q in queries:
            sr = self.search(q, "photo")
            logs.extend(sr.search_log)
            for cand in sr.candidates:
                if cand.download_url in seen_urls:
                    continue
                seen_urls.add(cand.download_url)
                try:
                    path, sha, size = download_stock_file(
                        cand.download_url,
                        "photo",
                        dest_dir,
                        f"stock-{cand.provider}-{len(acquired)+1}",
                        session=self.session,
                    )
                    if sha.lower() in self.used_hashes:
                        path.unlink(missing_ok=True)
                        continue
                    self.used_hashes.add(sha.lower())
                    cand.local_path = str(path)
                    cand.sha256 = sha
                    cand.bytes_size = size
                    acquired.append(cand)
                    if len(acquired) >= limit:
                        return acquired, logs
                except Exception as exc:
                    logs.append({"provider": cand.provider, "status": "download_failed", "reason": type(exc).__name__})
        return acquired, logs

    def acquire_videos(
        self,
        queries: Sequence[str],
        dest_dir: Path,
        *,
        limit: int = 3,
    ) -> tuple[List[StockCandidate], List[Dict[str, Any]]]:
        acquired: List[StockCandidate] = []
        logs: List[Dict[str, Any]] = []
        seen_urls: set[str] = set()
        for q in queries:
            sr = self.search(q, "video")
            logs.extend(sr.search_log)
            for cand in sr.candidates:
                if cand.download_url in seen_urls:
                    continue
                seen_urls.add(cand.download_url)
                try:
                    path, sha, size = download_stock_file(
                        cand.download_url,
                        "video",
                        dest_dir,
                        f"clip-{cand.provider}-{len(acquired)+1}",
                        session=self.session,
                        timeout=(10, 90),
                    )
                    if sha.lower() in self.used_hashes:
                        path.unlink(missing_ok=True)
                        continue
                    self.used_hashes.add(sha.lower())
                    cand.local_path = str(path)
                    cand.sha256 = sha
                    cand.bytes_size = size
                    acquired.append(cand)
                    break  # Берём по 1 уникальному клипу на каждый сценарный запрос, чтобы не дублировать сцену.
                except Exception as exc:
                    logs.append({"provider": cand.provider, "status": "download_failed", "reason": str(exc)[:140]})
            if len(acquired) >= limit:
                break
        return acquired, logs


