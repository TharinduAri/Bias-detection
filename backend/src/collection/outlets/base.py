from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from datetime import datetime
from typing import Any

import httpx
import xml.etree.ElementTree as ET

from src.collection.core.extraction import extract_with_trafilatura
from src.collection.core.http_client import fetch, fetch_xml
from src.collection.core.playwright_client import extract_with_playwright
from src.collection.core.utils import (
    domain_of,
    is_article_url,
    parse_metadata_datetime,
    strip_html,
    tag_name,
)

logger = logging.getLogger(__name__)


class BaseOutletScraper(ABC):
    """Abstract base for a per-outlet scraper."""

    name: str = ""
    url: str = ""

    def __init__(self, name: str, url: str) -> None:
        self.name = name
        self.url = url.rstrip("/")
        self._domain = domain_of(url)

    @abstractmethod
    async def discover_urls(
        self,
        client: httpx.AsyncClient,
        days_back: int,
        max_articles: int,
    ) -> list[dict[str, str]]:
        """Return list of {outlet, url, title, date} dicts."""

    async def extract_content(
        self, url: str, client: httpx.AsyncClient
    ) -> dict[str, str]:
        return await self._extract_article_payload(url, client)

    def should_skip_url(self, url: str) -> bool:
        return not is_article_url(url)

    def _article_stub(
        self,
        url: str,
        date: datetime | None = None,
        title: str = "",
    ) -> dict[str, str]:
        return {
            "outlet": self.name,
            "url": url,
            "title": title or url,
            "date": (date or datetime.now()).strftime("%Y-%m-%d %H:%M:%S"),
        }

    async def _fetch(self, client: httpx.AsyncClient, url: str, **kw: Any) -> httpx.Response:
        return await fetch(client, url, **kw)

    async def _fetch_xml(self, client: httpx.AsyncClient, url: str) -> ET.Element | None:
        return await fetch_xml(client, url)

    async def _extract_article_payload(
        self,
        url: str,
        client: httpx.AsyncClient,
        *,
        follow_redirects: bool = True,
        extra_headers: dict[str, str] | None = None,
        allow_playwright: bool = True,
    ) -> dict[str, str]:
        if allow_playwright:
            try:
                playwright_payload = await extract_with_playwright(url)
                if playwright_payload is not None:
                    return playwright_payload
            except Exception as exc:
                logger.debug("[%s] Playwright extraction failed for %s: %s", self.name, url, exc)

        resp = await fetch(
            client,
            url,
            follow_redirects=follow_redirects,
            extra_headers=extra_headers,
        )
        raw_html = resp.text
        result = extract_with_trafilatura(raw_html, url)
        result["raw_html"] = raw_html
        return result

    def _parse_dt(self, value: Any) -> datetime | None:
        return parse_metadata_datetime(value)

    def _strip_html(self, html_text: str) -> str:
        return strip_html(html_text)

    def _tag(self, tag: str) -> str:
        return tag_name(tag)
