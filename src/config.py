MAX_CRAWL_DEPTH = 2
REQUEST_TIMEOUT = 15
MAX_FETCH_RETRIES = 3
RETRY_BACKOFF_SECONDS = 2
RETRYABLE_STATUS_CODES = frozenset({408, 429, 500, 502, 503, 504})
MAX_PAGE_TEXT_CHARS = 12_000
USER_AGENT = (
    "Mozilla/5.0 (compatible; UniversityETL/1.0; +https://github.com/university-etl)"
)

ADMISSIONS_KEYWORDS = (
    "admission",
    "admissions",
    "apply",
    "application",
    "deadline",
    "enroll",
    "enrollment",
    "undergraduate-admission",
    "graduate-admission",
)

TUITION_KEYWORDS = (
    "tuition",
    "fees",
    "cost",
    "financial-aid",
    "financial aid",
    "price",
    "attendance",
    "billing",
)

AUTH_INDICATORS = (
    "login",
    "sign-in",
    "signin",
    "sign_in",
    "sso",
    "auth",
    "myportal",
    "my.",
    "portal",
)

SKIP_EXTENSIONS = (".pdf", ".doc", ".docx", ".xls", ".xlsx", ".zip", ".jpg", ".png", ".gif")
