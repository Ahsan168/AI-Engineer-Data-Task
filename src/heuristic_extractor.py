"""Rule-based fallback extractor when LLM is unavailable."""

from __future__ import annotations

import re
from typing import Iterable

from output_schema import (
    AdmissionDeadline,
    Contact,
    DeadlineType,
    Location,
    Overview,
    PageMetadata,
    TuitionItem,
    UniversityData,
)
from src.crawler import FetchedPage


PHONE_RE = re.compile(r"(?:\+1[-.\s]?)?\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}")
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
ADDRESS_RE = re.compile(
    r"([A-Za-z .'-]+)\s*,\s*([A-Z]{2})\s*(\d{5}(?:-\d{4})?)",
)
DOLLAR_RE = re.compile(r"\$\s*(\d{1,3}(?:,\d{3})+|\d+)")
DEADLINE_BLOCK_RE = re.compile(
    r"(Early Decision(?:\s+II?)?|Regular Decision|Transfer(?:\s+Admission)?)\s+Deadline"
    r"[\s\S]{0,120}?"
    r"((?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\.?\s+\d{1,2},?\s+\d{4})",
    re.IGNORECASE,
)

FEE_LABELS = (
    ("tuition", "Tuition"),
    ("housing", "Housing"),
    ("meal plan", "Meal Plan"),
    ("meal", "Meal Plan"),
    ("fees", "Fees"),
    ("board", "Board"),
    ("personal expenses", "Personal Expenses"),
    ("transportation", "Transportation"),
    ("health insurance", "Health Insurance"),
    ("books", "Books and Supplies"),
    ("supplies", "Books and Supplies"),
)

MONTH_MAP = {
    "january": "01", "february": "02", "march": "03", "april": "04",
    "may": "05", "june": "06", "july": "07", "august": "08",
    "september": "09", "october": "10", "november": "11", "december": "12",
    "jan": "01", "feb": "02", "mar": "03", "apr": "04",
    "jun": "06", "jul": "07", "aug": "08", "sep": "09", "oct": "10", "nov": "11", "dec": "12",
}


def _first_match(pattern: re.Pattern[str], text: str) -> str | None:
    match = pattern.search(text)
    return match.group(0) if match else None


def _normalize_phone(raw: str) -> str:
    digits = re.sub(r"\D", "", raw)
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    if len(digits) == 10:
        return f"({digits[:3]}) {digits[3:6]}-{digits[6:]}"
    return raw.strip()


def _parse_date(raw: str) -> str:
    raw = raw.strip().rstrip("*")
    slash = re.match(r"(\d{1,2})/(\d{1,2})/(\d{4})", raw)
    if slash:
        month, day, year = slash.groups()
        return f"{year}-{int(month):02d}-{int(day):02d}"

    textual = re.match(
        r"(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
        r"Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\.?"
        r"\s+(\d{1,2}),?\s+(\d{4})",
        raw,
        re.IGNORECASE,
    )
    if textual:
        month_name, day, year = textual.groups()
        month = MONTH_MAP.get(month_name.lower().rstrip("."), "01")
        return f"{year}-{month}-{int(day):02d}"
    return raw


def _deadline_type(raw: str) -> DeadlineType | None:
    lower = raw.lower()
    if "early decision" in lower:
        return DeadlineType.EARLY_DECISION
    if "transfer" in lower and "admission" in lower:
        return DeadlineType.TRANSFER_ADMISSION
    if "regular decision" in lower or "regular admission" in lower:
        return DeadlineType.REGULAR_DECISION
    return None


def _extract_overview(homepage: FetchedPage) -> Overview:
    text = homepage.text
    title = homepage.title
    university_name = title.split("|")[0].strip() if title else None
    if university_name and " - " in university_name:
        university_name = university_name.split(" - ")[0].strip()

    location = None
    address_match = ADDRESS_RE.search(text)
    if address_match:
        city, state, postal = address_match.groups()
        location = Location(city=city.strip(), state=state, postal_code=postal, country="USA")

    phone_raw = _first_match(PHONE_RE, text)
    email_raw = _first_match(EMAIL_RE, text)
    contact = None
    if phone_raw or email_raw:
        contact = Contact(
            phone=_normalize_phone(phone_raw) if phone_raw else None,
            email=email_raw.lower() if email_raw else None,
        )

    return Overview(university_name=university_name, location=location, contact=contact)


def _extract_tuition(pages: Iterable[FetchedPage]) -> list[TuitionItem]:
    items: list[TuitionItem] = []
    seen: set[tuple[str, int]] = set()

    for page in pages:
        lines = [line.strip() for line in page.text.splitlines() if line.strip()]
        for index, line in enumerate(lines):
            lower = line.lower()
            context = " ".join(lines[max(0, index - 1) : index + 2]).lower()
            if "$" not in context:
                continue
            amount_match = DOLLAR_RE.search(context)
            if not amount_match:
                continue
            amount = int(amount_match.group(1).replace(",", ""))
            if amount < 1000:
                continue

            label = None
            for keyword, normalized in FEE_LABELS:
                if keyword in context:
                    label = normalized
                    break
            if not label:
                continue

            key = (label, amount)
            if key in seen:
                continue
            seen.add(key)
            items.append(TuitionItem(fee_type=label, cost=amount, currency="USD"))

    return items[:10]


def _extract_deadlines(pages: Iterable[FetchedPage]) -> list[AdmissionDeadline]:
    deadlines: list[AdmissionDeadline] = []
    seen: set[str] = set()
    date_pattern = re.compile(
        r"((?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
        r"Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
        r"\.?\s+\d{1,2}(?:,?\s+\d{4})?)",
        re.IGNORECASE,
    )

    for page in pages:
        lines = [line.strip() for line in page.text.splitlines() if line.strip()]

        for match in DEADLINE_BLOCK_RE.finditer(page.text):
            dtype = _deadline_type(match.group(1))
            date_value = _parse_date(match.group(2))
            key = f"{dtype}:{date_value}"
            if key in seen:
                continue
            seen.add(key)
            deadlines.append(
                AdmissionDeadline(
                    deadline_type=dtype,
                    deadline_date=date_value,
                    notes=match.group(1).strip(),
                )
            )

        for index, line in enumerate(lines):
            lower = line.lower()
            if not any(
                token in lower
                for token in (
                    "early decision",
                    "regular decision",
                    "transfer admission",
                    "deadline",
                    "application due",
                )
            ):
                continue

            dtype = _deadline_type(line)
            if dtype is None:
                continue

            nearby = "\n".join(lines[max(0, index - 2) : index + 3])
            date_match = date_pattern.search(nearby)
            if not date_match:
                continue

            date_value = _parse_date(date_match.group(1))
            key = f"{dtype}:{date_value}"
            if key in seen:
                continue
            seen.add(key)
            deadlines.append(
                AdmissionDeadline(
                    deadline_type=dtype,
                    deadline_date=date_value,
                    notes=line if "deadline" in lower else None,
                )
            )

        for index, line in enumerate(lines):
            if "application deadline" not in line.lower() and "priority deadline" not in line.lower():
                continue
            dtype = DeadlineType.REGULAR_DECISION
            if "transfer" in line.lower():
                dtype = DeadlineType.TRANSFER_ADMISSION
            elif "early" in line.lower():
                dtype = DeadlineType.EARLY_DECISION

            next_lines = lines[index : index + 4]
            month_day = re.search(
                r"(January|February|March|April|May|June|July|August|September|"
                r"October|November|December)\s+(\d{1,2})(?:,?\s+(\d{4}))?",
                "\n".join(next_lines),
                re.IGNORECASE,
            )
            if not month_day:
                month_day = re.search(
                    r"(JANUARY|FEBRUARY|MARCH|APRIL|MAY|JUNE|JULY|AUGUST|SEPTEMBER|"
                    r"OCTOBER|NOVEMBER|DECEMBER)\s+(\d{1,2})",
                    "\n".join(next_lines),
                )
            if not month_day:
                continue

            month_name, day, year = month_day.group(1), month_day.group(2), month_day.group(3)
            if year:
                date_value = _parse_date(f"{month_name} {day}, {year}")
            else:
                month = MONTH_MAP.get(month_name.lower(), "01")
                date_value = f"{month_name} {day}"

            key = f"{dtype}:{date_value}:{line}"
            if key in seen:
                continue
            seen.add(key)
            deadlines.append(
                AdmissionDeadline(
                    deadline_type=dtype,
                    deadline_date=date_value,
                    notes=line,
                )
            )

    return deadlines


class HeuristicExtractor:
    def extract(self, discovered) -> UniversityData:
        overview = _extract_overview(discovered.homepage)
        tuition = _extract_tuition(discovered.tuition)
        deadlines = _extract_deadlines(discovered.admissions)

        page_metadata = [
            PageMetadata(
                url=page.final_url,
                page_title=page.title,
                scraped_at=page.scraped_at,
                status_code=str(page.status_code),
            )
            for page in discovered.all_pages
        ]

        return UniversityData(
            overview=overview,
            tuition_breakdown=tuition,
            admission_deadlines=deadlines,
            page_metadata=page_metadata,
        )
