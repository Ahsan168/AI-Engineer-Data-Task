"""Discover admissions and tuition pages from crawled site links."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Iterable

from src.config import ADMISSIONS_KEYWORDS, MAX_CRAWL_DEPTH, TUITION_KEYWORDS
from src.crawler import FetchedPage, WebCrawler, normalize_url

logger = logging.getLogger(__name__)

MAX_HUB_PAGES = 10


@dataclass
class DiscoveredPages:
    homepage: FetchedPage
    admissions: list[FetchedPage]
    tuition: list[FetchedPage]
    all_pages: list[FetchedPage]


def _keyword_score(text: str, keywords: Iterable[str]) -> float:
    lower = text.lower()
    score = 0.0
    for keyword in keywords:
        if keyword in lower:
            score += 2.0 if " " in keyword else 1.5
    return score


def score_link(url: str, anchor_text: str, category: str) -> float:
    from urllib.parse import urlparse

    path = urlparse(url).path.lower()
    combined = f"{path} {anchor_text.lower()}"
    keywords = ADMISSIONS_KEYWORDS if category == "admissions" else TUITION_KEYWORDS

    score = _keyword_score(combined, keywords)

    if category == "admissions":
        if any(word in combined for word in ("tuition", "fees", "financial")):
            score -= 2.0
        if "blog" in path:
            score -= 6.0
        if path.rstrip("/").endswith("/admissions") or path.endswith("/admissions/"):
            score += 2.5
        if "admission" in path or "apply" in path:
            score += 2.0
        if "deadline" in combined or "dates-deadline" in path:
            score += 5.0
        if "deadline" in anchor_text.lower():
            score += 4.0
    else:
        if any(word in combined for word in ("admission", "apply")):
            score -= 2.0
        if any(word in path for word in ("tuition", "fees", "cost")):
            score += 2.0
        if "financial-aid" in path or "financial aid" in combined:
            score += 1.0

    score -= path.count("/") * 0.1
    return score


def _hub_score(url: str, anchor_text: str) -> float:
    combined = f"{url} {anchor_text}".lower()
    score = 0.0
    for keyword in (*ADMISSIONS_KEYWORDS, *TUITION_KEYWORDS):
        if keyword in combined:
            score += 1.0
    if any(word in combined for word in ("academics", "admissions", "aid", "cost")):
        score += 0.5
    return score


class PageDiscoverer:
    def __init__(self, crawler: WebCrawler, max_depth: int = MAX_CRAWL_DEPTH) -> None:
        self.crawler = crawler
        self.max_depth = max_depth

    def discover(self, domain_url: str) -> DiscoveredPages | None:
        start_url = normalize_url(domain_url)
        homepage = self.crawler.fetch(start_url)
        if homepage is None:
            logger.error("Could not fetch homepage: %s", start_url)
            return None

        fetched_pages: dict[str, FetchedPage] = {homepage.final_url: homepage}
        candidate_links: dict[str, str] = dict(homepage.anchor_texts)

        if self.max_depth >= 2:
            hub_candidates = sorted(
                (
                    (_hub_score(url, anchor), url)
                    for url, anchor in homepage.anchor_texts.items()
                    if url not in fetched_pages
                ),
                reverse=True,
            )
            for _, hub_url in hub_candidates[:MAX_HUB_PAGES]:
                page = self.crawler.fetch(hub_url)
                if page is None:
                    continue
                fetched_pages[page.final_url] = page
                candidate_links.update(page.anchor_texts)

        admissions_urls = self._select_top_links(candidate_links, "admissions", limit=2)
        tuition_urls = self._select_top_links(candidate_links, "tuition", limit=2)

        admissions_pages = self._ensure_fetched(admissions_urls, fetched_pages)
        tuition_pages = self._ensure_fetched(tuition_urls, fetched_pages)

        used_urls = {homepage.final_url}
        used_urls.update(page.final_url for page in admissions_pages)
        used_urls.update(page.final_url for page in tuition_pages)

        logger.info(
            "Discovered admissions: %s | tuition: %s",
            [p.final_url for p in admissions_pages],
            [p.final_url for p in tuition_pages],
        )

        return DiscoveredPages(
            homepage=homepage,
            admissions=admissions_pages,
            tuition=tuition_pages,
            all_pages=[fetched_pages[u] for u in used_urls if u in fetched_pages],
        )

    def _ensure_fetched(
        self,
        urls: list[str],
        fetched_pages: dict[str, FetchedPage],
    ) -> list[FetchedPage]:
        pages: list[FetchedPage] = []
        for url in urls:
            if url in fetched_pages:
                pages.append(fetched_pages[url])
                continue
            page = self.crawler.fetch(url)
            if page:
                fetched_pages[page.final_url] = page
                pages.append(page)
        return pages

    def _select_top_links(
        self,
        links: dict[str, str],
        category: str,
        limit: int,
    ) -> list[str]:
        scored = [
            (score_link(url, anchor, category), url)
            for url, anchor in links.items()
        ]
        scored.sort(key=lambda item: item[0], reverse=True)

        if category == "admissions":
            deadline_first = [
                url
                for url, anchor in links.items()
                if "deadline" in url.lower() or "deadline" in anchor.lower()
            ]
            if deadline_first:
                selected = deadline_first[:limit]
                if len(selected) < limit:
                    for score, url in scored:
                        if url not in selected and score >= 1.5:
                            selected.append(url)
                        if len(selected) >= limit:
                            break
                return selected

        selected: list[str] = []
        for score, url in scored:
            if score < 1.5:
                continue
            if url not in selected:
                selected.append(url)
            if len(selected) >= limit:
                break
        return selected
