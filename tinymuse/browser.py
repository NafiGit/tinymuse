"""A real headless browser for the agent (Playwright + Chromium).

It returns the page text plus a screenshot, and spots sign-in walls so the
agent can hand control to the human instead of guessing passwords."""
import os
import re
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

LOGIN_HINTS = re.compile(r"\b(sign in|log in|password)\b", re.I)


def open_page(url, shots: Path, launch_kwargs=None):
    shots.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        kw = dict(launch_kwargs or {})
        if os.environ.get("CHROMIUM_PATH"):  # optional: use an existing Chromium build
            kw["executable_path"] = os.environ["CHROMIUM_PATH"]
        browser = p.chromium.launch(**kw)
        page = browser.new_page(viewport={"width": 1280, "height": 800})
        page.goto(url, wait_until="domcontentloaded", timeout=45000)
        title = page.title()
        text = page.inner_text("body")[:6000]
        has_password = page.locator("input[type=password]").count() > 0
        shot = shots / f"{int(time.time())}.png"
        page.screenshot(path=str(shot))
        browser.close()
    return {"title": title, "text": text, "shot": shot.name,
            "needs_login": has_password or bool(LOGIN_HINTS.search(title))}
