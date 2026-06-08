"""HTTP fetch and link extraction utilities."""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional
from urllib.parse import urljoin, urlparse, urlunparse

import requests
from bs4 import BeautifulSoup

from src.config import (
    AUTH_INDICATORS,
    MAX_FETCH_RETRIES,
    REQUEST_TIMEOUT,
    RETRY_BACKOFF_SECONDS,
    RETRYABLE_STATUS_CODES,
    SKIP_EXTENSIONS,
    USER_AGENT,
)

logger = logging.getLogger(__name__)


@dataclass
class FetchedPage:
    url: str
    final_url: str
    status_code: int
    title: str
    text: str
    html: str
    scraped_at: str
    anchor_texts: dict[str, str]


def normalize_url(url: str) -> str:
    parsed = urlparse(url.strip())
    scheme = parsed.scheme or "https"
    netloc = parsed.netloc.lower()
    path = parsed.path.rstrip("/") or "/"
    return urlunparse((scheme, netloc, path, "", "", ""))


def same_domain(base_url: str, candidate_url: str) -> bool:
    base_host = urlparse(base_url).netloc.lower().removeprefix("www.")
    candidate_host = urlparse(candidate_url).netloc.lower().removeprefix("www.")
    return base_host == candidate_host


def is_skippable_url(url: str) -> bool:
    lower = url.lower()
    if any(lower.endswith(ext) for ext in SKIP_EXTENSIONS):
        return True
    if any(indicator in lower for indicator in AUTH_INDICATORS):
        return True
    if lower.startswith(("mailto:", "tel:", "javascript:")):
        return True
    return False


def is_retryable_status(status_code: int) -> bool:
    return status_code in RETRYABLE_STATUS_CODES


def retry_delay(attempt: int) -> int:
    return RETRY_BACKOFF_SECONDS * (2 ** (attempt - 1))


def html_to_text(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript", "svg"]):
        tag.decompose()
    text = soup.get_text(separator="\n", strip=True)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text


def extract_links(html: str, base_url: str) -> dict[str, str]:
    soup = BeautifulSoup(html, "html.parser")
    links: dict[str, str] = {}
    for anchor in soup.find_all("a", href=True):
        href = anchor.get("href", "").strip()
        if not href:
            continue
        absolute = normalize_url(urljoin(base_url, href))
        if not same_domain(base_url, absolute):
            continue
        if is_skippable_url(absolute):
            continue
        label = anchor.get_text(" ", strip=True)
        if absolute not in links or (label and len(label) > len(links[absolute])):
            links[absolute] = label
    return links


class WebCrawler:
    def __init__(self, session: Optional[requests.Session] = None) -> None:
        self.session = session or requests.Session()
        self.session.headers.update({"User-Agent": USER_AGENT})

    def fetch(self, url: str) -> Optional[FetchedPage]:
        response = self._get_with_retries(url)
        if response is None:
            return None

        if response.status_code in (401, 403):
            logger.info("Skipping auth-protected page: %s", url)
            return None

        if response.status_code >= 400:
            logger.warning("Skipping page with HTTP %s: %s", response.status_code, url)
            return None

        content_type = response.headers.get("Content-Type", "")
        if "text/html" not in content_type and "application/xhtml" not in content_type:
            logger.info("Skipping non-HTML content: %s (%s)", url, content_type)
            return None

        html = response.text
        soup = BeautifulSoup(html, "html.parser")
        title_tag = soup.find("title")
        title = title_tag.get_text(strip=True) if title_tag else ""

        if self._looks_like_login_page(title, html):
            logger.info("Skipping login page: %s", url)
            return None

        return FetchedPage(
            url=url,
            final_url=normalize_url(response.url),
            status_code=response.status_code,
            title=title,
            text=html_to_text(html),
            html=html,
            scraped_at=datetime.now(timezone.utc).isoformat(),
            anchor_texts=extract_links(html, response.url),
        )

    def _get_with_retries(self, url: str) -> Optional[requests.Response]:
        last_error: Exception | None = None

        for attempt in range(1, MAX_FETCH_RETRIES + 1):
            try:
                response = self.session.get(
                    url,
                    timeout=REQUEST_TIMEOUT,
                    allow_redirects=True,
                )
                if is_retryable_status(response.status_code):
                    last_error = requests.HTTPError(
                        f"HTTP {response.status_code} for {url}"
                    )
                    if attempt < MAX_FETCH_RETRIES:
                        wait = retry_delay(attempt)
                        logger.warning(
                            "Retryable HTTP %s for %s. Retrying in %ds (attempt %d/%d).",
                            response.status_code,
                            url,
                            wait,
                            attempt,
                            MAX_FETCH_RETRIES,
                        )
                        time.sleep(wait)
                        continue
                    logger.error(
                        "Giving up on %s after %d attempts (HTTP %s).",
                        url,
                        MAX_FETCH_RETRIES,
                        response.status_code,
                    )
                    return None
                return response
            except requests.RequestException as exc:
                last_error = exc
                if attempt < MAX_FETCH_RETRIES:
                    wait = retry_delay(attempt)
                    logger.warning(
                        "Request failed for %s: %s. Retrying in %ds (attempt %d/%d).",
                        url,
                        exc,
                        wait,
                        attempt,
                        MAX_FETCH_RETRIES,
                    )
                    time.sleep(wait)
                    continue
                logger.error(
                    "Giving up on %s after %d attempts: %s",
                    url,
                    MAX_FETCH_RETRIES,
                    exc,
                )

        if last_error:
            logger.debug("Final error for %s: %s", url, last_error)
        return None

    @staticmethod
    def _looks_like_login_page(title: str, html: str) -> bool:
        combined = f"{title} {html[:4000]}".lower()
        login_signals = ("sign in", "log in", "username", "password", "sso")
        return sum(signal in combined for signal in login_signals) >= 2
