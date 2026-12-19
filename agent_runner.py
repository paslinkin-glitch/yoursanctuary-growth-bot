"""Мгновенный раннер задач из Telegram (замена часовому циклу ChatGPT).

Запускается из .github/workflows/instant-agent-run.yml по repository_dispatch
или workflow_dispatch. Читает обязательный OPERATOR.md при активном поручении,
разводит модели, учитывает usage.total_tokens, использует поиск по
прописанным стокам + FFmpeg/Pillow, реальный авто-QA и прямую отправку файлов
в Telegram с кнопками согласования и публикации.
"""
from __future__ import annotations
import reel_learning
import reel_control
import reel_resume

import ipaddress
import json
import logging
import os
import re
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlsplit

import requests

from agent_execution import requested_kind, task_order, reel_signal_context, analytics_report, remember_postzen_reels, refresh_reel_observations

from ai_client import (
    DeepSeekError,
    ModelRouter,
    TokenBudgetExceeded,
    TokenBudgetTracker,
    extract_json_object,
)
from config import BASE_DIR, RUN_LIMITS, db_path, ensure_runtime_dirs, env, env_bool, load_env
from db import GrowthDB
from media_pipeline import build_video_reel, render_editorial_photo
from qa_gate import QAResult, audit_photo, audit_text, audit_video, media_caption_policy, caption_policy_instruction
from operator_contract import load_contract, text_gate_passed
from media_production import prepare_media, checkpoint as media_checkpoint, run_cli as media_cli, dump as media_dump, CAT as MEDIA_CATALOG, git_run as media_git, ReelBlocked, build_reel_blocker
from reel_brief import parse_short_reel_brief
from cloud_visual_qa import exact_hash, VisualTransportError
from stock_media import StockAggregator, StockCandidate
from telegram_client import TelegramAPI, TelegramError, delivery_diagnostic
from webhook_bridge import AUDIENCE, review_key

log = logging.getLogger("instant_agent_runner")

REPORTS_DIR = BASE_DIR / "reports" / "agent"
DRAFTS_MEDIA_DIR = BASE_DIR / "state" / "media" / "instant"

ROUTER_SYSTEM = (
    "Ты — компактный роутер поручений для проекта «Твое пространство» (yoursanctuary.ru).\n"
    "Определи тип задачи по сообщению владельца и верни строго JSON:\n"
    '{"kind": "text|photo|video", "complex": false, "aspect": "4:5|9:16", '
    '"stock_queries": ["3 коротких английских смысловых запроса для стоков"], '
    '"visual_title": "для фото оригинальный короткий русский титр 1–5 слов обязателен, пусто только если владелец явно просит без текста; для видео короткий русский титр 1–5 слов обязателен, пусто только при явном запрете текста/типографики; отзыв «нет текста и типографики» — требование, а не запрет", '
    '"visual_subtitle": "подзаголовок до 6 слов или пусто", '
    '"needs_text_caption": true, "concept":"для фото визуальная идея, для Reels только эмоция и тематическая цель до отбора", "brand_connection":"для медиа связь с продуктом"}\n'
    "Правила: если просят ролик/видео/Reels/Shorts -> kind='video', aspect='9:16'; "
    "если просят фото/картинку/обложку/слайд -> kind='photo'; иначе kind='text'. "
    "Для Reels НЕ придумывай сценарий или конкретных персонажей до поиска. concept — только эмоция и общая тематическая цель, без обязательной выдуманной сцены; brand_connection — цель связи с продуктом. stock_queries — 3 разных коротких английских смысловых запроса для всех Reels: один о видимом движении/действии, один о среде/пространстве/природе, один об эмоции/атмосфере или самостоятельном финале. Не копируй буквальный сюжет целиком и не делай один предмет единственной темой; буквальный персонаж/предмет допустим не более чем в одном запросе, если владелец не назвал его обязательным. Если точного совпадения сюжета нет, разрешено подбирать комплементарные кадры по теме и эмоции. Не зацикливайся на одном сюжете. Если после двух поисковых циклов связный story-план не складывается, допустим атмосферный монтаж по эмоции и мотиву; не продолжай бесконечный story-поиск. Владелец явно назвал обязательные предметы — учитывай их. Сценарий будет выбран после независимого осмотра. Титр и подпись должны выражать эмоцию, а не обещать отсутствующие конкретные кадры. "
    "Для любого фото по умолчанию придумай короткое содержательное название самого визуального сюжета (не название бренда, не подпись к посту); visual_subtitle опционален. Пустой visual_title допустим только при явно заказанном фото без текста. complex=true только для сложных аналитических разборов или длинных стратегий."
)

WRITER_SYSTEM = (
    "Ты — редактор бренда «Твое пространство» (yoursanctuary.ru).\n"
    "Пиши живым, спокойным, современным русским языком в эстетике Quiet Luxury / кино повседневности.\n"
    "Правила: не используй термины «медитация», «терапия», «лечит», «психоанализ», «эзотерика», "
    "эмодзи, хэштеги, агрессивные призывы («успей», «подпишись»), старый слоган и латинское имя.\n"
    "Для фото и видео подпись должна быть компактной (до 500 символов, чтобы поместиться в подпись Telegram)."
)

REWRITE_SYSTEM = (
    "Ты — редактор. Переработай черновик строго по замечаниям QA, сохраняя смысл поручения владельца "
    "и чистоту стиля (без эмодзи, без клише, до 500 символов для медиа-подписи)."
)


DEFAULT_REVIEW_WEBHOOK_URL = "https://telegram-review.yoursanctuary-growth.workers.dev"
# Owner-authorized temporary manual visual review mode; no automatic artistic acceptance.
CLOUDFLARE_VISION_ENABLED = False
CLOUDFLARE_VISION_PAUSE_REASON = "Независимая визуальная проверка Cloudflare временно отключена владельцем."


def _is_valid_worker_url(raw_url: str) -> bool:
    try:
        parsed = urlsplit(str(raw_url or "").strip())
    except ValueError:
        return False
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        return False
    if parsed.path not in {"", "/"} or parsed.query or parsed.fragment:
        return False
    host = parsed.hostname.lower().strip("[]")
    if host == "localhost" or host.endswith(".internal"):
        return False
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            return False
    except ValueError:
        pass
    return True


class D1Bridge:
    """Клиент к Cloudflare Worker (/internal/tasks/* и /internal/drafts/*) через OIDC или X-Review-Key."""

    def __init__(self, base_url: str, *, bot_token: str = "", session: Optional[requests.Session] = None):
        self.base_url = (base_url or "").strip().rstrip("/")
        self.bot_token = (bot_token or "").strip()
        self.session = session or requests.Session()
        self._oidc_token = ""
        self._oidc_fetched_at = 0.0

    @classmethod
    def from_env(cls, payload: Optional[Dict[str, Any]] = None) -> Optional["D1Bridge"]:
        if payload is None:
            payload = build_event_payload_from_env()
        payload_url = str((payload or {}).get("worker_url") or "").strip().rstrip("/")
        env_url = env("YS_REVIEW_WEBHOOK_URL").rstrip("/")
        if payload_url:
            if _is_valid_worker_url(payload_url):
                return cls(payload_url, bot_token=env("TG_BOT_TOKEN"))
            log.warning("Некорректный worker_url в payload, используем YS_REVIEW_WEBHOOK_URL")
        if not env_url:
            return None
        return cls(env_url, bot_token=env("TG_BOT_TOKEN"))

    def _headers(self) -> Dict[str, str]:
        headers: Dict[str, str] = {"Content-Type": "application/json"}
        oidc_url = env("ACTIONS_ID_TOKEN_REQUEST_URL")
        oidc_auth = env("ACTIONS_ID_TOKEN_REQUEST_TOKEN")
        if oidc_url and oidc_auth:
            if not self._oidc_token or time.monotonic()-self._oidc_fetched_at>=120:
                res = self.session.get(
                    oidc_url,
                    params={"audience": AUDIENCE},
                    headers={"Authorization": f"Bearer {oidc_auth}"},
                    timeout=(5, 15),
                    allow_redirects=False,
                )
                if res.status_code == 200:
                    self._oidc_token = str(res.json().get("value") or "")
                    self._oidc_fetched_at = time.monotonic()
                else:
                    self._oidc_token = ""
            if self._oidc_token:
                headers["Authorization"] = f"Bearer {self._oidc_token}"
        if self.bot_token:
            headers["X-Review-Key"] = review_key(self.bot_token, "review-bridge")
        return headers

    def _request(self, method: str, path: str, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        if not self.base_url:
            raise RuntimeError("YS_REVIEW_WEBHOOK_URL не задан")
        # Read-only state checks may safely repeat after a transient transport
        # error. Never repeat an uncertain write/claim/Telegram operation.
        for attempt in range(2 if method=="GET" else 1):
            try:
                res = self.session.request(method,f"{self.base_url}{path}",json=payload,headers=self._headers(),timeout=(5,20),allow_redirects=False)
            except (requests.exceptions.Timeout,requests.exceptions.ConnectionError):
                if method!="GET" or attempt:raise
                continue
            if method=="GET" and attempt==0 and res.status_code in (429,500,502,503,504):continue
            break
        if res.status_code != 200:
            raise RuntimeError(f"D1 bridge {path} HTTP {res.status_code}")
        return res.json()

    def vision_review(self, prompt: str, images: List[str]) -> Dict[str, Any]:
        """Independent visual inspection. OIDC only; never forward credentials to an event-supplied host."""
        if not CLOUDFLARE_VISION_ENABLED:
            raise RuntimeError(CLOUDFLARE_VISION_PAUSE_REASON)
        if self.base_url != DEFAULT_REVIEW_WEBHOOK_URL:
            raise RuntimeError("Недоверенный адрес независимого визуального рецензента")
        self._oidc_token = ""
        headers = self._headers()
        authorization = headers.get("Authorization")
        if not authorization:
            raise RuntimeError("Нет GitHub OIDC для независимой визуальной проверки")
        res = self.session.post(
            DEFAULT_REVIEW_WEBHOOK_URL + "/internal/vision/review",
            json={"prompt": prompt, "images": images},
            headers={"Authorization": authorization, "Content-Type":"application/json"},
            timeout=(8, 110), allow_redirects=False,
        )
        if res.status_code != 200:
            if res.status_code in (429,500,502,503,504):raise VisualTransportError(f"Независимая визуальная проверка временно недоступна: HTTP {res.status_code}")
            raise RuntimeError(f"Независимая визуальная проверка недоступна: HTTP {res.status_code}")
        return res.json()

    def pause_state(self) -> Dict[str, Any]:
        return self._request("GET", "/internal/agent-pause")

    def fetch_pending_tasks(self) -> Dict[str, Any]:
        return self._request("GET", "/internal/tasks/pending")

    def claim_task(self, update_id: int) -> Dict[str, Any]:
        return self._request("POST", "/internal/tasks/claim", {"update_id": int(update_id)})

    def finish_task(
        self,
        update_id: int,
        status: str,
        *,
        result_path: Optional[str] = None,
        commit_sha: Optional[str] = None,
    ) -> None:
        self._request(
            "POST",
            "/internal/tasks/finish",
            {
                "update_id": int(update_id),
                "status": status,
                "result_path": result_path,
                "commit_sha": commit_sha,
            },
        )

    def save_draft(
        self,
        *,
        draft_id: str,
        task_update_id: Optional[int],
        kind: str,
        caption: str,
        artifact_path: str = "",
        admin_message_id: Optional[int] = None,
        telegram_file_id: Optional[str] = None,
        status: str = "pending",
    ) -> None:
        self._request(
            "POST",
            "/internal/drafts/save",
            {
                "draft_id": draft_id,
                "task_update_id": task_update_id,
                "kind": kind,
                "caption": caption,
                "artifact_path": artifact_path,
                "admin_message_id": admin_message_id,
                "telegram_file_id": telegram_file_id,
                "status": status,
            },
        )

    def get_draft(self, draft_id: str = "latest") -> Optional[Dict[str, Any]]:
        res = self._request("GET", f"/internal/drafts/get?draft_id={draft_id or 'latest'}")
        return res.get("draft")

    def mark_published(self, draft_id: str, channel_message_id: Optional[int]) -> None:
        self._request(
            "POST",
            "/internal/drafts/mark-published",
            {"draft_id": draft_id, "channel_message_id": channel_message_id},
        )


def fallback_route_prompt(prompt: str) -> Dict[str, Any]:
    low = (prompt or "").lower()
    if any(w in low for w in ("видео", "рилс", "reels", "shorts", "ролик", "клип", "монтаж")):
        kind = "video"
        aspect = "9:16"
    elif any(w in low for w in ("фото", "картин", "изображ", "облож", "слайд", "постер", "визуал")):
        kind = "photo"
        aspect = "9:16" if any(s in low for s in ("9:16", "сторис", "stories", "вертикал")) else "4:5"
    else:
        kind = "text"
        aspect = "4:5"

    # Базовые безопасные запросы на английском для стоков.
    if any(w in low for w in ("дожд", "ливн", "окн")):
        queries = ["rain on window", "misty window dark", "quiet evening rain"]
    elif any(w in low for w in ("туман", "лес", "природ", "утро")):
        queries = ["misty forest morning", "fog landscape calm", "morning light trees"]
    elif any(w in low for w in ("город", "улиц", "ночь", "свет")):
        queries = ["night city quiet street", "minimalist architecture light", "evening lamp shadow"]
    elif any(w in low for w in ("кофе", "комнат", "дом", "тишин")):
        queries = ["minimalist interior calm", "warm morning coffee shadow", "empty quiet room light"]
    else:
        queries = ["minimalist light shadow", "calm misty nature", "quiet interior architecture"]

    return {
        "kind": kind,
        "complex": len(prompt) > 600 or "аналитик" in low or "стратег" in low,
        "aspect": aspect,
        "stock_queries": queries,
        "visual_title": "",
        "visual_subtitle": "",
        "needs_text_caption": True,
    }



def _reel_editorial_hint():
    """Use only repeated vocabulary, never inject prior prompts or captions."""
    from collections import Counter
    try:
        from manual_media_preview import _recent_reels
        rows = _recent_reels()
        counts = Counter()
        for _, title, caption, _ in rows:
            tokens = re.findall(r"[а-яё]{4,}", (title+" "+caption).casefold())
            counts.update(sorted({"тишина/тише/тихий" if re.match("тих|тиш",w) else w
                            for w in tokens if w not in {"когда","только","этот","тебя","если","чтобы","которой"}}))
        repeated = [word for word,n in counts.most_common(8) if n>=2]
        if not repeated:
            return ""
        return ("\nВ недавних Reels повторяются слова «"+", ".join(repeated)+"». "
                "Избегай их в авторском титре и подписи. Дай одну конкретную, естественную фразу. "
                "Сохраняй заданные владельцем слова и смысл.\n")
    except (ImportError, OSError, ValueError, TypeError, AttributeError):
        return ""

# Shared editorial history for free photo and Reels briefs. Specific briefs stay intact.
_STORIES = {
    "ждать, пока в окне зажжётся свет": ("person waiting outside", "light in window"),
    "пытаться рассмешить того, кто сердится": ("friends laughing", "funny face"),
    "заботиться по привычке, даже когда никто не видит": ("setting table", "two cups"),
    "замедлить шаг, чтобы идти рядом": ("two people walking", "walking shoes"),
    "передумать уходить и задержаться ещё на минуту": ("hand on doorknob", "open door"),
    "узнать близкого человека по почерку": ("reading letter", "handwritten note"),
    "оставить другому лучшую часть": ("sharing food", "sliced fruit"),
    "достать из кармана забытую вещь": ("coat pocket", "hand holding ticket"),
    "не сговариваясь сделать одно и то же": ("friends together", "hands reaching"),
    "научить другого тому, чему когда-то учили тебя": ("teaching hands", "tying shoelaces"),
    "заметить, как изменился знакомый двор": ("looking outside", "empty swing"),
}

_NATURE = (
    ("горное ущелье и низкие облака", r"горн|ущель|mountain|foggy valley", ("mountain mist", "clouds over peaks", "foggy valley")),
    ("река во время оттепели", r"spring stream|river ice|оттепел|льдин|ледоход|thaw|melting ice", ("melting ice", "spring stream", "river ice")),
    ("степь перед грозой", r"windy grassland|степ|гроз|prairie|thunder|storm", ("storm clouds", "windy grassland", "lightning plains")),
    ("осенний лес после дождя", r"осен|листв|autumn|fallen leaves", ("autumn rain", "wet leaves", "autumn forest")),
    ("ночное небо над озером", r"night lake|зв[её]зд|ночн|stars|night sky|milky way", ("night lake", "stars reflection", "milky way lake")),
    ("иней на рассвете", r"frozen grass|иней|инея|мороз|frost|rime", ("frost branches", "frozen grass", "frost sunrise")),
    ("весенний ветер в саду", r"цветен|сад[ау]? |blossom|orchard", ("spring orchard", "apple blossom", "petals wind")),
    ("прибой у северных скал", r"прибой|sea cliffs|rocky waves|rough ocean", ("sea cliffs", "rocky waves", "rough ocean")),
    ("ветер на песчаных дюнах", r"дюн|dune|desert", ("sand dunes", "wind blowing sand", "desert ripples")),
    ("водопад в каньоне", r"водопад|waterfall|canyon", ("canyon waterfall", "water spray", "river gorge")),
    ("облака над вулканом", r"вулкан|volcano|volcanic", ("volcano clouds", "volcanic valley", "lava rocks")),
    ("летний ливень", r"rain puddles|rain on leaves|\bлет[оау]\b|летн|summer|beach|пляж|отпуск", ("summer rain", "rain puddles", "rain on leaves")),
)


def nature_direction(prompt, kind):
    if kind not in ("photo", "video"):
        return None
    # Opt in only for open briefs. Unknown words may name a place, season or story.
    if re.search(r"\b(?:фото|изображение|видео|фотография)\s+природы\b", prompt, re.I):
        return None
    generic = (r"сделай|создай|подготовь|сними|собери|давай|мне|нуж[а-я]*|пожалуйста|"
               r"ещ[её]|один|одн[ауо]|нов[а-я]*|следующ[а-я]*|атмосферн[а-я]*|органическ[а-я]*|"
               r"рил[сз][а-я]*|риллс|reels?|фото|фотографи[а-я]*|изображени[а-я]*|картинк[а-я]*|видео|ролик|"
               r"для|в|на|о|про|с|по|публикаци[а-я]*|пост|инстаграм[а-я]*|instagram|телеграм[а-я]*|telegram|"
               r"природ[а-я]*|разнообразн[а-я]*|красив[а-я]*|тему|сам|выбери|без|текста|титров|надписей")
    words = re.findall(r"\w+", prompt.casefold())
    if not words or any(not re.fullmatch(generic, w) for w in words):
        return None
    rows = {}
    if MEDIA_CATALOG.is_file():
        for e in json.loads(MEDIA_CATALOG.read_text(encoding="utf-8")).get("entries", []):
            if e.get("status") == "accepted" and str(e.get("task_ref")).isdigit():
                rows[(int(e["task_ref"]), e.get("kind"))] = " ".join(
                    str(e.get(k, "")) for k in ("title", "story_key", "scene_key", "description"))
    for path in sorted(REPORTS_DIR.glob("task-*-*.manual-review.json"), reverse=True)[:24]:
        try:
            row = json.loads(path.read_text(encoding="utf-8"))
            if row.get("delivery_status") != "verified" or row.get("kind") not in ("photo", "video"):
                continue
            key = (int(row["update_id"]), "image" if row["kind"] == "photo" else "video")
            rows[key] = " ".join([rows.get(key, ""), str(row.get("caption", "")), str(row.get("editorial_direction", "")),
                                  " ".join(str(q.get("query", "")) for q in row.get("searches", []) if isinstance(q, dict)),
                                  " ".join(str(c.get("page_url", "")) for c in row.get("sources", []))])
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            continue
    recent = [rows[k].casefold().replace("-", " ").replace("_", " ") for k in sorted(rows, reverse=True)[:6]]
    def score(item):
        hits = [i for i, text in enumerate(recent) if item[0] in text or re.search(item[1], text)]
        return (0 in hits, len(hits), -min(hits, default=7), (_NATURE.index(item) - len(rows) % len(_NATURE)) % len(_NATURE))
    pool = _NATURE if sum("драматургическое направление:" in t for t in recent) >= 4 and not any(re.search(_NATURE[-1][1], t) for t in recent) else _NATURE[:-1]
    theme = min(pool, key=score)
    available = [s for s in _STORIES if not any(s in t for t in recent)] or list(_STORIES)
    story = available[(len(rows) * 3) % len(available)]
    return theme[0] + ". Драматургическое направление: " + story, [*_STORIES[story], theme[2][0]]


def classify_prompt(prompt: str, router: ModelRouter) -> Dict[str, Any]:
    base = fallback_route_prompt(prompt)
    direction = nature_direction(prompt, base["kind"])
    hint = ""
    if direction:
        base["stock_queries"] = direction[1]
        base["_nature"] = direction[0]
        hint = "\nНачни с человеческого действия. " + direction[0] + (
            ". Это ориентир, придумай собственную бытовую деталь. Природная среда вторична. "
            "Дай в JSON дополнительно human_queries — два коротких английских запроса "
            "для поиска жеста и связанного предмета. В титре оставь живую реплику или наблюдение. "
            "Для Reels пока только мотив и поисковые запросы, без утверждения сюжета до просмотра."
        )
    signals = reel_signal_context() if base["kind"]=="video" else None
    if not router.has_text_model:
        return base
    try:
        res = router.complete("complex" if base["kind"]=="video" and env("YS_ASTRA_REELS")=="1" else "route", load_contract().prompt(ROUTER_SYSTEM + hint + (_reel_editorial_hint() if base["kind"]=="video" else ""), "3"), f"Поручение: {prompt[:1200]}" + ("\nФактические сигналы Reels: "+json.dumps(signals,ensure_ascii=False,separators=(",",":")) if signals else ""), response_json=True, max_tokens=1400 if base["kind"]=="video" and env("YS_ASTRA_REELS")=="1" else (750 if base["kind"] in {"photo","video"} else None))
        parsed = extract_json_object(res.text)
        kind = str(parsed.get("kind") or base["kind"]).lower()
        if kind not in {"text", "photo", "video"}:
            kind = base["kind"]
        aspect = str(parsed.get("aspect") or base["aspect"])
        if aspect not in {"4:5", "9:16"}:
            aspect = "9:16" if kind == "video" else "4:5"
        raw_queries = [str(q).strip() for q in (parsed.get("stock_queries") or []) if str(q).strip()]
        if direction:
            human = parsed.get("human_queries")
            if (isinstance(human, list) and len(human) == 2 and
                    all(isinstance(q, str) and re.fullmatch(r"[A-Za-z][A-Za-z -]{2,55}", q.strip()) for q in human)):
                queries = [q.strip().lower() for q in human] + [direction[1][-1]]
                if len(set(queries)) == 3:
                    base["stock_queries"] = queries
        # Если в самом промпте явный маркер видео/фото, доверяем и ему.
        if base["kind"] == "video" and kind != "video":
            kind = "video"
            aspect = "9:16"
        elif base["kind"] == "photo" and kind == "text":
            kind = "photo"
            aspect = base["aspect"]
        return {
            "kind": kind,
            "complex": bool(parsed.get("complex", base["complex"])),
            "aspect": aspect,
            "stock_queries": base["stock_queries"] if direction else (raw_queries[:3] or base["stock_queries"]),
            **({"_nature": direction[0]} if direction else {}),
            "visual_title": str(parsed.get("visual_title") or "")[:60],
            "visual_subtitle": str(parsed.get("visual_subtitle") or "")[:80],
            "needs_text_caption": bool(parsed.get("needs_text_caption", True)),
            "concept": str(parsed.get("concept") or "")[:500],
            "brand_connection": str(parsed.get("brand_connection") or "")[:400],
            **({"reel_signals": signals} if signals else {}),
        }
    except TokenBudgetExceeded:
        raise
    except Exception as exc:
        if base["kind"]=="video" and env("YS_ASTRA_REELS")=="1":
            raise
        log.warning("Fallback маршрутизации (%s): %s", type(exc).__name__, exc)
        return base


def _fallback_copy(prompt: str) -> str:
    return (
        "Вечер становится тише, когда не нужно принимать лишних решений.\n\n"
        "Одна законченная сцена без бесконечной ленты и шума.\n\n"
        "Твое пространство · yoursanctuary.ru"
    )


def compact_media_caption(text: str, target: int = 450) -> str:
    """Use complete sentences only. Never silently cut words or fabricate text.
    The exact returned candidate still must pass independent text QA.
    """
    clean=(text or "").strip()
    units=lambda value:len(value.encode("utf-16-le"))//2
    if units(clean)<=target:
        return clean
    # Sentence boundaries; punctuation in URLs/decimal numbers is not a boundary.
    ends=[m.end() for m in re.finditer(r"[.!?…]+(?:[»”\"')]+)?(?=\s|$)",clean)]
    prefixes=[clean[:end].strip() for end in ends if units(clean[:end].strip())<=target]
    # If a single indivisible sentence is too long, let normal QA reject it
    # and require an autonomous rewrite. Never hand a fragment to the owner.
    return prefixes[-1] if prefixes else clean


def draft_copy(prompt: str, route_info: Dict[str, Any], router: ModelRouter) -> str:
    if not router.has_text_model:
        return _fallback_copy(prompt)
    role = "complex" if (route_info.get("complex") and route_info["kind"] == "text") else "draft"
    is_media = route_info["kind"] in {"photo","video"}
    policy=media_caption_policy(prompt,route_info["kind"]) if is_media else None
    limit_hint = "200–350 символов, одна или две законченные фразы" if is_media else "до 1400 символов"
    user_msg = (
        f"Поручение владельца: {prompt}\n" +
        (("Человеческая история. "+route_info["_nature"]+". Поисковые детали: "+", ".join(route_info["stock_queries"][:2])+". Титр: "+str(route_info.get("visual_title") or "")+". Развей реплику через поступок. Не повторяй титр и не объясняй мораль.\n") if route_info.get("_nature") else "") +
        f"Формат: {route_info['kind']} ({limit_hint}).\n"+
        (_reel_editorial_hint() if route_info["kind"]=="video" else "")+
        (("Эмоциональная тема до отбора клипов: " if route_info["kind"]=="video" else "Замысел медиа: ")+str(route_info.get("concept") or "")+"\n" if route_info["kind"] in {"photo","video"} else "")+
        ("Напиши ТОЛЬКО короткую подпись к будущему медиаматериалу, не описание задания и не план. Сам визуал будет подготовлен отдельно. Для видео до просмотра не утверждай, что действие показано в кадре. Допустимы самостоятельная реплика или бытовая миниатюра. Не более 350 символов. Законченная мысль, без служебных пояснений. "+caption_policy_instruction(policy) if is_media else "Напиши готовый текст (без пояснений и без кавычек).")
    )
    res = router.complete(role, load_contract().prompt(WRITER_SYSTEM, "3"), user_msg, temperature=0.4 if is_media else 0.7,max_tokens=220 if is_media else None)
    return compact_media_caption(res.text) if is_media else res.text.strip()


def rewrite_copy(prompt: str, draft_text: str, qa_hint: str, kind: str, router: ModelRouter) -> str:
    if not router.has_text_model:
        return draft_text
    is_media=kind in {"photo","video"}
    policy=media_caption_policy(prompt,kind) if is_media else None
    limit_hint = "200–350 символов; только 1–2 короткие законченные фразы без пояснений" if is_media else "до 1400 символов"
    res = router.complete(
        "rewrite",
        load_contract().prompt(REWRITE_SYSTEM, "3")+("\nПереработай исключительно текст подписи. Сам визуал не входит в этот этап. "+caption_policy_instruction(policy) if is_media else ""),
        f"Контекст владельца: {prompt[:600]}\nПредыдущий текст:\n{draft_text[:1500]}\nЗамечания QA: {qa_hint}\nЛимит: {limit_hint}.",
        temperature=0.25 if is_media else 0.5,
        max_tokens=180 if is_media else None,
    )
    return compact_media_caption(res.text) if is_media else res.text.strip()


def approval_keyboard(draft_id: str) -> Dict[str, Any]:
    return {
        "inline_keyboard": [
            [
                {"text": "✅ Утвердить", "callback_data": f"draft:yes:{draft_id}"},
                {"text": "🔄 Переделать", "callback_data": f"draft:no:{draft_id}"},
            ],
            [
                {"text": "📢 Опубликовать в канал", "callback_data": f"publish:go:{draft_id}"},
            ],
        ]
    }


def _save_report(task_id: str, payload: Dict[str, Any]) -> Path:
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    path = REPORTS_DIR / f"task-{task_id}.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def _stage_totals(entries: List[Dict[str, Any]]) -> Dict[str, int]:
    totals: Dict[str, int] = {}
    for entry in entries:
        key = str(entry.get("stage") or entry.get("role") or "other")
        totals[key] = totals.get(key, 0) + int(entry.get("total_tokens") or 0)
    return totals


class MediaDeliveryUncertain(RuntimeError):
    """Preserve drafted status and never re-send an uncertain document."""

    def __init__(self, message, diagnostic=None):
        super().__init__(message)
        self.diagnostic = diagnostic


class InstantAgentRunner:
    def __init__(
        self,
        *,
        db: GrowthDB,
        telegram: Optional[TelegramAPI],
        router: ModelRouter,
        stock: StockAggregator,
        d1: Optional[D1Bridge] = None,
    ):
        self.db = db
        self.telegram = telegram
        self.router = router
        self.stock = stock
        self.d1 = d1
        self.started_at_ms = int(time.time() * 1000)
        self.reel_observations_refreshed = False

    def _require_private_admin(self) -> str:
        if not self.telegram:
            raise RuntimeError("TelegramAPI не настроен")
        admin = self.telegram.admin_chat_id
        if not admin:
            raise RuntimeError("TG_ADMIN_CHAT_ID не задан")
        return admin

    def _notify_owner_once(self, uid: int, key: str, text: str) -> None:
        """One plain-language notice per task and notice type; never fail the run."""
        if not self.telegram or not getattr(self.telegram, "admin_chat_id", ""):
            return
        meta_key = f"notice:{key}:{uid}"
        try:
            if self.db.get_meta(meta_key):
                return
        except Exception:
            pass
        try:
            msg = self.telegram.send_message(self.telegram.admin_chat_id, text)
            if isinstance(msg, dict) and msg.get("message_id"):
                try:
                    self.db.set_meta(meta_key, "1")
                except Exception:
                    log.warning("Не удалось сохранить отметку уведомления %s", meta_key)
        except Exception:
            log.exception("Не подтверждена отправка уведомления %s", meta_key)

    def _deliver_draft_to_admin(
        self,
        *,
        draft_id: str,
        kind: str,
        caption: str,
        artifact_path: Optional[Path],
        media_meta: Dict[str, Any],
    ) -> Tuple[Optional[int], Optional[str]]:
        admin = self._require_private_admin()
        kb = approval_keyboard(draft_id)
        if kind == "photo" and artifact_path and artifact_path.is_file():
            if len(caption) <= 1024:
                res = self.telegram.send_media_to(admin, str(artifact_path), caption=caption, reply_markup=kb)
                return res.get("message_id"), res.get("file_id")
            res = self.telegram.send_media_to(admin, str(artifact_path), caption=caption[:1000])
            msg = self.telegram.send_message(admin, caption, reply_markup=kb)
            return msg.get("message_id") or res.get("message_id"), res.get("file_id")

        if kind == "video" and artifact_path and artifact_path.is_file():
            w = int(media_meta.get("width") or 1080)
            h = int(media_meta.get("height") or 1920)
            dur = int(round(float(media_meta.get("duration") or 10)))
            if len(caption) <= 1024:
                res = self.telegram.send_video_file(
                    admin, str(artifact_path), caption=caption, width=w, height=h, duration=dur, reply_markup=kb
                )
                return res.get("message_id"), res.get("file_id")
            res = self.telegram.send_video_file(admin, str(artifact_path), caption=caption[:1000], width=w, height=h, duration=dur)
            msg = self.telegram.send_message(admin, caption, reply_markup=kb)
            return msg.get("message_id") or res.get("message_id"), res.get("file_id")

        msg = self.telegram.send_message(admin, caption, reply_markup=kb)
        return msg.get("message_id"), None

    def prepare_caption(self,effective_prompt,route_info):
        """The same author/QA/repair cycle serves live orders and read-only validation."""
        kind=route_info["kind"]
        caption=draft_copy(effective_prompt,route_info,self.router)
        caption_policy=media_caption_policy(effective_prompt,kind) if kind in {"photo","video"} else None
        text_qa=audit_text(effective_prompt,caption,self.router,max_chars=600 if kind!="text" else 3700,media_policy=caption_policy)
        for _ in range(2):
            if text_gate_passed(text_qa) or self.router.tracker.remaining_run_tokens()<600:break
            if caption_policy and text_qa.checks.get("ai_qa",{}).get("status")=="error" and not text_qa.checks.get("deterministic",{}).get("issues"):break
            media_checkpoint(self)
            hint=text_qa.fix_hint or "; ".join(text_qa.issues)
            caption=rewrite_copy(effective_prompt,caption,hint,kind,self.router)
            text_qa=audit_text(effective_prompt,caption,self.router,max_chars=600 if kind!="text" else 3700,media_policy=caption_policy)
        if not text_gate_passed(text_qa):raise RuntimeError("Текст не прошёл обязательную проверку по манифесту: "+("; ".join(text_qa.issues) or "нет подтверждённой оценки"))
        return caption,text_qa

    def repair_short_caption(self,effective_prompt,caption,kind):
        """Editorial repair for an owner caption; hard manifest violations still block."""
        caption_policy=media_caption_policy(effective_prompt,kind)
        text_qa=audit_text(effective_prompt,caption,self.router,max_chars=600,media_policy=caption_policy)
        for _ in range(2):
            if text_gate_passed(text_qa) or self.router.tracker.remaining_run_tokens()<600:break
            deterministic=text_qa.checks.get("deterministic",{}).get("issues") or []
            if deterministic or text_qa.checks.get("ai_qa",{}).get("status")=="error":break
            media_checkpoint(self)
            hint=text_qa.fix_hint or "; ".join(text_qa.issues)
            caption=rewrite_copy(effective_prompt,caption,hint,kind,self.router)
            text_qa=audit_text(effective_prompt,caption,self.router,max_chars=600,media_policy=caption_policy)
        return caption,text_qa

    def process_task(
        self,
        *,
        update_id: int,
        prompt: str,
        revision_context: str = "",
        extra_used_hashes: Optional[set[str]] = None,
    ) -> Dict[str, Any]:
        if update_id == 318525761:
            raise RuntimeError("Замороженное владельцем поручение")
        contract = load_contract()
        log.info("OPERATOR_MANIFEST_SHA256=%s", contract.sha256)
        tokens_before = self.router.tracker.used_tokens
        calls_before = len(self.router.tracker.history)
        from reel_edits import is_edit,revision,choose
        editing=is_edit(prompt)
        if editing and CLOUDFLARE_VISION_ENABLED:raise RuntimeError("Режим правки недоступен. Новый ролик не создавался.")
        rev=revision(prompt,REPORTS_DIR,update_id) if editing else None
        short_brief = None if editing else parse_short_reel_brief(prompt)
        source_prompt = short_brief.prompt if short_brief else prompt
        effective_prompt = source_prompt if not revision_context else f"{source_prompt}\n\n[Переделка]: {revision_context}"
        if editing:effective_prompt="Доработка Reels по замечаниям владельца"
        if requested_kind(effective_prompt)=="decision":
            raise RuntimeError("Команда выбора по прежнему запросу не является текстовым поручением. Нет проверенного маршрута восстановления исходного запроса и claim в текущем исполнителе; повторное производство запрещено.")
        if requested_kind(effective_prompt)=="analytics":
            media_checkpoint(self)
            result=analytics_report(effective_prompt)
            if "postzen" in result["reports"]:
                self.reel_observations_refreshed=True
                try:log.info("REELS_OBSERVATION_LEDGER %s",remember_postzen_reels(result["reports"]["postzen"]))
                except Exception:log.warning("REELS_OBSERVATION_LEDGER_UNCONFIRMED")
            if not result["verified_sources"]:
                raise RuntimeError(result["text"])
            media_checkpoint(self)
            admin=self._require_private_admin()
            try:
                msg=self.telegram.send_message(admin,result["text"][:3700])
                if not msg.get("message_id"):raise RuntimeError("Нет message_id")
            except Exception as exc:
                raise MediaDeliveryUncertain("Нет подтверждения приватной доставки аналитики; повтор запрещён") from exc
            payload={"update_id":update_id,"kind":"analytics","qa_passed":result["complete"],"status":"delivered" if result["complete"] else "partial_verified",
                      "tokens_used":0,"analytics":result["reports"],"telegram_message_id":msg["message_id"]}
            path=_save_report(str(update_id),payload)
            try:
                self.d1.finish_task(update_id,"delivered" if result["complete"] else "blocked",result_path=str(path.relative_to(BASE_DIR)),commit_sha=env("GITHUB_SHA") or None)
            except Exception:
                payload["queue_status"]="unconfirmed";_save_report(str(update_id),payload)
            return payload
        if requested_kind(effective_prompt)=="video" and not self.reel_observations_refreshed:
            media_checkpoint(self)
            self.reel_observations_refreshed=True
            try:log.info("REELS_OBSERVATION_LEDGER %s",refresh_reel_observations())
            except Exception:log.warning("REELS_OBSERVATION_LEDGER_UNCONFIRMED")
        old=reel_resume.requested(effective_prompt)
        resume=None
        if editing:
            route_info={"kind":"video","stock_queries":[],"_revision":rev,"visual_title":rev["title"],"visual_subtitle":rev["subtitle"]}
        elif old:
            media_checkpoint(self)
            resume=reel_resume.restore(old,update_id,reel_resume.ROOT.parent/"review-input"/str(update_id),self)
            effective_prompt=resume["prompt"]
            route_info=resume["route"]
        else:
            route_info = classify_prompt(effective_prompt, self.router)
        if short_brief:
            route_info["visual_title"] = short_brief.title
            route_info["visual_subtitle"] = ""
            if short_brief.template_id:
                route_info["template_id"] = short_brief.template_id
        if not editing and re.search(r"(?i)\b[RР]\d{1,2}\b",prompt) and route_info["kind"]=="text" and re.search(r"(?i)шаблон|рилс|reels|ролик",prompt):
            route_info.update(kind="video",aspect="9:16")
        kind = route_info["kind"]
        if short_brief and kind != "video":
            raise RuntimeError("Шаблон короткого поручения Reels требует видеомаршрут")
        draft_id = f"d{update_id}_{uuid.uuid4().hex[:8]}"
        if kind in {"photo","video"} and list(REPORTS_DIR.glob(f"task-{update_id}-*.manual-review.json")):
            raise RuntimeError("Черновик этого поручения уже сохранён; повторное производство запрещено")
        if resume and not CLOUDFLARE_VISION_ENABLED:
            raise RuntimeError("Возобновление независимой проверки временно отключено; для нового черновика отправьте новое поручение")
        if kind in {"photo","video"} and not env_bool("YS_MEDIA_PRODUCTION_ENABLED",False):
            raise RuntimeError("Медиаконвейер проходит техническую проверку; выдача ещё не разрешена")
        if kind in {"photo","video"} and (re.search(r"(?i)(фото|картин|изображ|облож)[^.!?]{0,65}(и|\+)\s*(?:ролик|видео|рилс)|(?:ролик|видео|рилс)[^.!?]{0,65}(и|\+)\s*(?:фото|картин|изображ)",prompt)):
            raise RuntimeError("Совмещённый заказ пока требует отдельных поручений на фото и видео, чтобы каждый точный файл был проверен")
        if not self.router.has_text_model:
            raise RuntimeError("Нет модели для подготовки и проверки текста по манифесту")
        if not self.d1 or self.d1.fetch_pending_tasks().get("paused") != 0:
            raise RuntimeError("Пауза или состояние агента неизвестно")

        if kind=="video" and not editing and not CLOUDFLARE_VISION_ENABLED:
            card=choose(prompt,route_info,REPORTS_DIR)
            route_info["_card"]=card
            route_info["template_id"]=card["id"]
            queries=[b["query"] for b in card.get("beats",[]) if b.get("query")]
            if not route_info.get("_nature"):
                route_info["stock_queries"]=list(dict.fromkeys((route_info["stock_queries"]+queries) if env("YS_ASTRA_REELS")=="1" else (queries+route_info["stock_queries"])))[:3]
            if env("YS_ASTRA_REELS")=="1":
                from astra_reels import search_terms
                route_info["stock_queries"]=search_terms(self.router,effective_prompt,route_info)
            route_info["concept"]=card.get("arc","")+" "+route_info.get("concept","")
            if card.get("mode")=="ad" and not re.search(r"(?i)реклам|баннер|промо",effective_prompt):
                effective_prompt+="\nРекламный шаблон "+card["id"]
        if editing:
            caption=rev["parent"]["caption"]
            text_qa=audit_text(effective_prompt,caption,self.router,max_chars=600,media_policy=media_caption_policy("реклама" if rev["brand"] else effective_prompt,kind))
            if not text_gate_passed(text_qa):raise RuntimeError("Исходная подпись не прошла проверку")
        elif resume:
            caption=resume["caption"]
            text_qa=audit_text(effective_prompt,caption,self.router,max_chars=600,
                               media_policy=media_caption_policy(effective_prompt,kind))
            if not text_gate_passed(text_qa):raise RuntimeError("Подпись требует новой проверки")
        elif short_brief:
            caption,text_qa=self.repair_short_caption(effective_prompt,short_brief.caption,kind)
            if not text_gate_passed(text_qa):
                raise RuntimeError("Подпись из короткого поручения не прошла обязательную проверку по манифесту: "+("; ".join(text_qa.issues) or "нет подтверждённой оценки"))
        else:
            caption,text_qa=self.prepare_caption(effective_prompt,route_info)

        artifact_path: Optional[Path] = None
        media_meta: Dict[str, Any] = {}
        stock_used: List[StockCandidate] = []
        stock_logs: List[Dict[str, Any]] = []
        qa_report: QAResult = text_qa

        used_hashes = set(extra_used_hashes or set())

        if kind in {"photo","video"} and not CLOUDFLARE_VISION_ENABLED:
            from manual_media_preview import prepare_manual_preview
            artifact_path,media_meta,stock_used,stock_logs,quality_path,prepared_commit,technical=prepare_manual_preview(
                self,update_id,draft_id,effective_prompt,route_info,caption,text_qa,DRAFTS_MEDIA_DIR,used_hashes)
            sha=exact_hash(artifact_path)
            receipt=json.loads(quality_path.read_text(encoding="utf-8"))
            if receipt["artifact_sha256"]!=sha or receipt["technical_passed"] is not True:
                raise RuntimeError("Технический допуск точного файла не подтверждён")
            delivery_stage = "mark_drafted"
            try:
                self.d1.finish_task(update_id,"drafted",result_path=str(quality_path.relative_to(BASE_DIR)),commit_sha=prepared_commit)
                delivery_stage = "checkpoint_before_send"
                media_checkpoint(self)
                notice=("Черновик • Astra проверила выборку кадров, решение за владельцем\n\n" if receipt.get("visual_review")=="astra_sampled_frames_passed" else "Черновик • художественная проверка вручную\n\n")
                owner_caption=notice+caption
                while len(owner_caption.encode("utf-16-le"))//2>600:
                    owner_caption=owner_caption[:-1]
                delivery_stage = "telegram_private_document"
                proof=self.telegram.send_exact_private_document(artifact_path,sha,owner_caption)
                if proof["sha256"]!=sha or proof["private_chat_verified"] is not True:
                    raise RuntimeError("Приватная доставка не подтверждена")
                delivery_stage = "persist_delivery_receipt"
                receipt["delivery_status"]="verified"
                receipt["delivery_proof"]={k:proof[k] for k in ("message_id","sha256","verified_bytes","private_chat_verified")}
                media_dump(quality_path,receipt)
                media_git("add","-f",str(quality_path))
                media_git("-c","user.name=sanctuary-bot","-c","user.email=sanctuary-bot@users.noreply.github.com","commit","-m",f"Verify manual preview delivery {draft_id} [skip ci]")
                media_git("pull","--rebase","--autostash","origin","main")
                media_git("push","origin","HEAD:main")
                delivery_commit=media_git("rev-parse","HEAD")
                admin_msg_id=proof["message_id"]
                tg_file_id=None
                delivery_stage = "save_draft_metadata"
                self.d1.save_draft(draft_id=draft_id,task_update_id=update_id,kind=kind,caption=caption,
                    artifact_path=str(quality_path.relative_to(BASE_DIR)),admin_message_id=admin_msg_id,
                    telegram_file_id=None,status="pending")
                delivery_stage = "mark_delivered"
                self.d1.finish_task(update_id,"delivered",result_path=str(quality_path.relative_to(BASE_DIR)),commit_sha=delivery_commit)
                qa_report=QAResult(passed=False,kind=kind,artifact_sha256=sha,checks={
                    "caption":text_qa.checks,"technical":technical,
                    "visual_independent":{"status":"skipped_owner_override","reason":CLOUDFLARE_VISION_PAUSE_REASON},
                    "publication":{"status":"not_authorized","reason":"Нужна ручная художественная оценка"} })
            except Exception as exc:
                diagnostic = delivery_diagnostic(exc, delivery_stage)
                log.error("MEDIA_DELIVERY_FAILURE %s %s", update_id, diagnostic)
                raise MediaDeliveryUncertain("Черновик сохранён; при неопределённой отправке не повторять", diagnostic) from exc
        elif kind in {"photo","video"}:
            artifact_path,media_meta,stock_used,stock_logs,visual_evidence,quality_path,prepared_commit=prepare_media(
                self,update_id,draft_id,effective_prompt,route_info,caption,text_qa,DRAFTS_MEDIA_DIR,used_hashes,**({"resume":resume} if resume else {}))
            media_checkpoint(self)
            sha=exact_hash(artifact_path)
            if sha!=visual_evidence["reviewed_sha256"]:raise RuntimeError("Изменился принятый оригинал")
            # Recheck the persisted decision against the exact bytes before any send.
            receipt=json.loads(quality_path.read_text(encoding="utf-8"))
            media_cli(["agent/quality-gate.mjs",quality_path])
            if [r.get("artifact_sha256") for r in receipt["results"] if r["id"]=="media"]!=[sha]:
                raise RuntimeError("MDS 3.0: заменён принятый файл")
            # A committed receipt is an immutable no-resend marker. Never re-send even if post-upload proof fails.
            delivery_stage = "mark_drafted"
            try:
                self.d1.finish_task(update_id,"drafted",result_path=str(quality_path.relative_to(BASE_DIR)),commit_sha=prepared_commit)
                delivery_stage = "checkpoint_before_send"
                media_checkpoint(self)
                delivery_stage = "telegram_private_document"
                proof=self.telegram.send_exact_private_document(artifact_path,sha,caption)
                receipt=json.loads(quality_path.read_text(encoding="utf-8"))
                delivery_stage = "persist_delivery_receipt"
                receipt["delivery_status"]="verified"
                receipt["delivery_proof"]={k:proof[k] for k in ("message_id","sha256","verified_bytes","private_chat_verified")}
                media_dump(quality_path,receipt)
                body_path=quality_path.with_name(quality_path.name.replace(".quality.json",".txt"))
                media_cli(["agent/delivery-gate.mjs","--confirm-telegram",body_path,quality_path,MEDIA_CATALOG,str(update_id)])
                media_git("add","-f",str(quality_path))
                media_git("-c","user.name=sanctuary-bot","-c","user.email=sanctuary-bot@users.noreply.github.com","commit","-m",f"Verify private delivery {draft_id} [skip ci]")
                media_git("pull","--rebase","--autostash","origin","main")
                media_git("push","origin","HEAD:main")
                delivery_commit=media_git("rev-parse","HEAD")
                admin_msg_id=proof["message_id"]
                # Document must be copied as a document, not sent as Telegram-compressed photo/video.
                tg_file_id=None
                delivery_stage = "save_draft_metadata"
                self.d1.save_draft(draft_id=draft_id,task_update_id=update_id,kind=kind,caption=caption,
                    artifact_path=str(quality_path.relative_to(BASE_DIR)),admin_message_id=admin_msg_id,
                    telegram_file_id=None,status="pending")
                delivery_stage = "mark_delivered"
                self.d1.finish_task(update_id,"delivered",result_path=str(quality_path.relative_to(BASE_DIR)),commit_sha=delivery_commit)
                # Buttons only after exact original and receipt are confirmed. No automatic public publication.
                try:
                    self.telegram.api_call("editMessageReplyMarkup",{"chat_id":self.telegram.admin_chat_id,"message_id":admin_msg_id,
                        "reply_markup":json.dumps({"inline_keyboard":[[approval_keyboard(draft_id)["inline_keyboard"][0][0]]]},ensure_ascii=False)})
                except Exception:
                    log.warning("Оригинал доставлен; кнопка утверждения не подтверждена")
                qa_report.artifact_sha256=sha
                qa_report.checks["visual_independent"]=visual_evidence
            except Exception as exc:
                diagnostic = delivery_diagnostic(exc, delivery_stage)
                log.error("MEDIA_DELIVERY_FAILURE %s %s", update_id, diagnostic)
                raise MediaDeliveryUncertain("Подготовленный документ сохранён; при неопределённой отправке не повторять", diagnostic) from exc
        else:
            if not self.d1 or self.d1.fetch_pending_tasks().get("paused") != 0:
                raise RuntimeError("Пауза или состояние агента неизвестно; отправка запрещена")
            try:
                admin_msg_id,tg_file_id=self._deliver_draft_to_admin(draft_id=draft_id,kind=kind,caption=caption,artifact_path=None,media_meta={})
                if not admin_msg_id:raise RuntimeError("Нет message_id")
            except Exception as exc:
                raise MediaDeliveryUncertain("Неопределенная доставка текста; повтор запрещен") from exc

        budget_summary = self.router.tracker.summary()
        task_tokens_used = max(0, budget_summary["tokens_used"] - tokens_before)
        task_breakdown = budget_summary["breakdown"][calls_before:]
        task_stage_totals = _stage_totals(task_breakdown)
        day_iso = datetime.now(timezone.utc).date().isoformat()
        self.db.add_daily_tokens(day_iso, task_tokens_used)
        for used_cand in stock_used:
            self.db.remember_stock_url(used_cand.page_url or used_cand.download_url, used_cand.provider, kind)
        self.db.save_instant_draft(
            draft_id=draft_id,
            task_update_id=update_id,
            kind=kind,
            caption=caption,
            artifact_path=str(quality_path.relative_to(BASE_DIR)) if kind in {"photo","video"} else "",
            admin_message_id=admin_msg_id,
            telegram_file_id=tg_file_id,
            status="pending",
            tokens_used=task_tokens_used,
        )

        report_data = {
            "update_id": update_id,
            "draft_id": draft_id,
            "prompt": prompt[:1500],
            "kind": kind,
            "status": "delivered" if admin_msg_id else "delivery_unconfirmed",
            "route": {k:v for k,v in route_info.items() if not k.startswith("_")},
            "tokens_used": task_tokens_used,
            "run_tokens_used": budget_summary["tokens_used"],
            "token_budget": budget_summary["token_budget"],
            "stage_totals": task_stage_totals,
            "token_breakdown": task_breakdown,
            "operator_manifest_sha256": contract.sha256,
            "qa_passed": qa_report.passed,
            "qa_checks": qa_report.checks,
            "artifact_sha256": qa_report.artifact_sha256,
            "stock_sources": [
                {
                    "provider": c.provider,
                    "page_url": c.page_url,
                    "license": c.license_name,
                    "author": c.author,
                    "sha256": c.sha256,
                }
                for c in stock_used
            ],
            "stock_search_summary": stock_logs[:20],
            "telegram_message_id": admin_msg_id,
        }
        report_path = _save_report(str(update_id), report_data)
        rel_report = (
            str(report_path.relative_to(BASE_DIR))
            if report_path.is_relative_to(BASE_DIR)
            else str(report_path)
        ).replace("\\", "/")

        if self.d1 and kind == "text":
            try:
                self.d1.save_draft(
                    draft_id=draft_id,
                    task_update_id=update_id,
                    kind=kind,
                    caption=caption,
                    artifact_path=rel_report,
                    admin_message_id=admin_msg_id,
                    telegram_file_id=tg_file_id,
                    status="pending",
                )
                self.d1.finish_task(
                    update_id,
                    "delivered",
                    result_path=rel_report,
                    commit_sha=env("GITHUB_SHA") or None,
                )
            except Exception as exc:
                log.warning("Не удалось обновить D1 после доставки: %s", exc)

        return report_data

    def publish_draft(self, draft_id: str = "latest") -> Dict[str, Any]:
        if env_bool("GITHUB_ACTIONS") and env("GITHUB_REF_NAME") != "main":
            raise RuntimeError("Публикация в канал разрешена только из ветки main")
        admin = self._require_private_admin()
        channel_id = self.telegram.channel_id or env("TG_CHANNEL_ID", "@yoursanctuary_ru")
        if not channel_id:
            raise RuntimeError("TG_CHANNEL_ID не задан")

        draft: Optional[Dict[str, Any]] = None
        if self.d1:
            try:
                draft = self.d1.get_draft(draft_id)
            except Exception as exc:
                log.warning("Не удалось прочитать черновик из D1: %s", exc)
        if not draft:
            draft = self.db.get_instant_draft(draft_id)
        if not draft:
            self.telegram.send_message(admin, "Черновик для публикации не найден.")
            return {"ok": False, "reason": "draft_not_found"}

        resolved_id = str(draft["draft_id"])
        if draft.get("status") == "published":
            self.telegram.send_message(admin, f"Черновик {resolved_id} уже опубликован в {channel_id}.")
            return {"ok": True, "already_published": True, "draft_id": resolved_id}
        if draft.get("status") == "rejected":
            self.telegram.send_message(admin, f"Черновик {resolved_id} был отклонён и не может быть опубликован.")
            return {"ok": False, "reason": "draft_rejected", "draft_id": resolved_id}

        kind = str(draft.get("kind") or "text")
        caption = str(draft.get("caption") or "").strip()
        file_id = draft.get("telegram_file_id")
        admin_msg_id = draft.get("admin_message_id")
        art_rel = str(draft.get("artifact_path") or "")
        if art_rel.endswith(".manual-review.json"):
            self.telegram.send_message(admin,"Публикация не разрешена: черновик ожидает ручного художественного решения владельца.")
            return {"ok":False,"reason":"manual_review_pending","draft_id":resolved_id}
        art_file = (BASE_DIR / art_rel) if art_rel and not art_rel.endswith(".json") else None

        # No verified write-scoped PostZen adapter exists in this repository.
        # Do not substitute direct Telegram publication for explicit PostZen policy.
        self.telegram.send_message(admin,"Публикация не выполнена: нет подтверждённого пакета и write-доступа PostZen. Публичная отправка не выполнена.")
        return {"ok":False,"reason":"postzen_write_route_unverified","draft_id":resolved_id}

    def run_event(self, payload: Dict[str, Any]) -> int:
        action = str(payload.get("action") or "drain").strip().lower()
        if action=="qualification":
            from agent_qualification import run_qualification
            return run_qualification(self,classify_prompt,DRAFTS_MEDIA_DIR)
        if action=="photo_validation":
            from photo_validation import run_photo_series
            return run_photo_series(self,classify_prompt,DRAFTS_MEDIA_DIR)
        if not self.d1 or self.d1.fetch_pending_tasks().get("paused") != 0:
            log.info("AGENT_PAUSED_OR_UNKNOWN_IN_D1")
            return 0
        if action == "publish":
            outcome=self.publish_draft(str(payload.get("draft_id") or "latest"))
            return 0 if outcome.get("ok") else 2

        if action == "revise":
            draft_id = str(payload.get("draft_id") or "")
            draft = None
            if self.d1 and draft_id:
                try:
                    draft = self.d1.get_draft(draft_id)
                except Exception:
                    draft = None
            if not draft and draft_id:
                draft = self.db.get_instant_draft(draft_id)
            if not draft:
                if self.telegram and self.telegram.admin_chat_id:
                    self.telegram.send_message(self.telegram.admin_chat_id, "Не найден черновик для переделки.")
                return 1
            if str(draft.get("artifact_path") or "").endswith((".quality.json",".manual-review.json")):
                self.telegram.send_message(self.telegram.admin_chat_id,"Чтобы переделать этот оригинал, отправьте новое поручение с нужными изменениями.")
                return 0
            orig_id = int(draft.get("task_update_id") or payload.get("update_id") or int(time.time()))
            orig_report = REPORTS_DIR / f"task-{orig_id}.json"
            orig_prompt = str(draft.get("caption") or "")
            used: set[str] = set()
            if orig_report.is_file():
                try:
                    old = json.loads(orig_report.read_text(encoding="utf-8"))
                    if old.get("prompt"):
                        orig_prompt = str(old["prompt"])
                    if old.get("artifact_sha256"):
                        used.add(str(old["artifact_sha256"]).lower())
                    for s in old.get("stock_sources") or []:
                        if s.get("sha256"):
                            used.add(str(s["sha256"]).lower())
                except Exception:
                    pass
            try:
                self.process_task(
                    update_id=orig_id,
                    prompt=orig_prompt,
                    revision_context="Предыдущий вариант отклонён владельцем. Подбери другой стоковый материал и напиши свежую подачу.",
                    extra_used_hashes=used,
                )
            except MediaDeliveryUncertain:
                log.error("MEDIA_DELIVERY_UNCERTAIN_NO_RESEND %s",orig_id)
                return 1
            except Exception as exc:
                log.exception("Переделка заблокирована")
                if requested_kind(orig_prompt)!="video" and self.telegram and self.telegram.admin_chat_id and self.d1.fetch_pending_tasks().get("paused") == 0:
                    self.telegram.send_message(self.telegram.admin_chat_id, f"Блокер: {str(exc)[:300]}. Переделка поручения №{orig_id}.")
                return 1
            return 0

        tasks: List[Dict[str, Any]] = []
        if payload.get("prompt") and payload.get("update_id"):
            uid = int(payload["update_id"])
            if uid == 318525761:
                log.info("FROZEN_TASK_SKIPPED")
                return 0
            tasks.append({"update_id":uid,"prompt":str(payload["prompt"])})

        if self.d1 and not tasks and action == "drain":
            try:
                pending = self.d1.fetch_pending_tasks()
                if pending.get("paused") == 1:
                    log.info("AGENT_PAUSED_IN_D1")
                    return 0
                for row in pending.get("tasks") or []:
                    uid = int(row["update_id"])
                    if uid == 318525761 or any(t["update_id"] == uid for t in tasks):
                        continue
                    tasks.append({"update_id":uid,"prompt":str(row["prompt"])})
            except Exception as exc:
                log.warning("Чтение очереди D1 пропущено: %s", exc)

        if not tasks:
            log.info("NO_QUEUED_TASKS")
            return 0

        failures=0
        for idx, item in enumerate(task_order(tasks)):
            if idx >= RUN_LIMITS["max_tasks"]:
                break
            uid = int(item["update_id"])
            raw_prompt = str(item["prompt"])
            short_brief = parse_short_reel_brief(raw_prompt)
            admission_prompt = short_brief.prompt if short_brief else raw_prompt
            if requested_kind(admission_prompt)=="video":
                match=re.search(r"(?i)(\d+)\s*(?:секунд|сек\b|с\b)",admission_prompt)
                seconds=int(match.group(1)) if match else 12
                title=bool(re.search(r"(?i)реклам|баннер|промо|титр|надпись|заголовок|текст на",admission_prompt))
                shots=reel_control.shot_count(admission_prompt)
                required=(reel_control.admission(seconds,title,shots) if CLOUDFLARE_VISION_ENABLED else 4000) if 8<=seconds<=18 and (shots is None or 2<=shots<=8) else 600
                if reel_resume.requested(raw_prompt):required=4500
                available=reel_control.available(self.router.tracker)
                if available<required:
                    log.warning("REEL_DEFERRED_BEFORE_CLAIM uid=%s required=%s available=%s run=%s daily=%s",
                                uid,required,available,self.router.tracker.remaining_run_tokens(),
                                self.router.tracker.remaining_daily_tokens())
                    self._notify_owner_once(uid,"budget",
                        f"Ролик №{uid} пока не запущен: не хватает запаса на полный цикл. "
                        f"Нужно около {required} токенов, осталось {available}. Запуск не начат, чтобы не тратить бюджет впустую.")
                    failures+=1
                    continue
            if self.d1.fetch_pending_tasks().get("paused") != 0:
                break
            if reel_control.available(self.router.tracker)<600:
                failures+=1
                break
            # Claim immediately before work, not an entire batch up front.
            # Unprocessed tasks remain queued when the token budget/pause stops us.
            try:
                claim_res=self.d1.claim_task(uid)
                if not claim_res.get("claimed"):continue
                claimed=claim_res.get("task") or {}
                if int(claimed.get("update_id",uid))!=uid:raise RuntimeError("D1 вернул другой номер поручения")
                item={**item,"prompt":str(claimed.get("prompt") or item["prompt"])}
            except Exception as exc:
                log.warning("Claim в D1 недоступен, поручение не запускается: %s",exc);continue
            task_tokens_before=self.router.tracker.used_tokens
            calls_before=len(self.router.tracker.history)
            try:
                outcome=self.process_task(update_id=uid, prompt=str(item["prompt"]))
                if outcome.get("status") in {"partial_verified","delivery_unconfirmed"}:failures+=1
            except MediaDeliveryUncertain as exc:
                failures+=1
                _save_report(str(uid),{"update_id":uid,"status":"delivery_unconfirmed","delivery_diagnostic":exc.diagnostic or delivery_diagnostic(exc.__cause__ or exc, "delivery"),"tokens_used":max(0,self.router.tracker.used_tokens-task_tokens_before),"token_breakdown":self.router.tracker.history[calls_before:]})
                self.db.add_daily_tokens(datetime.now(timezone.utc).date().isoformat(),max(0,self.router.tracker.used_tokens-task_tokens_before))
                log.error("MEDIA_DELIVERY_UNCERTAIN_NO_RESEND %s",uid)
                continue
            except Exception as exc:
                failures+=1
                self.db.add_daily_tokens(datetime.now(timezone.utc).date().isoformat(),max(0,self.router.tracker.used_tokens-task_tokens_before))
                log.exception("Ошибка выполнения поручения №%s", uid)
                # Persist the actual failure even if Telegram is currently unavailable.
                summary=self.router.tracker.summary()
                task_breakdown=summary["breakdown"][calls_before:]
                report_payload={"update_id":uid,"status":"blocked","qa_passed":False,"reason":str(exc)[:500],
                    "tokens_used":max(0,summary["tokens_used"]-task_tokens_before),
                    "token_breakdown":task_breakdown,
                    "stage_totals":_stage_totals(task_breakdown),
                    "run_tokens_used":summary["tokens_used"],"token_budget":summary["token_budget"],
                    "remaining_run_tokens":summary["remaining_tokens"],
                    "daily_tokens_used":summary["daily_tokens_used"],
                    "daily_token_budget":summary["daily_token_budget"],
                    "remaining_daily_tokens":max(0,summary["daily_token_budget"]-summary["daily_tokens_used"])}
                from reel_edits import is_edit
                is_reel=not is_edit(item["prompt"]) and requested_kind(item["prompt"])=="video"
                if is_reel:
                    if not isinstance(exc,ReelBlocked):
                        exc=build_reel_blocker(uid,stop_reason=("budget" if isinstance(exc,TokenBudgetExceeded) else "technical"),
                                               reason=str(exc),plan_mode="story")
                    report_payload["kind"]="video"
                    report_payload["reason"]=str(exc)[:500]
                    report_payload["blocker"]=exc.summary
                    memory=reel_learning.Memory(uid)
                    memory.record(str(exc),"runner",blocker=exc.summary)
                    report_payload["causes"]=reel_learning.causes(str(exc))
                report_path=_save_report(str(uid),report_payload)
                try:self.d1.finish_task(uid,"blocked",result_path=str(report_path.relative_to(BASE_DIR)),commit_sha=env("GITHUB_SHA") or None)
                except Exception:log.exception("Не подтверждена фиксация блокера в D1; отчёт сохранён")
                if not is_reel and self.telegram and self.telegram.admin_chat_id:
                    try:
                        if self.d1.fetch_pending_tasks().get("paused") != 0:
                            break
                        msg = self.telegram.send_message(
                            self.telegram.admin_chat_id,
                            f"Поручение №{uid} не выполнено. {str(exc)[-300:]}",
                        )
                        if msg.get("message_id"):
                            _save_report(str(uid),{**report_payload,"telegram_message_id":msg["message_id"]})
                    except Exception:
                        log.exception("Нет подтверждения доставки блокера; не повторять отправку")
                if is_reel:
                    self._notify_owner_once(uid,"reel_blocked",exc.owner_message)

        log.info("AGENT_RUN_OUTCOME failed_or_unconfirmed=%s tokens=%s",failures,self.router.tracker.used_tokens)
        return 2 if failures else 0


def build_event_payload_from_env() -> Dict[str, Any]:
    if (os.getenv("GITHUB_EVENT_NAME") != "repository_dispatch"
            or os.getenv("GITHUB_REF") != "refs/heads/main"
            or os.getenv("GITHUB_RUN_ATTEMPT") != "1"):
        raise RuntimeError("Только новая команда Telegram")
    data = json.loads(os.getenv("DISPATCH_PAYLOAD") or "null")
    if (not isinstance(data, dict) or data.get("action") not in ("telegram_task", "publish", "revise")
            or type(data.get("update_id")) is not int or data["update_id"] <= 0):
        raise RuntimeError("Нет подтверждённого типа команды и номера Telegram")
    field = "prompt" if data["action"] == "telegram_task" else "draft_id"
    if not isinstance(data.get(field), str) or not data[field].strip():
        raise RuntimeError("Неполная команда Telegram")
    return data


def main() -> int:
    payload = build_event_payload_from_env()
    load_env()
    ensure_runtime_dirs()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(name)s | %(message)s")

    db = GrowthDB(db_path())
    db.init()
    day_iso = datetime.now(timezone.utc).date().isoformat()
    tracker = TokenBudgetTracker(
        run_budget=RUN_LIMITS["token_budget"],
        daily_budget=RUN_LIMITS["max_daily_tokens"],
        daily_used_start=db.get_daily_tokens(day_iso),
    )
    router = ModelRouter(tracker=tracker)
    tg = (
        TelegramAPI(env("TG_BOT_TOKEN"), env("TG_CHANNEL_ID", "@yoursanctuary_ru"), env("TG_ADMIN_CHAT_ID"))
        if env("TG_BOT_TOKEN") and payload.get("action")!="photo_validation"
        else None
    )
    stock = StockAggregator(used_urls=db.used_media_urls())
    d1 = D1Bridge.from_env(payload)
    runner = InstantAgentRunner(db=db, telegram=tg, router=router, stock=stock, d1=d1)
    code = runner.run_event(payload)
    db.checkpoint()
    return code


if __name__ == "__main__":
    raise SystemExit(main())
