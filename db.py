"""SQLite-хранилище Yoursanctuary Growth.

База помнит использованные кадры, опубликованные посты и найденные
обсуждения. Благодаря этому бот не повторяет медиа и не присылает
админу одну и ту же ветку дважды.
"""
from __future__ import annotations

import sqlite3
import subprocess
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json
import random
from pathlib import Path
from typing import Any, Dict, Iterator, List, Mapping, Optional

SCHEMA = """
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS posts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    slot TEXT UNIQUE,
    media_url TEXT NOT NULL,
    media_id TEXT,
    stage TEXT,
    caption TEXT NOT NULL,
    telegram_message_id INTEGER,
    delivery_kind TEXT,
    status TEXT NOT NULL DEFAULT 'sent'
);

CREATE TABLE IF NOT EXISTS media_usage (
    url TEXT PRIMARY KEY,
    media_id TEXT,
    stage TEXT,
    first_used_at TEXT NOT NULL,
    last_used_at TEXT NOT NULL,
    uses INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS discussions (
    fingerprint TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    source_label TEXT NOT NULL,
    external_id TEXT,
    title TEXT NOT NULL,
    url TEXT NOT NULL,
    author TEXT,
    published_at TEXT,
    excerpt TEXT,
    matched_keywords TEXT,
    local_score INTEGER NOT NULL DEFAULT 0,
    relevance INTEGER,
    reason TEXT,
    draft TEXT,
    status TEXT NOT NULL DEFAULT 'new',
    found_at TEXT NOT NULL,
    sent_at TEXT,
    tg_message_id INTEGER,
    error TEXT
);

CREATE TABLE IF NOT EXISTS dribbble_references (
    id TEXT PRIMARY KEY,
    url TEXT NOT NULL,
    title TEXT,
    description TEXT,
    query TEXT,
    image_url TEXT,
    palette TEXT,
    mean_luma REAL,
    dark_ratio REAL,
    relevance INTEGER,
    reason TEXT,
    recipe TEXT,
    image_prompt TEXT,
    negative_prompt TEXT,
    source TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    discovered_at TEXT NOT NULL,
    used_at TEXT
);

CREATE TABLE IF NOT EXISTS review_drafts (
    id TEXT PRIMARY KEY,
    slot TEXT UNIQUE,
    reference_id TEXT NOT NULL,
    caption TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    admin_message_id INTEGER,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS generated_media (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    reference_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    provider TEXT NOT NULL,
    prompt TEXT,
    negative_prompt TEXT,
    image_path TEXT,
    video_path TEXT,
    width INTEGER,
    height INTEGER,
    created_at TEXT NOT NULL,
    post_id INTEGER,
    telegram_message_id INTEGER,
    status TEXT NOT NULL DEFAULT 'generated'
);

CREATE TABLE IF NOT EXISTS feed_frames (
    frame_hash TEXT PRIMARY KEY,
    language TEXT NOT NULL,
    path TEXT NOT NULL,
    caption TEXT,
    source TEXT,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_posts_created_at ON posts(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_discussions_status ON discussions(status, found_at DESC);
CREATE INDEX IF NOT EXISTS idx_discussions_sent_at ON discussions(sent_at DESC);
CREATE TABLE IF NOT EXISTS bilingual_posts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    post_id INTEGER,
    ru_text TEXT NOT NULL,
    en_title TEXT NOT NULL,
    en_text TEXT NOT NULL,
    content_source TEXT,
    ru_message_id INTEGER,
    reddit_status TEXT NOT NULL DEFAULT 'pending',
    reddit_post_id TEXT,
    reddit_url TEXT,
    reddit_comment_id TEXT,
    reddit_error TEXT,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_refs_status ON dribbble_references(status, used_at, relevance DESC);
CREATE INDEX IF NOT EXISTS idx_generated_created ON generated_media(created_at DESC);
-- Очередь браузерной публикации Reddit удалена: материалы уходят
-- администратору в Telegram. Старую таблицу убираем при инициализации.
DROP TABLE IF EXISTS reddit_queue;

CREATE INDEX IF NOT EXISTS idx_bilingual_post ON bilingual_posts(post_id);

CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS webhook_decisions (
    update_id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL,
    item TEXT NOT NULL,
    choice TEXT NOT NULL,
    UNIQUE(kind, item)
);

CREATE TABLE IF NOT EXISTS instant_drafts (
    draft_id TEXT PRIMARY KEY,
    task_update_id INTEGER,
    kind TEXT NOT NULL,
    caption TEXT NOT NULL,
    artifact_path TEXT,
    admin_message_id INTEGER,
    telegram_file_id TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    tokens_used INTEGER NOT NULL DEFAULT 0,
    published_message_id INTEGER,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""


def utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class GrowthDB:
    """Небольшая обёртка вокруг SQLite с отдельным соединением на операцию."""

    def __init__(self, path: Path | str):
        self.path = Path(path)

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout = 30000")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init(self) -> None:
        with self.connection() as conn:
            conn.executescript(SCHEMA)

    # ------------------------------------------------------------------
    # Медиа и посты
    # ------------------------------------------------------------------
    def used_media_urls(self) -> set[str]:
        with self.connection() as conn:
            rows = conn.execute("SELECT url FROM media_usage").fetchall()
        return {str(row["url"]) for row in rows}

    def _mark_media_used(
        self,
        conn: sqlite3.Connection,
        url: str,
        media_id: str = "",
        stage: str = "",
        when: Optional[str] = None,
    ) -> None:
        now = when or utcnow_iso()
        conn.execute(
            """
            INSERT INTO media_usage(url, media_id, stage, first_used_at, last_used_at, uses)
            VALUES (?, ?, ?, ?, ?, 1)
            ON CONFLICT(url) DO UPDATE SET
                media_id = excluded.media_id,
                stage = excluded.stage,
                last_used_at = excluded.last_used_at,
                uses = media_usage.uses + 1
            """,
            (url, media_id, stage, now, now),
        )

    def record_post(
        self,
        *,
        media_url: str,
        media_id: str,
        stage: str,
        caption: str,
        telegram_message_id: Optional[int],
        delivery_kind: str,
        slot: Optional[str] = None,
        created_at: Optional[str] = None,
    ) -> int:
        now = created_at or utcnow_iso()
        with self.connection() as conn:
            self._mark_media_used(conn, media_url, media_id, stage, now)
            cursor = conn.execute(
                """
                INSERT INTO posts(
                    created_at, slot, media_url, media_id, stage, caption,
                    telegram_message_id, delivery_kind, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'sent')
                """,
                (
                    now,
                    slot,
                    media_url,
                    media_id,
                    stage,
                    caption,
                    telegram_message_id,
                    delivery_kind,
                ),
            )
            return int(cursor.lastrowid)

    def slot_exists(self, slot: str) -> bool:
        with self.connection() as conn:
            row = conn.execute("SELECT 1 FROM posts WHERE slot = ? LIMIT 1", (slot,)).fetchone()
        return row is not None

    def recent_posts(self, limit: int = 10) -> List[Dict[str, Any]]:
        with self.connection() as conn:
            rows = conn.execute(
                """
                SELECT id, created_at, slot, media_id, stage, caption,
                       telegram_message_id, delivery_kind, status
                FROM posts ORDER BY id DESC LIMIT ?
                """,
                (max(1, limit),),
            ).fetchall()
        return [dict(row) for row in rows]

    # ------------------------------------------------------------------
    # Обсуждения
    # ------------------------------------------------------------------
    def discussion_status(self, fingerprint: str) -> Optional[str]:
        with self.connection() as conn:
            row = conn.execute(
                "SELECT status FROM discussions WHERE fingerprint = ?", (fingerprint,)
            ).fetchone()
        return str(row["status"]) if row else None

    def save_discussion(
        self,
        item: Mapping[str, Any],
        *,
        status: str,
        relevance: Optional[int] = None,
        reason: str = "",
        draft: str = "",
        error: str = "",
    ) -> None:
        keywords = item.get("matched_keywords") or []
        if isinstance(keywords, (list, tuple)):
            keywords_text = ", ".join(str(word) for word in keywords)
        else:
            keywords_text = str(keywords)
        now = utcnow_iso()
        with self.connection() as conn:
            conn.execute(
                """
                INSERT INTO discussions(
                    fingerprint, source, source_label, external_id, title, url,
                    author, published_at, excerpt, matched_keywords, local_score,
                    relevance, reason, draft, status, found_at, error
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(fingerprint) DO UPDATE SET
                    relevance = COALESCE(excluded.relevance, discussions.relevance),
                    reason = CASE WHEN excluded.reason != '' THEN excluded.reason ELSE discussions.reason END,
                    draft = CASE WHEN excluded.draft != '' THEN excluded.draft ELSE discussions.draft END,
                    status = CASE
                        WHEN discussions.status = 'sent' THEN 'sent'
                        ELSE excluded.status
                    END,
                    error = excluded.error
                """,
                (
                    str(item["fingerprint"]),
                    str(item.get("source", "")),
                    str(item.get("source_label", "")),
                    str(item.get("external_id", "")),
                    str(item.get("title", "")),
                    str(item.get("url", "")),
                    str(item.get("author", "")),
                    str(item.get("published_at", "")),
                    str(item.get("excerpt", "")),
                    keywords_text,
                    int(item.get("local_score", 0) or 0),
                    relevance,
                    reason,
                    draft,
                    status,
                    now,
                    error,
                ),
            )

    def mark_discussion_sent(self, fingerprint: str, telegram_message_id: Optional[int]) -> None:
        now = utcnow_iso()
        with self.connection() as conn:
            conn.execute(
                """
                UPDATE discussions
                   SET status = 'sent', sent_at = ?, tg_message_id = ?, error = ''
                 WHERE fingerprint = ?
                """,
                (now, telegram_message_id, fingerprint),
            )

    def mark_discussion_failed(self, fingerprint: str, error: str) -> None:
        with self.connection() as conn:
            conn.execute(
                "UPDATE discussions SET status = 'failed', error = ? WHERE fingerprint = ?",
                (error[:1000], fingerprint),
            )

    def recent_discussions(self, limit: int = 10) -> List[Dict[str, Any]]:
        with self.connection() as conn:
            rows = conn.execute(
                """
                SELECT fingerprint, source_label, title, relevance, status, found_at, sent_at
                FROM discussions ORDER BY found_at DESC LIMIT ?
                """,
                (max(1, limit),),
            ).fetchall()
        return [dict(row) for row in rows]

    # ------------------------------------------------------------------
    # Dribbble-референсы и сгенерированные кадры
    # ------------------------------------------------------------------
    def reference_seen(self, reference_id: str) -> bool:
        with self.connection() as conn:
            row = conn.execute(
                "SELECT 1 FROM dribbble_references WHERE id = ? LIMIT 1",
                (reference_id,),
            ).fetchone()
        return row is not None

    def save_reference(
        self,
        item: Mapping[str, Any],
        *,
        status: str,
        relevance: int = 0,
        reason: str = "",
        recipe: str = "",
        image_prompt: str = "",
        negative_prompt: str = "",
    ) -> None:
        now = utcnow_iso()
        with self.connection() as conn:
            conn.execute(
                """
                INSERT INTO dribbble_references(
                    id, url, title, description, query, image_url, palette,
                    mean_luma, dark_ratio, relevance, reason, recipe, image_prompt,
                    negative_prompt, source, status, discovered_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    relevance = excluded.relevance,
                    reason = CASE WHEN excluded.reason != '' THEN excluded.reason ELSE dribbble_references.reason END,
                    recipe = CASE WHEN excluded.recipe != '' THEN excluded.recipe ELSE dribbble_references.recipe END,
                    image_prompt = CASE WHEN excluded.image_prompt != '' THEN excluded.image_prompt ELSE dribbble_references.image_prompt END,
                    negative_prompt = CASE WHEN excluded.negative_prompt != '' THEN excluded.negative_prompt ELSE dribbble_references.negative_prompt END,
                    status = CASE
                        WHEN dribbble_references.status IN ('approved', 'rejected') THEN dribbble_references.status
                        ELSE excluded.status
                    END
                """,
                (
                    str(item["id"]),
                    str(item.get("url", "")),
                    str(item.get("title", "")),
                    str(item.get("description", "")),
                    str(item.get("query", "")),
                    str(item.get("image_url", "")),
                    str(item.get("palette", "")),
                    float(item.get("mean_luma", 0) or 0),
                    float(item.get("dark_ratio", 0) or 0),
                    int(relevance or 0),
                    reason,
                    recipe,
                    image_prompt,
                    negative_prompt,
                    str(item.get("source", "")),
                    status,
                    now,
                ),
            )

    def next_reference(self) -> Optional[Dict[str, Any]]:
        with self.connection() as conn:
            row = conn.execute(
                """
                SELECT * FROM dribbble_references
                 WHERE status = 'approved'
                 ORDER BY relevance DESC, discovered_at ASC
                 LIMIT 1
                """
            ).fetchone()
        return dict(row) if row else None

    def pending_reference(self) -> Optional[Dict[str, Any]]:
        with self.connection() as conn:
            row = conn.execute(
                "SELECT * FROM dribbble_references WHERE status IN ('pending', 'accepted') "
                "ORDER BY relevance DESC, discovered_at ASC LIMIT 1"
            ).fetchone()
        return dict(row) if row else None

    def review_reference(self, reference_id: str, approved: bool) -> bool:
        with self.connection() as conn:
            result = conn.execute(
                "UPDATE dribbble_references SET status = ? "
                "WHERE id = ? AND status IN ('pending', 'accepted')",
                ("approved" if approved else "rejected", reference_id),
            )
            return result.rowcount == 1

    def save_review_draft(self, draft_id: str, slot: Optional[str],
                          reference_id: str, caption: str) -> bool:
        with self.connection() as conn:
            row = conn.execute(
                "INSERT OR IGNORE INTO review_drafts "
                "(id, slot, reference_id, caption, created_at) VALUES (?, ?, ?, ?, ?)",
                (draft_id, slot, reference_id, caption, utcnow_iso()),
            )
            return row.rowcount == 1

    def set_review_message(self, draft_id: str, message_id: int) -> None:
        with self.connection() as conn:
            conn.execute(
                "UPDATE review_drafts SET admin_message_id = ? WHERE id = ?",
                (message_id, draft_id),
            )

    def review_slot_exists(self, slot: str) -> bool:
        with self.connection() as conn:
            return conn.execute(
                "SELECT 1 FROM review_drafts WHERE slot = ?", (slot,)
            ).fetchone() is not None

    def pending_review_items(self) -> List[tuple[str, str]]:
        with self.connection() as conn:
            rows = conn.execute("""
                SELECT 'ref', id FROM dribbble_references
                WHERE status IN ('pending','accepted') AND EXISTS (
                    SELECT 1 FROM meta WHERE key='review_ref_sent:' || dribbble_references.id
                )
                UNION ALL
                SELECT 'draft', id FROM review_drafts WHERE status='pending' AND admin_message_id IS NOT NULL
                UNION ALL
                SELECT 'test', substr(key, 13) FROM meta
                WHERE key GLOB 'review_test:*' AND value='pending'
            """).fetchall()
        return [tuple(row) for row in rows]

    def apply_webhook_decision(self, decision: Mapping[str, Any]) -> bool:
        kind, item, choice = decision["kind"], decision["item"], decision["choice"]
        if kind not in {"ref", "draft", "test"} or choice not in {"yes", "no"}:
            raise ValueError("Invalid webhook decision")
        status = "approved" if choice == "yes" else "rejected"
        with self.connection() as conn:
            inserted = conn.execute(
                "INSERT OR IGNORE INTO webhook_decisions(update_id, kind, item, choice) VALUES(?,?,?,?)",
                (decision["update_id"], kind, item, choice),
            )
            if inserted.rowcount == 0:
                return False
            if kind == "ref":
                updated = conn.execute(
                    "UPDATE dribbble_references SET status=? WHERE id=? AND status IN ('pending','accepted')",
                    (status, item),
                )
            elif kind == "draft":
                updated = conn.execute(
                    "UPDATE review_drafts SET status=? WHERE id=? AND status='pending' AND admin_message_id IS NOT NULL",
                    (status, item),
                )
            else:
                updated = conn.execute(
                    "UPDATE meta SET value=? WHERE key=? AND value='pending'",
                    (choice, "review_test:" + item),
                )
            return updated.rowcount == 1

    def decide_review_draft(self, draft_id: str, approved: bool) -> bool:
        with self.connection() as conn:
            result = conn.execute(
                "UPDATE review_drafts SET status = ? WHERE id = ? "
                "AND status = 'pending' AND admin_message_id IS NOT NULL",
                ("approved" if approved else "rejected", draft_id),
            )
            return result.rowcount == 1

    def claim_approved_draft(self, draft_id: str) -> Optional[Dict[str, Any]]:
        """Atomic claim: a failed or ambiguous send is never retried automatically."""
        with self.connection() as conn:
            result = conn.execute(
                "UPDATE review_drafts SET status = 'sending' "
                "WHERE id = ? AND status = 'approved' AND admin_message_id IS NOT NULL "
                "AND reference_id IN (SELECT id FROM dribbble_references WHERE status = 'approved')",
                (draft_id,),
            )
            if result.rowcount != 1:
                return None
            row = conn.execute("SELECT * FROM review_drafts WHERE id = ?", (draft_id,)).fetchone()
            return dict(row)

    def finish_review_delivery(self, draft_id: str, sent: bool) -> None:
        with self.connection() as conn:
            conn.execute(
                "UPDATE review_drafts SET status = ? WHERE id = ? AND status = 'sending'",
                ("published" if sent else "delivery_uncertain", draft_id),
            )

    def approved_review_ids(self) -> List[str]:
        with self.connection() as conn:
            return [str(row["id"]) for row in conn.execute(
                "SELECT id FROM review_drafts WHERE status = 'approved' ORDER BY created_at"
            ).fetchall()]

    def mark_reference_used(self, reference_id: str, when: Optional[str] = None) -> None:
        with self.connection() as conn:
            conn.execute(
                "UPDATE dribbble_references SET used_at = ? WHERE id = ?",
                (when or utcnow_iso(), reference_id),
            )

    def save_generated_media(
        self,
        *,
        reference_id: str,
        kind: str,
        provider: str,
        prompt: str,
        negative_prompt: str,
        image_path: str,
        video_path: str,
        width: int,
        height: int,
    ) -> int:
        with self.connection() as conn:
            cursor = conn.execute(
                """
                INSERT INTO generated_media(
                    reference_id, kind, provider, prompt, negative_prompt,
                    image_path, video_path, width, height, created_at, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'generated')
                """,
                (
                    reference_id,
                    kind,
                    provider,
                    prompt,
                    negative_prompt,
                    image_path,
                    video_path,
                    width,
                    height,
                    utcnow_iso(),
                ),
            )
            return int(cursor.lastrowid)

    def mark_generated_media_posted(
        self,
        media_id: int,
        *,
        post_id: int,
        telegram_message_id: Optional[int],
    ) -> None:
        with self.connection() as conn:
            conn.execute(
                """
                UPDATE generated_media
                   SET status = 'posted', post_id = ?, telegram_message_id = ?
                 WHERE id = ?
                """,
                (post_id, telegram_message_id, media_id),
            )

    def last_generated_kind(self) -> Optional[str]:
        with self.connection() as conn:
            row = conn.execute(
                "SELECT kind FROM generated_media ORDER BY id DESC LIMIT 1"
            ).fetchone()
        return str(row["kind"]) if row else None

    # ------------------------------------------------------------------
    # Служебное
    # ------------------------------------------------------------------
    def get_meta(self, key: str, default: Optional[str] = None) -> Optional[str]:
        with self.connection() as conn:
            row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return str(row["value"]) if row else default

    def set_meta(self, key: str, value: str) -> None:
        with self.connection() as conn:
            conn.execute(
                """
                INSERT INTO meta(key, value) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (key, value),
            )

    def save_bilingual_post(
        self,
        *,
        post_id: int,
        ru_text: str,
        en_title: str,
        en_text: str,
        content_source: str,
        ru_message_id: Optional[int],
    ) -> int:
        with self.connection() as conn:
            cursor = conn.execute(
                """
                INSERT INTO bilingual_posts(
                    post_id, ru_text, en_title, en_text, content_source,
                    ru_message_id, reddit_status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'pending', ?)
                """,
                (
                    post_id,
                    ru_text,
                    en_title,
                    en_text,
                    content_source,
                    ru_message_id,
                    utcnow_iso(),
                ),
            )
            return int(cursor.lastrowid)

    def mark_reddit_result(
        self,
        bilingual_id: int,
        *,
        status: str,
        reddit_post_id: str = "",
        reddit_url: str = "",
        reddit_comment_id: str = "",
        error: str = "",
    ) -> None:
        with self.connection() as conn:
            conn.execute(
                """
                UPDATE bilingual_posts
                   SET reddit_status = ?, reddit_post_id = ?, reddit_url = ?,
                       reddit_comment_id = ?, reddit_error = ?
                 WHERE id = ?
                """,
                (
                    status,
                    reddit_post_id,
                    reddit_url,
                    reddit_comment_id,
                    error[:1000],
                    bilingual_id,
                ),
            )

    def ensure_rhythm_anchor(self, date_str: str) -> str:
        anchor = self.get_meta("rhythm_anchor_date")
        if not anchor:
            self.set_meta("rhythm_anchor_date", date_str)
            return date_str
        return anchor

    def next_feed_swipes(self, minimum: int = 2, maximum: int = 12) -> int:
        """Random swipe count with no repeat until the 2..12 pool is exhausted."""
        raw = self.get_meta("feed_swipe_history") or "[]"
        try:
            history = [int(x) for x in json.loads(raw)]
        except Exception:
            history = []
        available = [n for n in range(minimum, maximum + 1) if n not in history]
        if not available:
            history = []
            available = list(range(minimum, maximum + 1))
        choice = random.choice(available)
        history.append(choice)
        self.set_meta("feed_swipe_history", json.dumps(history[-11:]))
        return choice

    def recent_feed_hashes(self, limit: int = 240) -> List[str]:
        """Average hashes of the live frames already used in compositions."""
        with self.connection() as conn:
            rows = conn.execute(
                "SELECT frame_hash FROM feed_frames ORDER BY created_at DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
        return [str(row["frame_hash"]) for row in rows]

    def remember_feed_frame(
        self,
        *,
        frame_hash: str,
        language: str,
        path: str,
        caption: str = "",
        source: str = "",
    ) -> None:
        with self.connection() as conn:
            conn.execute(
                """
                INSERT INTO feed_frames(frame_hash, language, path, caption, source, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(frame_hash) DO UPDATE SET
                    language = excluded.language,
                    path = excluded.path,
                    caption = excluded.caption,
                    source = excluded.source
                """,
                (frame_hash, language, path, caption, source, utcnow_iso()),
            )

    def next_marketing_angle(self, total: int = 7) -> int:
        last = self.get_meta("marketing_angle")
        index = 0 if last is None or not str(last).isdigit() else (int(last) + 1) % total
        self.set_meta("marketing_angle", str(index))
        return index

    def next_studio_composition(self, total: int = 10) -> int:
        last = self.get_meta("studio_composition")
        index = 0 if last is None or not str(last).isdigit() else (int(last) + 1) % total
        self.set_meta("studio_composition", str(index))
        return index

    def weekly_stats(self, days: int = 7) -> Dict[str, int]:
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(
            timespec="seconds"
        )
        with self.connection() as conn:
            tg_posts = conn.execute(
                "SELECT COUNT(*) AS n FROM posts WHERE created_at >= ?", (cutoff,)
            ).fetchone()["n"]
            reddit_kits = conn.execute(
                """
                SELECT COUNT(*) AS n FROM bilingual_posts
                 WHERE reddit_status = 'delivered_to_admin' AND created_at >= ?
                """,
                (cutoff,),
            ).fetchone()["n"]
            references = conn.execute(
                """
                SELECT COUNT(*) AS n FROM dribbble_references
                 WHERE status = 'accepted' AND discovered_at >= ?
                """,
                (cutoff,),
            ).fetchone()["n"]
            discussions = conn.execute(
                "SELECT COUNT(*) AS n FROM discussions WHERE found_at >= ?", (cutoff,)
            ).fetchone()["n"]
        return {
            "tg_posts": int(tg_posts),
            "reddit_kits": int(reddit_kits),
            "references": int(references),
            "discussions": int(discussions),
        }

    def vacuum(self) -> None:
        """Сжимает state/growth.db после удаления старых BLOB."""
        with self.connection() as conn:
            conn.execute("VACUUM")

    def checkpoint(self) -> None:
        """Сливает WAL в основной файл перед коммитом state/growth.db в git."""
        with self.connection() as conn:
            busy, _, _ = conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
            if busy:
                raise RuntimeError("Не удалось сохранить журнал SQLite")

    def persist_cloud_state(self, ref: str) -> None:
        """Save the claim to GitHub before the external publication is attempted."""
        self.checkpoint()
        subprocess.run(["git", "add", "-f", "--", str(self.path)], check=True)
        status = subprocess.run(
            ["git", "diff", "--cached", "--quiet", "--", str(self.path)]
        ).returncode
        if status == 1:
            subprocess.run(
                ["git", "commit", "-m", "chore: update bot state [skip ci]", "--", str(self.path)],
                check=True,
            )
        elif status:
            raise RuntimeError("Не удалось проверить изменения SQLite")
        # A scheduled checkout can become stale while the owner edits main.
        # Never overwrite a newer SQLite database or force-push the branch.
        def git(*args: str) -> str:
            return subprocess.check_output(["git", *args], text=True).strip()

        root = Path(git("rev-parse", "--show-toplevel"))
        state_path = self.path.resolve().relative_to(root.resolve()).as_posix()
        for attempt in range(3):
            git("fetch", "--no-tags", "origin", f"refs/heads/{ref}")
            remote = git("rev-parse", "FETCH_HEAD")
            head = git("rev-parse", "HEAD")
            base = git("merge-base", head, remote)
            if head == base:
                # No unpushed local commits, including an idle tick on an older HEAD.
                print("CLOUD_STATE_OK no pending local commits")
                return
            if remote != base:
                # Only replay bot-generated state commits over unrelated edits.
                # A changed remote DB requires reconciliation, not blind overwrite.
                local_commits = git("log", "--format=%s", f"{base}..{head}").splitlines()
                local_paths = git("log", "--format=", "--name-only", f"{base}..{head}").splitlines()
                if (not local_commits
                        or any(s != "chore: update bot state [skip ci]" for s in local_commits)
                        or any(p and p != state_path for p in local_paths)):
                    raise RuntimeError("Unexpected local commits; refusing to reconcile bot state")
                if subprocess.run(
                    ["git", "diff", "--quiet", base, remote, "--", state_path]
                ).returncode:
                    raise RuntimeError("Remote SQLite state changed; refusing to overwrite")
                result = subprocess.run(["git", "rebase", "--onto", remote, base])
                if result.returncode:
                    subprocess.run(["git", "rebase", "--abort"], check=True)
                    raise RuntimeError("Unable to reconcile bot state safely")
            result = subprocess.run(["git", "push", "origin", f"HEAD:refs/heads/{ref}"])
            if result.returncode == 0:
                print("CLOUD_STATE_OK pushed")
                return
            # A concurrent push may have advanced the remote after fetch.
            # Retry from the latest remote tip; persistent errors remain visible.
            if attempt == 2:
                result.check_returncode()
            print("CLOUD_STATE_RETRY remote may have advanced")

    def stats(self) -> Dict[str, int]:
        with self.connection() as conn:
            posts = conn.execute("SELECT COUNT(*) AS n FROM posts").fetchone()["n"]
            media = conn.execute("SELECT COUNT(*) AS n FROM media_usage").fetchone()["n"]
            sent = conn.execute(
                "SELECT COUNT(*) AS n FROM discussions WHERE status = 'sent'"
            ).fetchone()["n"]
            found = conn.execute("SELECT COUNT(*) AS n FROM discussions").fetchone()["n"]
        return {
            "posts": int(posts),
            "media_used": int(media),
            "discussions_found": int(found),
            "discussions_sent": int(sent),
        }

    def get_daily_tokens(self, day_iso: str) -> int:
        raw = self.get_meta(f"tokens_used_day:{day_iso}", "0")
        try:
            return max(0, int(raw or 0))
        except ValueError:
            return 0

    def add_daily_tokens(self, day_iso: str, delta: int) -> int:
        current = self.get_daily_tokens(day_iso)
        updated = current + max(0, int(delta))
        self.set_meta(f"tokens_used_day:{day_iso}", str(updated))
        return updated

    def remember_stock_url(self, url: str, media_id: str = "", stage: str = "instant") -> None:
        if not url:
            return
        with self.connection() as conn:
            self._mark_media_used(conn, url, media_id, stage)

    def save_instant_draft(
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
        tokens_used: int = 0,
    ) -> None:
        now = utcnow_iso()
        with self.connection() as conn:
            conn.execute(
                """
                INSERT INTO instant_drafts(
                    draft_id, task_update_id, kind, caption, artifact_path,
                    admin_message_id, telegram_file_id, status, tokens_used,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(draft_id) DO UPDATE SET
                    kind = excluded.kind,
                    caption = excluded.caption,
                    artifact_path = CASE WHEN excluded.artifact_path != '' THEN excluded.artifact_path ELSE instant_drafts.artifact_path END,
                    admin_message_id = COALESCE(excluded.admin_message_id, instant_drafts.admin_message_id),
                    telegram_file_id = COALESCE(excluded.telegram_file_id, instant_drafts.telegram_file_id),
                    status = excluded.status,
                    tokens_used = excluded.tokens_used,
                    updated_at = excluded.updated_at
                """,
                (
                    draft_id,
                    task_update_id,
                    kind,
                    caption,
                    artifact_path,
                    admin_message_id,
                    telegram_file_id,
                    status,
                    max(0, int(tokens_used)),
                    now,
                    now,
                ),
            )

    def get_instant_draft(self, draft_id: str = "latest") -> Optional[Dict[str, Any]]:
        with self.connection() as conn:
            if not draft_id or draft_id == "latest":
                row = conn.execute(
                    """
                    SELECT * FROM instant_drafts
                     WHERE status IN ('approved', 'pending')
                     ORDER BY CASE status WHEN 'approved' THEN 0 ELSE 1 END, created_at DESC
                     LIMIT 1
                    """
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT * FROM instant_drafts WHERE draft_id = ?",
                    (draft_id,),
                ).fetchone()
        return dict(row) if row else None

    def mark_instant_draft_published(self, draft_id: str, channel_message_id: Optional[int]) -> None:
        with self.connection() as conn:
            conn.execute(
                """
                UPDATE instant_drafts
                   SET status = 'published', published_message_id = ?, updated_at = ?
                 WHERE draft_id = ?
                """,
                (channel_message_id, utcnow_iso(), draft_id),
            )
