"""Orchestrates crawl, discovery, extraction, and validation."""

from __future__ import annotations

import json
import logging
from pathlib import Path

import os

from output_schema import UniversityData
from src.crawler import WebCrawler
from src.discoverer import PageDiscoverer
from src.extractor import LLMExtractor
from src.heuristic_extractor import HeuristicExtractor

logger = logging.getLogger(__name__)


class UniversityETLPipeline:
    def __init__(self, api_key: str | None = None, use_llm: bool | None = None) -> None:
        self.crawler = WebCrawler()
        self.discoverer = PageDiscoverer(self.crawler)
        has_key = bool(api_key or os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY"))
        self.use_llm = has_key if use_llm is None else use_llm
        self.llm_extractor = LLMExtractor(api_key=api_key) if self.use_llm else None
        self.heuristic_extractor = HeuristicExtractor()

    def run(self, domain_url: str) -> UniversityData:
        logger.info("Starting pipeline for %s", domain_url)
        discovered = self.discoverer.discover(domain_url)
        if discovered is None:
            raise RuntimeError(f"Failed to discover pages for {domain_url}")

        if self.use_llm and self.llm_extractor:
            logger.info("Extracting with Gemini LLM")
            result = self.llm_extractor.extract(discovered)
        else:
            logger.warning(
                "GEMINI_API_KEY not set; using heuristic fallback extractor"
            )
            result = self.heuristic_extractor.extract(discovered)
        logger.info(
            "Extraction complete: %d tuition items, %d deadlines, %d metadata entries",
            len(result.tuition_breakdown),
            len(result.admission_deadlines),
            len(result.page_metadata),
        )
        return result


def save_result(data: UniversityData, output_path: Path) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    payload = data.model_dump(mode="json")
    output_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    logger.info("Wrote output to %s", output_path)
