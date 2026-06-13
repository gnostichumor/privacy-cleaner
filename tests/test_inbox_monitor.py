"""Tests for IMAP inbox monitor — domain matching + FakeIMAP fetch."""

from __future__ import annotations

import base64
from email.message import EmailMessage

from app.engine.inbox_monitor import (
    _extract_domain_from_email,
    _extract_domain_from_url,
    _match_brokers_by_domain,
)
from tests.fixtures.imap import FakeIMAP, _build_rfc822

# ---------------------------------------------------------------------------
# _extract_domain_from_email
# ---------------------------------------------------------------------------


def test_extract_domain_from_simple_email() -> None:
    assert _extract_domain_from_email("user@example.com") == "example.com"


def test_extract_domain_from_subdomain_email() -> None:
    assert _extract_domain_from_email("privacy@mail.spokeo.com") == "mail.spokeo.com"


def test_extract_domain_from_capitalized_email() -> None:
    assert _extract_domain_from_email("Privacy@Acxiom.COM") == "acxiom.com"


def test_extract_domain_whitespace_trimmed() -> None:
    assert _extract_domain_from_email("  user@example.com  ") == "example.com"


def test_extract_domain_no_at_returns_none() -> None:
    assert _extract_domain_from_email("no-at-sign") is None


def test_extract_domain_empty_string_returns_none() -> None:
    assert _extract_domain_from_email("") is None


def test_extract_domain_at_only_returns_empty() -> None:
    result = _extract_domain_from_email("@")
    assert result is None or result == ""


# ---------------------------------------------------------------------------
# _extract_domain_from_url
# ---------------------------------------------------------------------------


def test_extract_domain_from_https_url() -> None:
    assert _extract_domain_from_url("https://www.spokeo.com/optout") == "www.spokeo.com"


def test_extract_domain_from_url_with_path_and_query() -> None:
    assert (
        _extract_domain_from_url("https://suppression.peopleconnect.us/login?ref=1")
        == "suppression.peopleconnect.us"
    )


def test_extract_domain_empty_url_returns_none() -> None:
    assert _extract_domain_from_url("") is None


def test_extract_domain_no_scheme_url() -> None:
    """urlparse treats 'example.com' as a path, not hostname."""
    result = _extract_domain_from_url("example.com")
    assert result is None


def test_extract_domain_url_with_port() -> None:
    assert _extract_domain_from_url("https://mail.example.com:8080/page") == "mail.example.com"


def test_extract_domain_url_whitespace_trimmed() -> None:
    assert _extract_domain_from_url("  https://example.com/  ") == "example.com"


# ---------------------------------------------------------------------------
# _match_brokers_by_domain
# ---------------------------------------------------------------------------


def _make_broker(name: str, email: str = "", opt_out_url: str = "") -> dict[str, str]:
    return {"name": name, "email": email, "opt_out_url": opt_out_url}


def test_match_by_email_domain() -> None:
    brokers = [
        _make_broker("Acxiom", email="consumeradvo@acxiom.com"),
        _make_broker("Spokeo", email="privacy@spokeo.com"),
    ]
    result = _match_brokers_by_domain("acxiom.com", brokers)
    assert len(result) == 1
    assert result[0]["name"] == "Acxiom"


def test_match_by_opt_out_url_domain() -> None:
    brokers = [
        _make_broker("Acxiom", email="consumeradvo@acxiom.com"),
        _make_broker("Spokeo", email="", opt_out_url="https://www.spokeo.com/optout"),
    ]
    result = _match_brokers_by_domain("www.spokeo.com", brokers)
    assert len(result) == 1
    assert result[0]["name"] == "Spokeo"


def test_match_both_domains() -> None:
    """When sender matches both a broker's email and opt_out_url, only one entry."""
    brokers = [
        _make_broker(
            "TestCo",
            email="privacy@testco.com",
            opt_out_url="https://testco.com/optout",
        ),
    ]
    # Match by email domain
    result = _match_brokers_by_domain("testco.com", brokers)
    assert len(result) == 1
    assert result[0]["name"] == "TestCo"


def test_no_match_returns_empty() -> None:
    brokers = [
        _make_broker("Acxiom", email="consumeradvo@acxiom.com"),
    ]
    result = _match_brokers_by_domain("unknown.com", brokers)
    assert result == []


def test_empty_sender_domain_returns_empty() -> None:
    brokers = [_make_broker("Acxiom", email="consumeradvo@acxiom.com")]
    assert _match_brokers_by_domain("", brokers) == []
    assert _match_brokers_by_domain("  ", brokers) == []


def test_broker_with_no_email_or_url_not_matched() -> None:
    brokers = [
        _make_broker("ManualBroker", email="", opt_out_url=""),
    ]
    result = _match_brokers_by_domain("manual.com", brokers)
    assert result == []


def test_case_insensitive_match() -> None:
    brokers = [
        _make_broker("TestCo", email="PRIVACY@TESTCO.COM"),
    ]
    result = _match_brokers_by_domain("TestCo.com", brokers)
    assert len(result) == 1


# ---------------------------------------------------------------------------
# FakeIMAP fetch — structured messages
# ---------------------------------------------------------------------------


async def test_fake_imap_fetch_structured_message() -> None:
    imap = FakeIMAP(
        messages=[
            {
                "from": "privacy@spokeo.com",
                "subject": "Confirm your opt-out",
                "body": "Click here: https://spokeo.com/confirm/abc123",
            }
        ]
    )
    result, lines = await imap.fetch(b"1", b"(RFC822)")
    assert result == "OK"
    assert len(lines) == 3  # prefix, raw body, closing
    raw = b"".join(lines)
    assert b"privacy@spokeo.com" in raw
    assert b"Confirm your opt-out" in raw
    assert b"https://spokeo.com/confirm/abc123" in raw


async def test_fake_imap_fetch_out_of_range() -> None:
    imap = FakeIMAP(messages=[])
    result, lines = await imap.fetch(b"1", b"(RFC822)")
    assert result == "NO"
    assert b"No such message" in lines[0]


async def test_fake_imap_fetch_multiple_messages() -> None:
    imap = FakeIMAP(
        messages=[
            {"from": "a@a.com", "subject": "First", "body": "one"},
            {"from": "b@b.com", "subject": "Second", "body": "two"},
        ]
    )
    result2, lines2 = await imap.fetch(b"2", b"(RFC822)")
    assert result2 == "OK"
    raw2 = b"".join(lines2)
    assert b"b@b.com" in raw2
    assert b"Second" in raw2


async def test_fake_imap_fetch_header_only() -> None:
    imap = FakeIMAP(
        messages=[
            {
                "from": "privacy@spokeo.com",
                "subject": "Confirm",
                "body": "body text here",
            }
        ]
    )
    result, lines = await imap.fetch(b"1", b"(BODY[HEADER])")
    assert result == "OK"
    raw = b"".join(lines)
    assert b"privacy@spokeo.com" in raw
    assert b"Confirm" in raw
    assert b"body text here" not in raw  # headers only


# ---------------------------------------------------------------------------
# FakeIMAP fetch — raw MIME (multipart, base64)
# ---------------------------------------------------------------------------


def _make_mime_multipart(from_addr: str, subject: str, text_body: str) -> str:
    """Build a multipart/alternative MIME message as a raw string."""
    msg = EmailMessage()
    msg["From"] = from_addr
    msg["To"] = "recipient@example.com"
    msg["Subject"] = subject
    msg["Date"] = "Mon, 01 Jan 2024 00:00:00 +0000"
    msg["Content-Type"] = 'multipart/alternative; boundary="testboundary"'
    plain_part = EmailMessage()
    plain_part.set_content(text_body, subtype="plain")
    msg.attach(plain_part)
    return msg.as_string()


def _make_mime_base64(from_addr: str, subject: str, text_body: str) -> str:
    """Build a base64-encoded plain-text MIME message."""
    msg = EmailMessage()
    msg["From"] = from_addr
    msg["To"] = "recipient@example.com"
    msg["Subject"] = subject
    msg["Date"] = "Mon, 01 Jan 2024 00:00:00 +0000"
    msg["MIME-Version"] = "1.0"
    msg["Content-Type"] = 'text/plain; charset="utf-8"'
    msg["Content-Transfer-Encoding"] = "base64"
    encoded = base64.b64encode(text_body.encode()).decode()
    msg.set_payload(encoded)
    return msg.as_string()


async def test_fake_imap_fetch_raw_multipart() -> None:
    raw_mime = _make_mime_multipart(
        from_addr="privacy@acxiom.com",
        subject="Opt-Out Confirmation",
        text_body="Please click https://acxiom.com/confirm/xyz to confirm.",
    )
    imap = FakeIMAP(messages=[{"raw": raw_mime}])
    result, lines = await imap.fetch(b"1", b"(RFC822)")
    assert result == "OK"
    raw = b"".join(lines)
    assert b"privacy@acxiom.com" in raw
    assert b"Opt-Out Confirmation" in raw
    assert b"https://acxiom.com/confirm/xyz" in raw
    assert b"multipart/alternative" in raw


async def test_fake_imap_fetch_raw_base64() -> None:
    raw_mime = _make_mime_base64(
        from_addr="noreply@peopleconnect.us",
        subject="Suppression Confirmed",
        text_body="Your request has been processed.",
    )
    imap = FakeIMAP(messages=[{"raw": raw_mime}])
    result, lines = await imap.fetch(b"1", b"(RFC822)")
    assert result == "OK"
    raw = b"".join(lines)
    assert b"noreply@peopleconnect.us" in raw
    assert b"Suppression Confirmed" in raw
    assert b"base64" in raw


async def test_fake_imap_search_returns_all_ids() -> None:
    imap = FakeIMAP(
        messages=[
            {"from": "a@a.com", "subject": "S1", "body": "b1"},
            {"from": "b@b.com", "subject": "S2", "body": "b2"},
            {"from": "c@c.com", "subject": "S3", "body": "b3"},
        ]
    )
    result, lines = await imap.search(b"UNSEEN")
    assert result == "OK"
    ids = lines[0].split()
    assert ids == [b"1", b"2", b"3"]


async def test_fake_imap_store_noop() -> None:
    imap = FakeIMAP(messages=[{"from": "a@a.com", "subject": "S1", "body": "b1"}])
    result, lines = await imap.store(b"1", "+FLAGS", b"\\Seen")
    assert result == "OK"


# ---------------------------------------------------------------------------
# _build_rfc822 direct test
# ---------------------------------------------------------------------------


def test_build_rfc822_structured_fields() -> None:
    msg = {"from": "test@example.com", "subject": "Hello", "body": "World"}
    raw = _build_rfc822(msg)
    assert b"From: test@example.com" in raw
    assert b"Subject: Hello" in raw
    assert b"World" in raw
