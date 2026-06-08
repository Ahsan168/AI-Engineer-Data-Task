# University Data ETL Pipeline

An AI-powered ETL pipeline that takes a university domain, automatically discovers Admissions and Tuition/Cost pages (max crawl depth 2), and extracts structured data validated against a Pydantic schema.

## Installation

```bash
python -m venv .venv
.venv\Scripts\activate        # Windows
pip install -r requirements.txt
```

Create a `.env` file with your Gemini API key (recommended for best extraction quality):

```bash
copy .env.example .env
# Edit .env and set GEMINI_API_KEY=your_key_here
```

Get a free API key from [Google AI Studio](https://aistudio.google.com/apikey).

## Run Instructions

Process all three benchmark universities:

```bash
python main.py --all
```

Process a single domain:

```bash
python main.py https://www.bucknell.edu/ -o output/bucknell.json
```

Use rule-based extraction only (no LLM):

```bash
python main.py --all --heuristic-only
```

Enable verbose logging:

```bash
python main.py --all -v
```

Outputs are written as JSON files that pass Pydantic validation:

- `output/` — heuristic (rule-based) extraction (`--heuristic-only`)
- `output2/` — Gemini API extraction (when `GEMINI_API_KEY` is set)

## Overall Approach

The pipeline has three stages:

1. **Crawl & Discover** — Fetch the homepage, follow a focused set of high-signal hub links (up to depth 2), score all collected links by URL path and anchor text, and select the best Admissions and Tuition/Cost pages. No destination URLs are hardcoded.
2. **Extract** — Convert HTML to text and extract structured fields. The primary path uses **Gemini** (`google-genai`) with JSON output mode. A rule-based fallback runs when no API key is configured.
3. **Validate** — Parse and validate all output through the provided `UniversityData` Pydantic schema. Invalid emails are nulled rather than fabricated.

```
Domain URL
    │
    ▼
Homepage fetch (depth 0)
    │
    ▼
Hub crawl (depth 1–2, keyword-scored links only)
    │
    ▼
Page discovery (admissions + tuition scoring)
    │
    ▼
LLM extraction (Gemini) ──or── Heuristic fallback
    │
    ▼
Pydantic validation → JSON output
```

## Key Design Decisions

| Decision | Rationale |
|----------|-----------|
| **Keyword-scored discovery** instead of crawling every link | Real university sites have hundreds of links at depth 2. A focused hub crawl keeps runtime reasonable while still discovering pages without hardcoded URLs. |
| **Gemini for extraction** | Tuition tables, deadline layouts, and contact info vary widely across CMS platforms. An LLM handles unstructured HTML far better than brittle selectors. |
| **Heuristic fallback** | Ensures the pipeline runs offline or without an API key for development and testing. |
| **Pydantic as the contract** | All output is validated before writing. Fields that cannot be confidently extracted are set to `null`. |
| **Auth page filtering** | URLs and page content suggesting login/SSO portals are skipped. HTTP 401/403 responses are ignored. |
| **Static HTML only** | Uses `requests` + BeautifulSoup. JavaScript rendering is optional per requirements and not required for the benchmark sites. |

## Assumptions and Limitations

- **Same-domain links only** — External systems (e.g. `apply.commonapp.org`) are not followed.
- **PDFs are skipped** — PDF extraction is explicitly out of scope.
- **US-centric normalization** — Phone numbers and currency default to US formats when not otherwise specified.
- **Deadline coverage** — Only deadline types in the schema enum (`Early Decision`, `Regular Decision`, `Transfer Admission`) are extracted. Sites using labels like "Early Action" or "Priority Date" may map partially or be omitted.
- **Heuristic mode** — Rule-based extraction is less accurate on complex tuition tables (e.g. may mis-associate fee labels and amounts). Use Gemini for production-quality output.
- **Rate limiting** — No built-in throttling for site crawling; be respectful when running at scale.
- **HTTP retries** — Failed page fetches retry up to 3 times with exponential backoff (2s, 4s, 8s) on connection errors, timeouts, and HTTP 408/429/5xx responses.

## How AI/LLM Components Are Used

The LLM (`gemini-2.0-flash` via `google-genai`) is used in the **extraction** stage only:

- **Input**: Plain text from the homepage, discovered admissions page(s), and tuition page(s), labeled by section.
- **Prompt**: Instructs the model to extract schema fields, return JSON, use `null` for uncertain values, and avoid fabrication.
- **Output**: JSON parsed and validated by Pydantic. Page metadata (URL, title, timestamp, status code) is appended programmatically after extraction.

Discovery and crawling are deterministic (no LLM) for reproducibility and cost control.

## Project Structure

```
├── main.py                 # CLI entry point
├── output_schema.py        # Pydantic models (provided schema)
├── requirements.txt
├── output/                 # Heuristic extraction results
│   ├── bucknell.json
│   ├── udc.json
│   └── salisbury.json
├── output2/                # Gemini API extraction results
└── src/
    ├── crawler.py          # HTTP fetch, HTML parsing, link extraction
    ├── discoverer.py       # Page discovery via keyword scoring
    ├── extractor.py        # Gemini LLM extraction
    ├── heuristic_extractor.py  # Rule-based fallback
    └── pipeline.py         # Orchestration
```

## Example Discovered Pages

| University | Admissions | Tuition/Cost |
|------------|-----------|--------------|
| [Bucknell](https://www.bucknell.edu/) | `/admissions-aid/admissions-dates-deadlines` | `/admissions-aid/tuition-fees-financial-aid` |
| [UDC](https://www.udc.edu/) | `/admissions/admission-deadlines` | `/financial-aid/cost-of-attendance` |
| [Salisbury](https://www.salisbury.edu/) | `/admissions` | `/admissions/financial-aid/cost-of-attendance` |
