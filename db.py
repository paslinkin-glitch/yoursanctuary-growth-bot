"""SQLite-хранилище Yoursanctuary Growth.

База помнит использованные кадры, опубликованные посты и найденные
обсуждения. Благодаря этому бот не повторяет медиа и не присылает
админу одну и ту же ветку дважды.
"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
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

CREATE INDEX IF NOT EXISTS idx_posts_created_at ON posts(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_discussions_status ON discussions(status, found_at DESC);
CREATE INDEX IF NOT EXISTS idx_discussions_sent_at ON discussions(sent_at DESC);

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
