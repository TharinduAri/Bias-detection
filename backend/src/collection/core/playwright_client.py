from __future__ import annotations

import asyncio
import logging
import os
from dataclasses import dataclass

from .extraction import extract_with_trafilatura

logger = logging.getLogger(__name__)

PLAYWRIGHT_HEADLESS = os.getenv("PLAYWRIGHT_HEADLESS", "true").strip().lower() == "true"
PLAYWRIGHT_TIMEOUT_MS = int(os.getenv("PLAYWRIGHT_NAV_TIMEOUT_MS", "25000"))
PLAYWRIGHT_POST_LOAD_WAIT_MS = int(os.getenv("PLAYWRIGHT_POST_LOAD_WAIT_MS", "1000"))
PLAYWRIGHT_MAX_PAGES = max(1, int(os.getenv("PLAYWRIGHT_MAX_PAGES", "4")))
PLAYWRIGHT_WAIT_UNTIL = os.getenv("PLAYWRIGHT_WAIT_UNTIL", "domcontentloaded").strip()
PLAYWRIGHT_USER_AGENT = os.getenv(
    "PLAYWRIGHT_USER_AGENT",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
)


@dataclass
class RenderedPage:
    url: str
    raw_html: str


class _PlaywrightRuntime:
    def __init__(self) -> None:
        self._init_lock = asyncio.Lock()
        self._page_sem = asyncio.Semaphore(PLAYWRIGHT_MAX_PAGES)
        self._playwright = None
        self._browser = None
        self._context = None
        self._import_failed = False
        self._import_error_text = ""

    async def start(self) -> None:
        if not _is_enabled() or self._context is not None or self._import_failed:
            return

        async with self._init_lock:
            if self._context is not None or self._import_failed:
                return
            try:
                from playwright.async_api import async_playwright
            except Exception as exc:
                self._import_failed = True
                self._import_error_text = str(exc)
                logger.warning(
                    "[Playwright] Disabled: playwright import failed (%s).",
                    exc,
                )
                return

            try:
                self._playwright = await async_playwright().start()
                self._browser = await self._playwright.chromium.launch(
                    headless=PLAYWRIGHT_HEADLESS,
                    args=[
                        "--disable-blink-features=AutomationControlled",
                        "--disable-dev-shm-usage",
                        "--no-sandbox",
                    ],
                )
                self._context = await self._browser.new_context(
                    user_agent=PLAYWRIGHT_USER_AGENT,
                    viewport={"width": 1440, "height": 2200},
                    java_script_enabled=True,
                )
                logger.info(
                    "[Playwright] Chromium started (headless=%s, max_pages=%d).",
                    PLAYWRIGHT_HEADLESS,
                    PLAYWRIGHT_MAX_PAGES,
                )
            except Exception as exc:
                logger.warning("[Playwright] Startup failed: %s", exc)
                await self.stop()

    async def stop(self) -> None:
        async with self._init_lock:
            if self._context is not None:
                await self._context.close()
            if self._browser is not None:
                await self._browser.close()
            if self._playwright is not None:
                await self._playwright.stop()
            self._context = None
            self._browser = None
            self._playwright = None

    async def render(self, url: str) -> RenderedPage | None:
        if not _is_enabled():
            return None

        await self.start()
        if self._context is None:
            return None

        async with self._page_sem:
            page = await self._context.new_page()
            try:
                await page.goto(
                    url,
                    wait_until=PLAYWRIGHT_WAIT_UNTIL,
                    timeout=PLAYWRIGHT_TIMEOUT_MS,
                )
                if PLAYWRIGHT_POST_LOAD_WAIT_MS > 0:
                    await page.wait_for_timeout(PLAYWRIGHT_POST_LOAD_WAIT_MS)
                html = await page.content()
                final_url = page.url or url
                return RenderedPage(url=final_url, raw_html=html)
            finally:
                await page.close()


_RUNTIME = _PlaywrightRuntime()


def _is_enabled() -> bool:
    return os.getenv("SCRAPE_USE_PLAYWRIGHT", "true").strip().lower() == "true"


async def start_playwright_runtime() -> None:
    await _RUNTIME.start()


async def stop_playwright_runtime() -> None:
    await _RUNTIME.stop()


async def extract_with_playwright(url: str) -> dict[str, str] | None:
    rendered = await _RUNTIME.render(url)
    if rendered is None:
        return None

    result = extract_with_trafilatura(rendered.raw_html, rendered.url)
    result["raw_html"] = rendered.raw_html
    return result
