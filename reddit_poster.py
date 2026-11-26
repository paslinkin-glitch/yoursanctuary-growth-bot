"""Публикация в личный сабреддит Reddit через браузерную сессию.

Ключи REDDIT_CLIENT_ID/SECRET больше не нужны. Сессия обычного браузера
хранится в GitHub Secret REDDIT_SESSION_JSON (Playwright storage_state),
а имя сабреддита — в REDDIT_TARGET_SUBREDDIT.
"""
from __future__ import annotations

import json
import logging
import re
import time
from pathlib import Path
from typing import Any, Dict, Optional
from urllib.parse import urlparse

from config import env

log = logging.getLogger(__name__)


class RedditError(RuntimeError):
    pass


class RedditSessionExpired(RedditError):
    pass


class RedditBlocked(RedditError):
    pass


class RedditPoster:
    def __init__(self) -> None:
        self.session_json = env("REDDIT_SESSION_JSON")
        self.target = env("REDDIT_TARGET_SUBREDDIT").strip()
        self.proxy_url = env("PROXY_URL").strip()
        self.missing = [
            name
            for name, value in (
                ("REDDIT_SESSION_JSON", self.session_json),
                ("REDDIT_TARGET_SUBREDDIT", self.target),
            )
            if not value
        ]

    @property
    def available(self) -> bool:
        return not self.missing

    def _storage_state(self) -> Dict[str, Any]:
        try:
            state = json.loads(self.session_json)
        except ValueError as exc:
            raise RedditError("REDDIT_SESSION_JSON не является валидным JSON") from exc
        if not isinstance(state, dict) or not state.get("cookies"):
            raise RedditError("в REDDIT_SESSION_JSON нет cookies. Запустите export_reddit_session.py")
        return state

    def _proxy(self) -> Optional[Dict[str, str]]:
        if not self.proxy_url:
            return None
        parsed = urlparse(self.proxy_url)
        if not parsed.scheme or not parsed.hostname:
            raise RedditError("PROXY_URL должен быть вида http://host:port")
        data = {"server": f"{parsed.scheme}://{parsed.hostname}:{parsed.port or 8080}"}
        if parsed.username:
            data["username"] = parsed.username
        if parsed.password:
            data["password"] = parsed.password
        return data

    def _target_name(self) -> str:
        target = self.target.strip()
        if target.lower().startswith("r/"):
            target = target[2:]
        return target.strip().strip("/")

    def _submit_url(self) -> str:
        target = self._target_name()
        if target.lower().startswith("u_") or target.lower().startswith("u/"):
            username = target[2:].lstrip("/")
            return f"https://www.reddit.com/user/{username}/submit"
        return f"https://www.reddit.com/r/{target}/submit"

    def _launch(self):
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as exc:
            raise RedditError("Playwright не установлен") from exc
        playwright = sync_playwright().start()
        headless = env("REDDIT_BROWSER_HEADLESS", "false").lower() in {
            "1",
            "true",
            "yes",
        }
        try:
            browser = playwright.chromium.launch(
                # В GitHub Actions браузер идёт под Xvfb: он невидим, но
                # проходит проверки Reddit лучше, чем headless-режим.
                headless=headless,
                args=[
                    "--no-sandbox",
                    "--disable-dev-shm-usage",
                    "--disable-blink-features=AutomationControlled",
                ],
            )
        except Exception as exc:
            playwright.stop()
            raise RedditError(f"Не удалось запустить Chromium: {str(exc)[:300]}") from None
        proxy = self._proxy()
        context = browser.new_context(
            storage_state=self._storage_state(),
            viewport={"width": 1440, "height": 1100},
            locale="en-US",
            timezone_id="Asia/Vladivostok",
            proxy=proxy,
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/131.0.0.0 Safari/537.36"
            ),
        )
        context.add_init_script(
            "Object.defineProperty(navigator, 'webdriver', {get: () => undefined});"
        )
        return playwright, browser, context

    @staticmethod
    def _fill_first(page, selectors: list[str], value: str) -> bool:
        for selector in selectors:
            try:
                locator = page.locator(selector).first
                if locator.count() == 0:
                    continue
                locator.wait_for(state="visible", timeout=8000)
                locator.click()
                locator.fill(value)
                return True
            except Exception:
                continue
        return False

    def _body_locator(self, page):
        selectors = [
            "div[contenteditable='true'][role='textbox']",
            "div[contenteditable='true']",
            "textarea[placeholder*='body' i]",
            "textarea[placeholder*='text' i]",
        ]
        for selector in selectors:
            try:
                locator = page.locator(selector).first
                if locator.count() > 0:
                    return locator
            except Exception:
                continue
        return None

    def _is_login_or_blocked(self, page) -> None:
        url = page.url.lower()
        if "/login" in url:
            raise RedditSessionExpired("Reddit просит войти. Пора обновить сессию Reddit")
        try:
            body = page.locator("body").inner_text(timeout=5000).lower()
        except Exception:
            body = ""
        if "blocked by network security" in body or "you've been blocked" in body:
            raise RedditBlocked(
                "Reddit блокирует IP. Включите VPN или задайте PROXY_URL и повторите"
            )
        if "log in" in body and "password" in body and "forgot" in body:
            raise RedditSessionExpired("Reddit просит войти. Пора обновить сессию Reddit")

    def _click_post(self, page) -> None:
        selectors = [
            "button:has-text('Post')",
            "button[type='submit']:has-text('Post')",
            "faceplate-button:has-text('Post')",
        ]
        for selector in selectors:
            try:
                button = page.locator(selector).last
                if button.count() == 0:
                    continue
                button.wait_for(state="visible", timeout=10000)
                button.click()
                return
            except Exception:
                continue
        raise RedditError("Не нашёл кнопку Post на странице Reddit")

    def _post_body_comment(self, page, body: str) -> str:
        editor = self._body_locator(page)
        if editor is None:
            return ""
        try:
            editor.click()
            editor.fill(body[:9000])
            page.wait_for_timeout(500)
            for selector in [
                "button:has-text('Comment')",
                "button[type='submit']:has-text('Comment')",
            ]:
                button = page.locator(selector).last
                if button.count() > 0:
                    button.click()
                    page.wait_for_timeout(2500)
                    return "comment-posted"
        except Exception as exc:
            log.warning("Не удалось добавить английский текст комментарием: %s", exc)
        return ""

    def publish(
        self,
        *,
        title: str,
        body: str,
        image_path: str,
        video_path: str = "",
    ) -> Dict[str, Any]:
        if not self.available:
            raise RedditError("missing_secrets: " + ", ".join(self.missing))
        media_path = Path(video_path or image_path)
        if not media_path.exists() or media_path.stat().st_size < 1000:
            raise RedditError("медиафайл для Reddit не найден")
        post_type = "VIDEO" if video_path else "IMAGE"
        url = f"{self._submit_url()}?type={post_type}"
        log.info("Reddit: открываю %s", url)

        playwright = browser = context = None
        try:
            playwright, browser, context = self._launch()
            page = context.new_page()
            page.set_default_timeout(30000)
            page.goto(url, wait_until="domcontentloaded", timeout=90000)
            page.wait_for_timeout(3500)
            self._is_login_or_blocked(page)

            # Иногда Reddit показывает промежуточную кнопку Images & Video.
            if page.locator("input[type='file']").count() == 0:
                for label in ("Images & Video", "Images", "Image", "Photo"):
                    try:
                        page.get_by_text(label, exact=False).first.click(timeout=2500)
                        page.wait_for_timeout(1200)
                        break
                    except Exception:
                        continue

            file_input = page.locator("input[type='file']").first
            if file_input.count() == 0:
                raise RedditError("не нашёл поле загрузки медиа на Reddit")
            file_input.set_input_files(str(media_path.resolve()))
            page.wait_for_timeout(5000)
            self._is_login_or_blocked(page)

            title_selectors = [
                "textarea[placeholder*='Title' i]",
                "input[placeholder*='Title' i]",
                "textarea[name='title']",
                "input[name='title']",
                "[contenteditable='true'][aria-label*='title' i]",
            ]
            if not self._fill_first(page, title_selectors, title[:300]):
                raise RedditError("не нашёл поле заголовка Reddit")

            body_written = False
            editor = self._body_locator(page)
            if editor is not None:
                try:
                    editor.click()
                    editor.fill(body[:9000])
                    body_written = True
                except Exception:
                    body_written = False

            self._click_post(page)
            deadline = time.time() + 45
            post_url = ""
            while time.time() < deadline:
                page.wait_for_timeout(1500)
                if "/comments/" in page.url:
                    post_url = page.url.split("?")[0]
                    break
                try:
                    txt = page.locator("body").inner_text(timeout=3000).lower()
                except Exception:
                    txt = ""
                self._is_login_or_blocked(page)
                if "something went wrong" in txt or "unable to post" in txt:
                    raise RedditError("Reddit показал ошибку публикации")
            if not post_url:
                raise RedditError("Reddit не подтвердил публикацию: URL поста не найден")

            comment_id = ""
            if not body_written:
                try:
                    page.goto(post_url, wait_until="domcontentloaded", timeout=60000)
                    page.wait_for_timeout(2500)
                    comment_id = self._post_body_comment(page, body)
                except Exception as exc:
                    log.warning("Пост создан, но комментарий с текстом не добавлен: %s", exc)

            match = re.search(r"/comments/([^/]+)/", post_url)
            post_id = match.group(1) if match else ""
            log.info("Reddit: пост опубликован %s id=%s", post_url, post_id)
            return {
                "status": "posted",
                "kind": "video" if video_path else "image",
                "post_id": post_id,
                "url": post_url,
                "comment_id": comment_id,
                "body_in_post": body_written,
            }
        except (RedditSessionExpired, RedditBlocked, RedditError):
            raise
        except Exception as exc:
            raise RedditError(f"ошибка браузерной публикации: {str(exc)[:500]}") from None
        finally:
            try:
                if context is not None:
                    context.close()
            except Exception:
                pass
            try:
                if browser is not None:
                    browser.close()
            except Exception:
                pass
            try:
                if playwright is not None:
                    playwright.stop()
            except Exception:
                pass
