"""SQLite-хранилище Yoursanctuary Growth.

База помнит использованные кадры, опубликованные посты и найденные
обсуждения. Благодаря этому бот не повторяет медиа и не присылает
админу одну и ту же ветку дважды.
"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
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
    status TEXT NOT NULL DEFAULT 'accepted',
    discovered_at TEXT NOT NULL,
    used_at TEXT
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
CREATE TABLE IF NOT EXISTS reddit_queue (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    post_id INTEGER,
    bilingual_id INTEGER,
    prepared_date TEXT NOT NULL,
    scheduled_date TEXT NOT NULL,
    en_title TEXT NOT NULL,
    en_text TEXT NOT NULL,
    kind TEXT NOT NULL,
    media_name TEXT,
    media_mime TEXT,
    media_blob BLOB,
    thumb_name TEXT,
    thumb_mime TEXT,
    thumb_blob BLOB,
    status TEXT NOT NULL DEFAULT 'pending',
    attempts INTEGER NOT NULL DEFAULT 0,
    reddit_post_id TEXT,
    reddit_url TEXT,
    error TEXT,
    created_at TEXT NOT NULL,
    posted_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_bilingual_post ON bilingual_posts(post_id);
CREATE INDEX IF NOT EXISTS idx_reddit_queue_due ON reddit_queue(status, scheduled_date);

CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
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
                        WHEN dribbble_references.used_at IS NOT NULL THEN 'accepted'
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
                 WHERE status = 'accepted' AND used_at IS NULL
                 ORDER BY relevance DESC, discovered_at ASC
                 LIMIT 1
                """
            ).fetchone()
        return dict(row) if row else None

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

    def enqueue_reddit_post(
        self,
        *,
        post_id: int,
        bilingual_id: int,
        prepared_date: str,
        scheduled_date: str,
        en_title: str,
        en_text: str,
        kind: str,
        media_name: str,
        media_mime: str,
        media_bytes: bytes,
        thumb_name: str = "",
        thumb_mime: str = "",
        thumb_bytes: bytes = b"",
    ) -> int:
        with self.connection() as conn:
            cursor = conn.execute(
                """
                INSERT INTO reddit_queue(
                    post_id, bilingual_id, prepared_date, scheduled_date,
                    en_title, en_text, kind, media_name, media_mime, media_blob,
                    thumb_name, thumb_mime, thumb_blob, status, attempts, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', 0, ?)
                """,
                (
                    post_id,
                    bilingual_id,
                    prepared_date,
                    scheduled_date,
                    en_title,
                    en_text,
                    kind,
                    media_name,
                    media_mime,
                    media_bytes,
                    thumb_name,
                    thumb_mime,
                    thumb_bytes or None,
                    utcnow_iso(),
                ),
            )
            return int(cursor.lastrowid)

    def next_due_reddit_post(self, scheduled_date: str) -> Optional[Dict[str, Any]]:
        with self.connection() as conn:
            row = conn.execute(
                """
                SELECT * FROM reddit_queue
                 WHERE status = 'pending' AND scheduled_date = ?
                 ORDER BY id ASC LIMIT 1
                """,
                (scheduled_date,),
            ).fetchone()
        return dict(row) if row else None

    def mark_reddit_queue_posted(
        self,
        queue_id: int,
        *,
        reddit_post_id: str,
        reddit_url: str,
    ) -> None:
        with self.connection() as conn:
            conn.execute(
                """
                UPDATE reddit_queue
                   SET status = 'posted', posted_at = ?, reddit_post_id = ?,
                       reddit_url = ?, error = '', media_blob = NULL, thumb_blob = NULL
                 WHERE id = ?
                """,
                (utcnow_iso(), reddit_post_id, reddit_url, queue_id),
            )

    def skip_reddit_queue_missing_secrets(self, queue_id: int, reason: str) -> None:
        with self.connection() as conn:
            conn.execute(
                """
                UPDATE reddit_queue
                   SET status = 'skipped', error = ?, media_blob = NULL, thumb_blob = NULL
                 WHERE id = ?
                """,
                (reason[:500], queue_id),
            )

    def fail_reddit_queue(self, queue_id: int, error: str, *, final: bool) -> int:
        with self.connection() as conn:
            row = conn.execute(
                "SELECT attempts FROM reddit_queue WHERE id = ?", (queue_id,)
            ).fetchone()
            attempts = int(row["attempts"]) + 1 if row else 1
            conn.execute(
                """
                UPDATE reddit_queue
                   SET attempts = ?, status = ?, error = ?,
                       media_blob = CASE WHEN ? THEN NULL ELSE media_blob END,
                       thumb_blob = CASE WHEN ? THEN NULL ELSE thumb_blob END
                 WHERE id = ?
                """,
                (
                    attempts,
                    "failed" if final else "pending",
                    error[:800],
                    1 if final else 0,
                    1 if final else 0,
                    queue_id,
                ),
            )
            return attempts

    def expire_stale_reddit_queue(self, today: str) -> int:
        with self.connection() as conn:
            cursor = conn.execute(
                """
                UPDATE reddit_queue
                   SET status = 'expired',
                       error = 'missed morning window',
                       media_blob = NULL, thumb_blob = NULL
                 WHERE status = 'pending' AND scheduled_date < ?
                """,
                (today,),
            )
            return int(cursor.rowcount or 0)

    def weekly_stats(self, days: int = 7) -> Dict[str, int]:
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(
            timespec="seconds"
        )
        with self.connection() as conn:
            tg_posts = conn.execute(
                "SELECT COUNT(*) AS n FROM posts WHERE created_at >= ?", (cutoff,)
            ).fetchone()["n"]
            reddit_posts = conn.execute(
                """
                SELECT COUNT(*) AS n FROM reddit_queue
                 WHERE status = 'posted' AND posted_at >= ?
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
            "reddit_posts": int(reddit_posts),
            "references": int(references),
            "discussions": int(discussions),
        }

    def vacuum(self) -> None:
        """Сжимает state/growth.db после удаления медиа-BLOB из очереди."""
        with self.connection() as conn:
            conn.execute("VACUUM")

    def checkpoint(self) -> None:
        """Сливает WAL в основной файл перед коммитом state/growth.db в git."""
        with self.connection() as conn:
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")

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
