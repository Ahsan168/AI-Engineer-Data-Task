"""Tests for HTTP retry helpers."""

from src.crawler import is_retryable_status, retry_delay


def test_retryable_status_codes():
    assert is_retryable_status(503) is True
    assert is_retryable_status(429) is True
    assert is_retryable_status(404) is False
    assert is_retryable_status(403) is False


def test_exponential_backoff():
    assert retry_delay(1) == 2
    assert retry_delay(2) == 4
    assert retry_delay(3) == 8
