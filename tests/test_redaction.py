"""Tests for app.redaction — shared PII redaction for stored/surfaced errors."""

from __future__ import annotations

from app.redaction import ERROR_MAX_LENGTH, redact_error


def test_redacts_email() -> None:
    assert redact_error("failed for jane.doe@example.com") == "failed for [EMAIL]"


def test_redacts_phone() -> None:
    assert "[PHONE]" in redact_error("call 415-555-1234")


def test_redacts_ssn() -> None:
    assert "[SSN]" in redact_error("ssn 123-45-6789")


def test_redacts_street_address() -> None:
    assert "[ADDRESS]" in redact_error("at 123 Main Street, Oakland")


def test_truncates_long_messages() -> None:
    out = redact_error("x" * (ERROR_MAX_LENGTH + 100))
    assert len(out) == ERROR_MAX_LENGTH + 3  # "..." suffix
    assert out.endswith("...")


def test_passes_clean_message_through() -> None:
    assert redact_error("connection refused") == "connection refused"
