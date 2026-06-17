"""Shared PII redaction for error messages before they are stored or surfaced.

Both engines (and the scheduler) route error text through ``redact_error`` so a
broker email, phone, address, or token can never reach the DB or the dashboard.
"""

from __future__ import annotations

import re

ERROR_MAX_LENGTH = 500

_PII_REDACTION_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"[\w.-]+@[\w.-]+\.\w+"), "[EMAIL]"),
    (re.compile(r"\b\d{3}[-.]?\d{3}[-.]?\d{4}\b"), "[PHONE]"),
    (re.compile(r"\d{3}-\d{2}-\d{4}"), "[SSN]"),
    (re.compile(r"gRecaptchaResponse['\"]?\s*:\s*['\"]?[^\s,}'\"]+"), "[CAPTCHA_TOKEN]"),
    (re.compile(r"api[_-]?key=['\"]?[^\s&'\"]+"), "[API_KEY]"),
    (
        re.compile(
            r"\b\d+\s+\w+\s+(?:St|Street|Ave|Avenue|Rd|Road|Dr|Drive|Blvd|Ln|Lane|Ct|Court)\b",
            re.IGNORECASE,
        ),
        "[ADDRESS]",
    ),
]


def redact_error(msg: str) -> str:
    """Redact PII and truncate an error message for safe storage/display."""
    sanitized = msg
    for pattern, replacement in _PII_REDACTION_PATTERNS:
        sanitized = pattern.sub(replacement, sanitized)
    if len(sanitized) > ERROR_MAX_LENGTH:
        sanitized = sanitized[:ERROR_MAX_LENGTH] + "..."
    return sanitized
