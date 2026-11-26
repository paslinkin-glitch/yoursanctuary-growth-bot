r"""Локальный помощник входа в Reddit.

Запустите:
    .venv\Scripts\python.exe export_reddit_session.py

Откроется обычное окно браузера. Войдите в Reddit руками, затем вернитесь
в консоль и укажите сабреддит. Скрипт сохранит browser storage_state
(cookies) в GitHub Secret REDDIT_SESSION_JSON и имя сабреддита в
REDDIT_TARGET_SUBREDDIT. Сами cookies никогда не печатаются.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

from playwright.sync_api import sync_playwright

BASE_DIR = Path(__file__).resolve().parent
STATUS_PATH = BASE_DIR / "logs" / "reddit_session_status.json"
DEFAULT_REPO = "paslinkin-glitch/yoursanctuary-growth-bot"


def write_status(data: Dict[str, Any]) -> None:
    STATUS_PATH.parent.mkdir(parents=True, exist_ok=True)
    STATUS_PATH.write_text(
        json.dumps(data, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def gh_secret_set(repo: str, name: str, value: str) -> None:
    result = subprocess.run(
        ["gh", "secret", "set", name, "-R", repo],
        input=value,
        text=True,
        capture_output=True,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"gh secret set {name} failed: {result.stderr[-500:]}"
        )


def get_logged_in_user(page) -> Optional[str]:
    try:
        result = page.evaluate(
            """async () => {
                try {
                    const r = await fetch('/api/me.json', {
                        credentials: 'include',
                        headers: {'Accept': 'application/json'}
                    });
                    if (!r.ok) return {status: r.status, name: null};
                    const j = await r.json();
                    return {status: 200, name: (j && j.data && j.data.name) || null};
                } catch (e) {
                    return {status: 0, name: null};
                }
            }"""
        )
    except Exception:
        return None
    if isinstance(result, dict) and result.get("name"):
        return str(result["name"])
    return None


def ask_target() -> str:
    try:
        import tkinter as tk
        from tkinter import simpledialog

        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        value = simpledialog.askstring(
            "Yoursanctuary · Reddit",
            "Сабреддит без r/ (OK с пустым полем = личный профиль).\n"
            "После OK откроется браузер для входа.",
            parent=root,
        )
        root.destroy()
        return (value or "").strip()
    except Exception:
        return input(
            "Сабреддит без r/ (Enter = личный профиль): "
        ).strip()


def get_logged_in_user_dom(page) -> Optional[str]:
    try:
        hrefs = page.locator("a[href^='/user/']").evaluate_all(
            "els => els.map(e => e.getAttribute('href'))"
        )
    except Exception:
        return None
    for href in hrefs or []:
        if not href:
            continue
        parts = [part for part in href.split("/") if part]
        if len(parts) >= 2 and parts[0] == "user":
            candidate = parts[1]
            if candidate and candidate not in {"me", "login"}:
                return candidate
    return None


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--subreddit", default="", help="например r/insomnia или u_username")
    parser.add_argument("--repo", default=DEFAULT_REPO)
    parser.add_argument("--timeout", type=int, default=900)
    parser.add_argument(
        "--proxy",
        default=os.getenv("PROXY_URL", ""),
        help="http://host:port, если Reddit блокирует прямой IP",
    )
    parser.add_argument(
        "--inspect",
        action="store_true",
        help="после входа открыть страницу создания поста и сохранить скриншот",
    )
    args = parser.parse_args()

    write_status({"state": "starting", "at": datetime.now(timezone.utc).isoformat()})
    username = ""
    state: Dict[str, Any] = {}
    target = args.subreddit.strip()
    if target.lower().startswith("r/"):
        target = target[2:]
    target = target.strip().strip("/")
    print("Открываю Reddit. Войдите в аккаунт в окне браузера.")
    print("После входа скрипт сам сохранит cookies в GitHub Secrets.")
    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=False,
            ignore_default_args=["--enable-automation"],
            args=[
                "--no-sandbox",
                "--disable-dev-shm-usage",
                "--disable-blink-features=AutomationControlled",
            ],
        )
        context_kwargs = {
            "viewport": {"width": 1280, "height": 900},
            "locale": "en-US",
            "user_agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/131.0.0.0 Safari/537.36"
            ),
            "extra_http_headers": {"Accept-Language": "en-US,en;q=0.9"},
        }
        if args.proxy:
            parsed = __import__("urllib.parse", fromlist=["urlparse"]).urlparse(args.proxy)
            if not parsed.hostname:
                raise RuntimeError("Пустой PROXY_URL")
            proxy = {"server": f"{parsed.scheme or 'http'}://{parsed.hostname}:{parsed.port or 8080}"}
            if parsed.username:
                proxy["username"] = parsed.username
            if parsed.password:
                proxy["password"] = parsed.password
            context_kwargs["proxy"] = proxy
        context = browser.new_context(**context_kwargs)
        context.add_init_script(
            "Object.defineProperty(navigator, 'webdriver', {get: () => undefined});"
        )
        # Google OAuth отклоняет Chrome for Testing. Закрываем этот путь,
        # чтобы вход шёл через пароль Reddit или one-time email link.
        context.route(
            "https://accounts.google.com/**",
            lambda route: route.abort(),
        )
        context.add_init_script(
            """
            (() => {
              if (!location.hostname.endsWith('reddit.com')) return;
              const addBanner = () => {
                if (!location.pathname.startsWith('/login')) return;
                if (document.getElementById('ys-login-help')) return;
                const box = document.createElement('div');
                box.id = 'ys-login-help';
                box.textContent = 'Google-вход в тестовом браузере заблокирован. Используйте Email me a one-time link или пароль Reddit.';
                Object.assign(box.style, {
                  position: 'fixed', top: '0', left: '0', right: '0',
                  zIndex: '2147483647', background: '#1a1a1a', color: '#fff',
                  font: '16px/1.5 system-ui, sans-serif', padding: '14px 20px',
                  textAlign: 'center', borderBottom: '2px solid #d4a373'
                });
                document.documentElement.appendChild(box);
              };
              const hideGoogle = () => {
                document.querySelectorAll('button, a, div[role="button"]').forEach((el) => {
                  const t = (el.innerText || '').toLowerCase();
                  if (t.includes('google') || t.includes('гугл')) el.style.display = 'none';
                });
              };
              const tick = () => { addBanner(); hideGoogle(); };
              setInterval(tick, 800);
              document.addEventListener('DOMContentLoaded', tick);
            })();
            """
        )

        page = context.new_page()
        page.on("popup", lambda popup: popup.close())
        try:
            page.goto(
                "https://www.reddit.com/login",
                wait_until="domcontentloaded",
                timeout=60000,
            )
            deadline = time.time() + max(120, args.timeout)
            while time.time() < deadline:
                username = (
                    get_logged_in_user(page)
                    or get_logged_in_user_dom(page)
                    or ""
                )
                if username:
                    break
                page.wait_for_timeout(2000)
            if not username:
                raise RuntimeError(
                    "Не увидел вход в Reddit. Войдите в аккаунт и оставьте окно открытым."
                )
            print(f"Вход выполнен: u/{username}")
            if not target:
                target = ask_target() or f"u_{username}"
            if target.lower().startswith("r/"):
                target = target[2:]
            target = target.strip().strip("/")
            if not target:
                target = f"u_{username}"
            print(f"Целевой сабреддит: {target}")
            state = context.storage_state()
            cookie_count = len(state.get("cookies", []))
            print(f"Cookies получены: {cookie_count}. Загружаю в GitHub Secrets...")
            gh_secret_set(args.repo, "REDDIT_SESSION_JSON", json.dumps(state, ensure_ascii=False))
            gh_secret_set(args.repo, "REDDIT_TARGET_SUBREDDIT", target)
            status = {
                "state": "ok",
                "username": username,
                "target": target,
                "cookies": cookie_count,
                "uploaded": True,
                "at": datetime.now(timezone.utc).isoformat(),
            }
            if args.inspect:
                try:
                    if target.lower().startswith("u_") or target.lower().startswith("u/"):
                        submit_url = f"https://www.reddit.com/user/{target[2:].lstrip('/')}/submit"
                    else:
                        submit_url = f"https://www.reddit.com/r/{target}/submit"
                    page.goto(
                        f"{submit_url}?type=IMAGE",
                        wait_until="domcontentloaded",
                        timeout=90000,
                    )
                    page.wait_for_timeout(5000)
                    screenshot = BASE_DIR / "logs" / "reddit_composer.png"
                    page.screenshot(path=str(screenshot), full_page=False)
                    status["composer"] = {
                        "url": page.url,
                        "title": page.title(),
                        "file_inputs": page.locator("input[type='file']").count(),
                        "textareas": page.locator("textarea").count(),
                        "contenteditables": page.locator(
                            "[contenteditable='true']"
                        ).count(),
                        "buttons": page.locator("button").count(),
                        "screenshot": str(screenshot),
                    }
                    print("Страница создания поста сохранена в logs/reddit_composer.png")
                except Exception as inspect_exc:
                    status["composer_error"] = str(inspect_exc)[:400]
                    print(f"Не удалось открыть composer для проверки: {inspect_exc}")
            write_status(status)
            print("Готово. REDDIT_SESSION_JSON и REDDIT_TARGET_SUBREDDIT загружены.")
            print("Окно можно закрыть.")
            page.wait_for_timeout(1000)
            return 0
        except Exception as exc:
            write_status(
                {
                    "state": "error",
                    "username": username,
                    "error": str(exc)[:600],
                    "at": datetime.now(timezone.utc).isoformat(),
                }
            )
            print(f"Ошибка: {exc}")
            return 1
        finally:
            try:
                context.close()
            except Exception:
                pass
            try:
                browser.close()
            except Exception:
                pass


if __name__ == "__main__":
    raise SystemExit(main())
