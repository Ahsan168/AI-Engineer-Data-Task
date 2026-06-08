"""LLM-based structured data extraction."""

from __future__ import annotations

import json
import logging
import os
import re
import time
from typing import Any

from google import genai
from google.genai import types
from google.genai.errors import ClientError
from pydantic import ValidationError

from output_schema import UniversityData
from src.config import MAX_PAGE_TEXT_CHARS
from src.crawler import FetchedPage

logger = logging.getLogger(__name__)

EXTRACTION_PROMPT = """You are a data extraction assistant for university websites.

Extract structured information ONLY from the provided page content.
Rules:
- Return valid JSON matching the schema below.
- Use null for any field you cannot determine with reasonable confidence.
- Do NOT fabricate or guess missing values.
- Normalize phone numbers to a readable US format when possible.
- Normalize costs to integers (no decimals, no commas in the number value).
- Use "USD" as currency when the site is US-based and currency is not stated.
- For deadline_type use exactly one of: "Early Decision", "Regular Decision", "Transfer Admission", or null.
- For deadline_date use ISO format YYYY-MM-DD when a full date is available; otherwise use the clearest explicit date string from the page.
- Include tuition items only when a numeric cost is explicitly stated.
- Extract overview/contact primarily from homepage content; tuition from tuition pages; deadlines from admissions pages.

Return JSON with this structure:
{
  "overview": {
    "university_name": string | null,
    "location": {
      "city": string | null,
      "state": string | null,
      "country": string | null,
      "postal_code": string | null
    } | null,
    "contact": {
      "phone": string | null,
      "email": string | null
    } | null
  } | null,
  "tuition_breakdown": [
    {
      "fee_type": string | null,
      "cost": integer | null,
      "currency": string | null
    }
  ],
  "admission_deadlines": [
    {
      "deadline_type": "Early Decision" | "Regular Decision" | "Transfer Admission" | null,
      "deadline_date": string | null,
      "notes": string | null
    }
  ]
}
"""


def _truncate(text: str, limit: int = MAX_PAGE_TEXT_CHARS) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + "\n...[truncated]"


def _format_pages(pages: list[FetchedPage], label: str) -> str:
    blocks: list[str] = []
    for page in pages:
        blocks.append(
            f"### {label}: {page.title}\nURL: {page.final_url}\n\n{_truncate(page.text)}"
        )
    return "\n\n".join(blocks)


def _strip_code_fence(text: str) -> str:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    return cleaned.strip()


DEFAULT_MODELS = (
    "gemini-flash-lite-latest",
    "gemini-2.5-flash-lite",
    "gemini-2.0-flash-lite",
    "gemini-2.5-flash",
)
MAX_RETRIES_PER_MODEL = 3


class LLMExtractor:
    def __init__(self, api_key: str | None = None, model: str | None = None) -> None:
        key = api_key or os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
        if not key:
            raise ValueError(
                "Gemini API key required. Set GEMINI_API_KEY or GOOGLE_API_KEY."
            )
        self.client = genai.Client(api_key=key)
        configured = model or os.getenv("GEMINI_MODEL")
        if configured:
            self.models = (configured, *(m for m in DEFAULT_MODELS if m != configured))
        else:
            self.models = DEFAULT_MODELS

    def extract(self, discovered) -> UniversityData:
        content = "\n\n".join(
            [
                _format_pages([discovered.homepage], "Homepage"),
                _format_pages(discovered.admissions, "Admissions"),
                _format_pages(discovered.tuition, "Tuition/Cost"),
            ]
        )

        raw_text = self._generate_with_retries(
            f"{EXTRACTION_PROMPT}\n\nPAGE CONTENT:\n{content}"
        )
        payload = json.loads(_strip_code_fence(raw_text))
        normalized = self._normalize_payload(payload)

        page_metadata = [
            {
                "url": page.final_url,
                "page_title": page.title,
                "scraped_at": page.scraped_at,
                "status_code": str(page.status_code),
            }
            for page in discovered.all_pages
        ]
        normalized["page_metadata"] = page_metadata

        try:
            return UniversityData.model_validate(normalized)
        except ValidationError as exc:
            logger.warning("Validation failed, attempting repair: %s", exc)
            repaired = self._repair_invalid_fields(normalized, exc)
            return UniversityData.model_validate(repaired)

    def _generate_with_retries(self, prompt: str) -> str:
        last_error: ClientError | None = None

        for model in self.models:
            for attempt in range(1, MAX_RETRIES_PER_MODEL + 1):
                try:
                    logger.info("Calling Gemini model: %s (attempt %d)", model, attempt)
                    response = self.client.models.generate_content(
                        model=model,
                        contents=prompt,
                        config=types.GenerateContentConfig(
                            temperature=0.1,
                            response_mime_type="application/json",
                        ),
                    )
                    return response.text or ""
                except ClientError as exc:
                    last_error = exc
                    if exc.code in (404, 503):
                        logger.warning(
                            "Model %s unavailable (%s); trying next model.",
                            model,
                            exc.code,
                        )
                        break
                    if exc.code != 429:
                        raise

                    wait_seconds = self._retry_delay_seconds(exc, attempt)
                    logger.warning(
                        "Gemini rate limit for %s. Retrying in %ds (attempt %d/%d).",
                        model,
                        wait_seconds,
                        attempt,
                        MAX_RETRIES_PER_MODEL,
                    )
                    time.sleep(wait_seconds)

            logger.warning("Model %s exhausted retries; trying next model.", model)

        if last_error:
            raise last_error
        raise RuntimeError("Gemini extraction failed without a response.")

    @staticmethod
    def _retry_delay_seconds(error: ClientError, attempt: int) -> int:
        message = str(error)
        match = re.search(r"retry in (\d+(?:\.\d+)?)s", message, re.IGNORECASE)
        if match:
            return max(5, int(float(match.group(1))) + 1)
        return min(60, 5 * attempt)

    def _normalize_payload(self, payload: dict[str, Any]) -> dict[str, Any]:
        overview = payload.get("overview") or {}
        contact = overview.get("contact") or {}
        if contact.get("email"):
            email = str(contact["email"]).strip()
            if "@" not in email or " " in email:
                contact["email"] = None
            else:
                contact["email"] = email.lower()
        overview["contact"] = contact or None
        payload["overview"] = overview or None

        tuition_items = []
        for item in payload.get("tuition_breakdown") or []:
            cost = item.get("cost")
            if isinstance(cost, str):
                digits = re.sub(r"[^\d]", "", cost)
                item["cost"] = int(digits) if digits else None
            elif isinstance(cost, float):
                item["cost"] = int(cost)
            tuition_items.append(item)
        payload["tuition_breakdown"] = tuition_items

        deadlines = []
        for item in payload.get("admission_deadlines") or []:
            deadline_type = item.get("deadline_type")
            if deadline_type and deadline_type not in {
                "Early Decision",
                "Regular Decision",
                "Transfer Admission",
            }:
                item["deadline_type"] = None
            deadlines.append(item)
        payload["admission_deadlines"] = deadlines
        return payload

    @staticmethod
    def _repair_invalid_fields(payload: dict[str, Any], error: ValidationError) -> dict[str, Any]:
        repaired = json.loads(json.dumps(payload))
        for issue in error.errors():
            if issue["type"] == "value_error" and "email" in str(issue.get("loc", "")):
                overview = repaired.get("overview") or {}
                contact = overview.get("contact") or {}
                contact["email"] = None
                overview["contact"] = contact
                repaired["overview"] = overview
        return repaired
