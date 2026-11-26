"""Публикация сгенерированного кадра в личный сабреддит через Reddit API.

Текст поста Reddit API для image/video-постов не принимает отдельным
полем, поэтому английский текст публикуется первым комментарием автора
под медиа-постом. Заголовок и ссылка при этом остаются в самом посте.
"""
from __future__ import annotations

import logging
import os
from typing import Any, Dict, List, Optional

import requests

from config import env

log = logging.getLogger(__name__)

REQUIRED = [
    "REDDIT_CLIENT_ID",
    "REDDIT_CLIENT_SECRET",
    "REDDIT_USERNAME",
    "REDDIT_PASSWORD",
    "REDDIT_TARGET_SUBREDDIT",
]


class RedditError(RuntimeError):
    pass


class RedditPoster:
    def __init__(self) -> None:
        self.client_id = env("REDDIT_CLIENT_ID")
        self.client_secret = env("REDDIT_CLIENT_SECRET")
        self.username = env("REDDIT_USERNAME")
        self.password = env("REDDIT_PASSWORD")
        self.target = env("REDDIT_TARGET_SUBREDDIT")
        self.proxy_url = env("PROXY_URL")
        self.missing = [name for name in REQUIRED if not env(name)]

    @property
    def available(self) -> bool:
        return not self.missing

    def _target_name(self) -> str:
        target = self.target.strip()
        if target.lower().startswith("r/"):
            target = target[2:]
        return target.strip("/")

    def _make_client(self):
        try:
            import praw
        except ImportError as exc:
            raise RedditError("PRAW не установлен") from exc

        session = requests.Session()
        if self.proxy_url:
            session.proxies.update(
                {"http": self.proxy_url, "https": self.proxy_url}
            )
        requestor_kwargs: Dict[str, Any] = {"timeout": 45}
        if self.proxy_url:
            requestor_kwargs["session"] = session
        try:
            return praw.Reddit(
                client_id=self.client_id,
                client_secret=self.client_secret,
                username=self.username,
                password=self.password,
                user_agent=(
                    "script:yoursanctuary-growth-bot:1.0 "
                    f"(by /u/{self.username})"
                ),
                requestor_kwargs=requestor_kwargs,
                validate_on_submit=True,
            )
        except Exception as exc:
            raise RedditError(f"не удалось создать Reddit-клиент: {str(exc)[:300]}") from None

    def publish(
        self,
        *,
        title: str,
        body: str,
        image_path: str,
        video_path: str = "",
    ) -> Dict[str, Any]:
        if not self.available:
            raise RedditError(
                "missing_secrets: " + ", ".join(self.missing)
            )
        if not title.strip() or not body.strip():
            raise RedditError("пустой английский заголовок или текст")
        reddit = self._make_client()
        target = self._target_name()
        if not target:
            raise RedditError("пустой REDDIT_TARGET_SUBREDDIT")
        try:
            subreddit = reddit.subreddit(target)
            if video_path:
                submission = subreddit.submit_video(
                    title=title[:300],
                    video_path=video_path,
                    thumbnail_path=image_path,
                    timeout=180,
                    videogif=False,
                )
                kind = "video"
            else:
                submission = subreddit.submit_image(
                    title=title[:300],
                    image_path=image_path,
                    timeout=120,
                )
                kind = "image"
            if submission is None:
                raise RedditError("Reddit не вернул submission")
            comment_id = ""
            try:
                comment = submission.reply(body[:9000])
                comment_id = getattr(comment, "id", "") or ""
            except Exception as exc:
                log.warning("Reddit-пост создан, но английский текст-комментарий не добавлен: %s", exc)
            url = f"https://www.reddit.com{submission.permalink}"
            log.info("Reddit: опубликовано %s (%s) id=%s", url, kind, submission.id)
            return {
                "status": "posted",
                "kind": kind,
                "post_id": submission.id,
                "url": url,
                "comment_id": comment_id,
            }
        except Exception as exc:
            message = str(exc).replace(self.password or "__never__", "<REDACTED>")
            message = message.replace(self.client_secret or "__never__", "<REDACTED>")
            raise RedditError(message[:500]) from None
