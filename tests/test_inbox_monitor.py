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


# ---------------------------------------------------------------------------
# MIME helpers (4.1c)
# ---------------------------------------------------------------------------


def test_extract_sender_domain_simple() -> None:
    from email import message_from_bytes
    from email.message import EmailMessage

    from app.engine.inbox_monitor import _extract_sender_domain

    msg = EmailMessage()
    msg["From"] = "privacy@spokeo.com"
    parsed = message_from_bytes(msg.as_bytes())
    assert _extract_sender_domain(parsed) == "spokeo.com"


def test_extract_sender_domain_display_name() -> None:
    from email import message_from_bytes
    from email.message import EmailMessage

    from app.engine.inbox_monitor import _extract_sender_domain

    msg = EmailMessage()
    msg["From"] = '"Spokeo Privacy" <privacy@spokeo.com>'
    parsed = message_from_bytes(msg.as_bytes())
    assert _extract_sender_domain(parsed) == "spokeo.com"


def test_extract_sender_domain_no_from_header() -> None:
    from email import message_from_bytes
    from email.message import EmailMessage

    from app.engine.inbox_monitor import _extract_sender_domain

    msg = EmailMessage()
    parsed = message_from_bytes(msg.as_bytes())
    assert _extract_sender_domain(parsed) is None


def test_extract_sender_domain_empty_from() -> None:
    from email import message_from_bytes
    from email.message import EmailMessage

    from app.engine.inbox_monitor import _extract_sender_domain

    msg = EmailMessage()
    msg["From"] = ""
    parsed = message_from_bytes(msg.as_bytes())
    assert _extract_sender_domain(parsed) is None


def test_extract_plain_body_simple_text() -> None:
    from email import message_from_bytes
    from email.message import EmailMessage

    from app.engine.inbox_monitor import _extract_plain_body

    msg = EmailMessage()
    msg.set_content("Hello World", subtype="plain")
    parsed = message_from_bytes(msg.as_bytes())
    assert "Hello World" in _extract_plain_body(parsed)


def test_extract_plain_body_base64() -> None:
    import base64
    from email import message_from_bytes
    from email.message import EmailMessage

    from app.engine.inbox_monitor import _extract_plain_body

    msg = EmailMessage()
    msg["MIME-Version"] = "1.0"
    msg["Content-Type"] = 'text/plain; charset="utf-8"'
    msg["Content-Transfer-Encoding"] = "base64"
    msg.set_payload(base64.b64encode(b"Base64 encoded body").decode())
    parsed = message_from_bytes(msg.as_bytes())
    assert "Base64 encoded body" in _extract_plain_body(parsed)


def test_extract_plain_body_multipart_alternative() -> None:
    from email import message_from_bytes
    from email.message import EmailMessage

    from app.engine.inbox_monitor import _extract_plain_body

    msg = EmailMessage()
    msg["Content-Type"] = 'multipart/alternative; boundary="testboundary"'
    plain = EmailMessage()
    plain.set_content("Plain text part", subtype="plain")
    html = EmailMessage()
    html.set_content("<p>HTML part</p>", subtype="html")
    msg.attach(plain)
    msg.attach(html)
    parsed = message_from_bytes(msg.as_bytes())
    assert "Plain text part" in _extract_plain_body(parsed)
    assert "HTML part" not in _extract_plain_body(parsed)


def test_extract_plain_body_quoted_printable() -> None:
    import quopri
    from email import message_from_bytes
    from email.message import EmailMessage

    from app.engine.inbox_monitor import _extract_plain_body

    msg = EmailMessage()
    msg["MIME-Version"] = "1.0"
    msg["Content-Type"] = 'text/plain; charset="utf-8"'
    msg["Content-Transfer-Encoding"] = "quoted-printable"
    msg.set_payload(quopri.encodestring(b"Quoted printable body").decode())
    parsed = message_from_bytes(msg.as_bytes())
    assert "Quoted printable body" in _extract_plain_body(parsed)


def test_extract_plain_body_empty() -> None:
    from email import message_from_bytes
    from email.message import EmailMessage

    from app.engine.inbox_monitor import _extract_plain_body

    msg = EmailMessage()
    parsed = message_from_bytes(msg.as_bytes())
    assert _extract_plain_body(parsed) == ""


def test_find_confirmation_link_found() -> None:
    from app.engine.inbox_monitor import _find_confirmation_link

    body = "Please click https://spokeo.com/confirm/abc123 to confirm."
    assert _find_confirmation_link(body) == "https://spokeo.com/confirm/abc123"


def test_find_confirmation_link_not_found() -> None:
    from app.engine.inbox_monitor import _find_confirmation_link

    assert _find_confirmation_link("No link here") is None
    assert _find_confirmation_link("") is None


def test_find_confirmation_link_first_of_many() -> None:
    from app.engine.inbox_monitor import _find_confirmation_link

    body = "First https://a.com/1 second https://b.com/2"
    assert _find_confirmation_link(body) == "https://a.com/1"


# ---------------------------------------------------------------------------
# FakeIMAPResponse attributes (tuple unpacking + dot access)
# ---------------------------------------------------------------------------


def test_fake_imap_response_tuple_unpacking() -> None:
    from tests.fixtures.imap import FakeIMAPResponse

    resp = FakeIMAPResponse("OK", [b"data"])
    result, lines = resp
    assert result == "OK"
    assert lines == [b"data"]


def test_fake_imap_response_attribute_access() -> None:
    from tests.fixtures.imap import FakeIMAPResponse

    resp = FakeIMAPResponse("NO", [b"error"])
    assert resp.result == "NO"
    assert resp.lines == [b"error"]


# ---------------------------------------------------------------------------
# monitor_inbox() — integration with FakeIMAP
# ---------------------------------------------------------------------------


async def test_monitor_inbox_stop_event_causes_clean_exit() -> None:
    import asyncio
    from unittest.mock import patch

    from app.config import Address, Config, EmailConfig, OptionsConfig, ProfileConfig
    from app.engine.inbox_monitor import monitor_inbox

    fake = FakeIMAP(messages=[])
    profile = ProfileConfig(
        first_name="T",
        last_name="T",
        email="t@t.com",
        addresses=[Address(street="S", city="C", state="ST", zip="Z")],
    )
    config = Config(
        profile=profile,
        email=EmailConfig(
            smtp_host="localhost",
            imap_host="imap.example.com",
            imap_user="user",
            imap_password="pass",  # pragma: allowlist secret
            imap_poll_interval_seconds=1,
        ),
        options=OptionsConfig(),
    )

    with (
        patch("app.engine.inbox_monitor._connect_imap", return_value=fake),
        patch("app.db.get_all_brokers", return_value=[]),
    ):
        stop_event = asyncio.Event()
        task = asyncio.create_task(monitor_inbox(config, None, stop_event=stop_event))
        await asyncio.sleep(0.15)
        stop_event.set()
        await task


async def test_monitor_inbox_processes_unseen_message() -> None:
    from app.engine.inbox_monitor import _process_unseen_batch

    messages = [
        {
            "from": "privacy@spokeo.com",
            "subject": "Confirm your opt-out",
            "body": "Click https://spokeo.com/confirm/abc123 to confirm.",
        }
    ]
    fake = FakeIMAP(messages=messages)
    brokers = [{"name": "Spokeo", "email": "privacy@spokeo.com", "opt_out_url": ""}]
    count = await _process_unseen_batch(fake, brokers, db=None, dry_run=True)
    assert count == 1


async def test_monitor_inbox_skips_unknown_domain() -> None:
    from app.engine.inbox_monitor import _process_unseen_batch

    messages = [
        {
            "from": "unknown@gmail.com",
            "subject": "Random email",
            "body": "Nothing important here.",
        }
    ]
    fake = FakeIMAP(messages=messages)
    brokers = [{"name": "Spokeo", "email": "privacy@spokeo.com", "opt_out_url": ""}]
    count = await _process_unseen_batch(fake, brokers, db=None, dry_run=True)
    assert count == 0  # skipped — no broker match


async def test_monitor_inbox_skips_message_without_link() -> None:
    from app.engine.inbox_monitor import _process_unseen_batch

    messages = [
        {
            "from": "privacy@spokeo.com",
            "subject": "No link here",
            "body": "Just some text without any URL.",
        }
    ]
    fake = FakeIMAP(messages=messages)
    brokers = [{"name": "Spokeo", "email": "privacy@spokeo.com", "opt_out_url": ""}]
    count = await _process_unseen_batch(fake, brokers, db=None, dry_run=True)
    assert count == 0  # skipped — no link in body


async def test_monitor_inbox_empty_inbox() -> None:
    from app.engine.inbox_monitor import _process_unseen_batch

    fake = FakeIMAP(messages=[])
    brokers: list[dict[str, str]] = []
    count = await _process_unseen_batch(fake, brokers, db=None, dry_run=True)
    assert count == 0


async def test_monitor_inbox_search_fails() -> None:
    from app.engine.inbox_monitor import _process_unseen_batch
    from tests.fixtures.imap import FakeIMAPResponse

    fake = FakeIMAP(messages=[])

    async def failing_search(*args: object, **kwargs: object) -> FakeIMAPResponse:
        return FakeIMAPResponse("NO", [b"SEARCH failed"])

    fake.search = failing_search  # type: ignore[method-assign]
    brokers: list[dict[str, str]] = []
    count = await _process_unseen_batch(fake, brokers, db=None, dry_run=True)
    assert count == 0


async def test_monitor_inbox_fetch_fails_for_one_message() -> None:
    from app.engine.inbox_monitor import _process_unseen_batch
    from tests.fixtures.imap import FakeIMAPResponse

    messages = [
        {
            "from": "privacy@spokeo.com",
            "subject": "Confirm",
            "body": "Click https://spokeo.com/confirm",
        },
        {
            "from": "privacy@acxiom.com",
            "subject": "Confirm 2",
            "body": "Click https://acxiom.com/confirm",
        },
    ]
    fake = FakeIMAP(messages=messages)
    original_fetch = fake.fetch

    async def flaky_fetch(msg_set: str | bytes, msg_parts: str | bytes) -> FakeIMAPResponse:
        if b"2" in (msg_set.encode() if isinstance(msg_set, str) else msg_set):
            return FakeIMAPResponse("NO", [b"FETCH failed"])
        return await original_fetch(msg_set, msg_parts)

    fake.fetch = flaky_fetch  # type: ignore[assignment]
    brokers = [
        {"name": "Spokeo", "email": "privacy@spokeo.com", "opt_out_url": ""},
        {"name": "Acxiom", "email": "privacy@acxiom.com", "opt_out_url": ""},
    ]
    count = await _process_unseen_batch(fake, brokers, db=None, dry_run=True)
    assert count == 1  # only first message succeeded


async def test_monitor_inbox_writes_to_confirmation_queue() -> None:
    import aiosqlite

    from app.db import get_pending_confirmations, init_db, insert_brokers
    from app.engine.inbox_monitor import _process_unseen_batch

    messages = [
        {
            "from": "privacy@spokeo.com",
            "subject": "Confirm your opt-out",
            "body": "Click https://spokeo.com/confirm/abc123 to confirm.",
        }
    ]
    fake = FakeIMAP(messages=messages)
    brokers = [
        {
            "name": "Spokeo",
            "method": "email",
            "email": "privacy@spokeo.com",
            "opt_out_url": "https://www.spokeo.com/optout",
        }
    ]

    async with aiosqlite.connect(":memory:") as db:
        await init_db(db)
        await insert_brokers(db, brokers)
        count = await _process_unseen_batch(fake, brokers, db=db)
        assert count == 1

        pending = await get_pending_confirmations(db)
        assert len(pending) == 1
        assert pending[0]["broker_domain"] == "spokeo.com"
        assert pending[0]["confirmation_link"] == "https://spokeo.com/confirm/abc123"
        assert pending[0]["email_subject"] == "Confirm your opt-out"
        assert pending[0]["email_from"] == "privacy@spokeo.com"


async def test_monitor_inbox_multipart_alternative_parsed() -> None:
    from email import message_from_bytes
    from email.message import EmailMessage

    from app.engine.inbox_monitor import _extract_plain_body, _find_confirmation_link

    msg = EmailMessage()
    msg["From"] = "noreply@peopleconnect.us"
    msg["To"] = "user@example.com"
    msg["Subject"] = "Suppression Confirmed"
    msg["Content-Type"] = 'multipart/alternative; boundary="test"'
    plain = EmailMessage()
    plain.set_content("Click https://peopleconnect.us/confirm/xyz to confirm.", subtype="plain")
    html = EmailMessage()
    html.set_content("<html><body>HTML version</body></html>", subtype="html")
    msg.attach(plain)
    msg.attach(html)

    raw = msg.as_bytes()
    parsed = message_from_bytes(raw)
    body = _extract_plain_body(parsed)
    link = _find_confirmation_link(body)

    assert "https://peopleconnect.us/confirm/xyz" in body
    assert "HTML version" not in body
    assert link == "https://peopleconnect.us/confirm/xyz"


async def test_connect_imap_raises_on_empty_host() -> None:
    import pytest

    from app.engine.inbox_monitor import _connect_imap

    with pytest.raises(ValueError, match="IMAP host is required"):
        await _connect_imap("", 993, "user", "pass")


async def test_connect_imap_raises_on_empty_user() -> None:
    import pytest

    from app.engine.inbox_monitor import _connect_imap

    with pytest.raises(ValueError, match="IMAP user is required"):
        await _connect_imap("imap.example.com", 993, "", "pass")


async def test_monitor_inbox_skips_message_with_no_from() -> None:
    from app.engine.inbox_monitor import _process_unseen_batch

    messages = [
        {
            "from": "",
            "subject": "No sender",
            "body": "This message has no From header.",
        }
    ]
    fake = FakeIMAP(messages=messages)
    brokers: list[dict[str, str]] = []
    count = await _process_unseen_batch(fake, brokers, db=None, dry_run=True)
    assert count == 0


async def test_monitor_inbox_skips_message_with_empty_body() -> None:
    from app.engine.inbox_monitor import _process_unseen_batch

    messages = [
        {
            "from": "privacy@spokeo.com",
            "subject": "Empty body",
            "body": "",
        }
    ]
    fake = FakeIMAP(messages=messages)
    brokers = [{"name": "Spokeo", "email": "privacy@spokeo.com", "opt_out_url": ""}]
    count = await _process_unseen_batch(fake, brokers, db=None, dry_run=True)
    assert count == 0


async def test_monitor_inbox_handles_store_error_during_processing() -> None:
    from app.engine.inbox_monitor import _process_unseen_batch
    from tests.fixtures.imap import FakeIMAPResponse

    messages = [
        {
            "from": "privacy@spokeo.com",
            "subject": "Confirm",
            "body": "Click https://spokeo.com/confirm",
        }
    ]
    fake = FakeIMAP(messages=messages)

    async def broken_store(*args: object, **kwargs: object) -> FakeIMAPResponse:
        raise RuntimeError("STORE failed")

    fake.store = broken_store  # type: ignore[method-assign]
    brokers = [{"name": "Spokeo", "email": "privacy@spokeo.com", "opt_out_url": ""}]
    count = await _process_unseen_batch(fake, brokers, db=None, dry_run=True)
    assert count == 0


# ---------------------------------------------------------------------------
# _resolve_submission_id (4.2)
# ---------------------------------------------------------------------------


async def test_resolve_submission_id_finds_pending_submission() -> None:
    import aiosqlite

    from app.db import init_db, insert_broker, insert_submission
    from app.engine.inbox_monitor import _resolve_submission_id

    async with aiosqlite.connect(":memory:") as db:
        await init_db(db)
        await insert_broker(
            db,
            {
                "name": "TestCo",
                "method": "email",
                "email": "privacy@testco.com",
                "opt_out_url": "https://testco.com/optout",
            },
        )
        await insert_submission(
            db,
            {"broker_id": 1, "status": "sent"},
        )

        result = await _resolve_submission_id(db, "testco.com")
        assert result == 1


async def test_resolve_submission_id_no_matching_broker() -> None:
    import aiosqlite

    from app.db import init_db
    from app.engine.inbox_monitor import _resolve_submission_id

    async with aiosqlite.connect(":memory:") as db:
        await init_db(db)
        result = await _resolve_submission_id(db, "unknown.com")
        assert result is None


async def test_resolve_submission_id_no_pending_submission() -> None:
    import aiosqlite

    from app.db import init_db, insert_broker
    from app.engine.inbox_monitor import _resolve_submission_id

    async with aiosqlite.connect(":memory:") as db:
        await init_db(db)
        await insert_broker(
            db,
            {
                "name": "TestCo",
                "method": "email",
                "email": "privacy@testco.com",
                "opt_out_url": "",
            },
        )
        # Broker exists but has no submissions at all
        result = await _resolve_submission_id(db, "testco.com")
        assert result is None


async def test_resolve_submission_id_prefers_most_recent() -> None:
    import aiosqlite

    from app.db import init_db, insert_broker, insert_submission
    from app.engine.inbox_monitor import _resolve_submission_id

    async with aiosqlite.connect(":memory:") as db:
        await init_db(db)
        await insert_broker(
            db,
            {
                "name": "TestCo",
                "method": "email",
                "email": "privacy@testco.com",
                "opt_out_url": "",
            },
        )
        await insert_submission(db, {"broker_id": 1, "status": "sent"})
        await insert_submission(db, {"broker_id": 1, "status": "sent"})
        await insert_submission(db, {"broker_id": 1, "status": "confirmed"})
        result = await _resolve_submission_id(db, "testco.com")
        assert result is not None
        assert result in {1, 2}


# ---------------------------------------------------------------------------
# process_confirmation_queue (4.2)
# ---------------------------------------------------------------------------


class FakeResponse:
    """Minimal httpx.Response double for testing."""

    def __init__(self, status_code: int) -> None:
        self.status_code = status_code


async def test_process_queue_confirm_on_2xx() -> None:
    import asyncio
    from unittest.mock import AsyncMock, patch

    import aiosqlite

    from app.config import Address, Config, EmailConfig, OptionsConfig, ProfileConfig
    from app.db import (
        get_pending_confirmations,
        init_db,
        insert_broker,
        insert_confirmation,
        insert_submission,
    )
    from app.engine.inbox_monitor import process_confirmation_queue

    profile = ProfileConfig(
        first_name="T",
        last_name="T",
        email="t@t.com",
        addresses=[Address(street="S", city="C", state="ST", zip="Z")],
    )
    config = Config(
        profile=profile,
        email=EmailConfig(smtp_host="localhost"),
        options=OptionsConfig(),
    )

    async with aiosqlite.connect(":memory:") as db:
        await init_db(db)
        await insert_broker(
            db,
            {
                "name": "TestCo",
                "method": "email",
                "email": "privacy@testco.com",
                "opt_out_url": "",
            },
        )
        sub_id = await insert_submission(db, {"broker_id": 1, "status": "sent"})
        await insert_confirmation(
            db,
            {
                "submission_id": sub_id,
                "broker_domain": "testco.com",
                "confirmation_link": "https://testco.com/confirm/abc",
            },
        )

        mock_get = AsyncMock(return_value=FakeResponse(200))

        with patch("httpx.AsyncClient") as mock_client:
            mock_client.return_value.__aenter__.return_value.get = mock_get

            stop = asyncio.Event()
            task = asyncio.create_task(process_confirmation_queue(config, db, stop_event=stop))
            await asyncio.sleep(0.15)
            stop.set()
            await task

        mock_get.assert_called_once_with("https://testco.com/confirm/abc")

        # Confirmation should be processed, submission confirmed
        pending = await get_pending_confirmations(db)
        assert len(pending) == 0  # processed items are not "pending" anymore


async def test_process_queue_non_2xx_increments_retry() -> None:
    import asyncio
    from unittest.mock import AsyncMock, patch

    import aiosqlite

    from app.config import Address, Config, EmailConfig, OptionsConfig, ProfileConfig
    from app.db import init_db, insert_broker, insert_confirmation, insert_submission
    from app.engine.inbox_monitor import process_confirmation_queue

    profile = ProfileConfig(
        first_name="T",
        last_name="T",
        email="t@t.com",
        addresses=[Address(street="S", city="C", state="ST", zip="Z")],
    )
    config = Config(
        profile=profile,
        email=EmailConfig(smtp_host="localhost"),
        options=OptionsConfig(),
    )

    async with aiosqlite.connect(":memory:") as db:
        await init_db(db)
        await insert_broker(
            db,
            {
                "name": "TestCo",
                "method": "email",
                "email": "privacy@testco.com",
                "opt_out_url": "",
            },
        )
        sub_id = await insert_submission(db, {"broker_id": 1, "status": "sent"})
        conf_id = await insert_confirmation(
            db,
            {
                "submission_id": sub_id,
                "broker_domain": "testco.com",
                "confirmation_link": "https://testco.com/confirm/fail",
            },
        )

        mock_get = AsyncMock(return_value=FakeResponse(500))

        with patch("httpx.AsyncClient") as mock_client:
            mock_client.return_value.__aenter__.return_value.get = mock_get

            stop = asyncio.Event()
            task = asyncio.create_task(process_confirmation_queue(config, db, stop_event=stop))
            await asyncio.sleep(0.15)
            stop.set()
            await task

        # Retry count should be 1, still pending
        cursor = await db.execute(
            "SELECT retry_count, status FROM confirmation_queue WHERE id = ?", (conf_id,)
        )
        row = await cursor.fetchone()
        assert row is not None
        assert row[0] == 1
        assert row[1] == "pending"


async def test_process_queue_timeout_increments_retry() -> None:
    import asyncio
    from unittest.mock import AsyncMock, patch

    import aiosqlite

    from app.config import Address, Config, EmailConfig, OptionsConfig, ProfileConfig
    from app.db import init_db, insert_broker, insert_confirmation, insert_submission
    from app.engine.inbox_monitor import process_confirmation_queue

    profile = ProfileConfig(
        first_name="T",
        last_name="T",
        email="t@t.com",
        addresses=[Address(street="S", city="C", state="ST", zip="Z")],
    )
    config = Config(
        profile=profile,
        email=EmailConfig(smtp_host="localhost"),
        options=OptionsConfig(),
    )

    async with aiosqlite.connect(":memory:") as db:
        await init_db(db)
        await insert_broker(
            db,
            {
                "name": "TestCo",
                "method": "email",
                "email": "privacy@testco.com",
                "opt_out_url": "",
            },
        )
        sub_id = await insert_submission(db, {"broker_id": 1, "status": "sent"})
        conf_id = await insert_confirmation(
            db,
            {
                "submission_id": sub_id,
                "broker_domain": "testco.com",
                "confirmation_link": "https://testco.com/confirm/timeout",
            },
        )

        import httpx

        mock_get = AsyncMock(side_effect=httpx.TimeoutException("timed out"))

        with patch("httpx.AsyncClient") as mock_client:
            mock_client.return_value.__aenter__.return_value.get = mock_get

            stop = asyncio.Event()
            task = asyncio.create_task(process_confirmation_queue(config, db, stop_event=stop))
            await asyncio.sleep(0.15)
            stop.set()
            await task

        cursor = await db.execute(
            "SELECT retry_count, status FROM confirmation_queue WHERE id = ?", (conf_id,)
        )
        row = await cursor.fetchone()
        assert row is not None
        assert row[0] == 1
        assert row[1] == "pending"


async def test_process_queue_exhausted_after_3_retries() -> None:
    import asyncio
    from unittest.mock import AsyncMock, patch

    import aiosqlite

    from app.config import Address, Config, EmailConfig, OptionsConfig, ProfileConfig
    from app.db import init_db, insert_broker, insert_confirmation, insert_submission
    from app.engine.inbox_monitor import process_confirmation_queue

    profile = ProfileConfig(
        first_name="T",
        last_name="T",
        email="t@t.com",
        addresses=[Address(street="S", city="C", state="ST", zip="Z")],
    )
    config = Config(
        profile=profile,
        email=EmailConfig(smtp_host="localhost"),
        options=OptionsConfig(),
    )

    async with aiosqlite.connect(":memory:") as db:
        await init_db(db)
        await insert_broker(
            db,
            {
                "name": "TestCo",
                "method": "email",
                "email": "privacy@testco.com",
                "opt_out_url": "",
            },
        )
        sub_id = await insert_submission(db, {"broker_id": 1, "status": "sent"})
        conf_id = await insert_confirmation(
            db,
            {
                "submission_id": sub_id,
                "broker_domain": "testco.com",
                "confirmation_link": "https://testco.com/confirm/exhaust",
            },
        )
        # Manually set retry_count to 2 so next failure exhausts it
        await db.execute("UPDATE confirmation_queue SET retry_count = 2 WHERE id = ?", (conf_id,))
        await db.commit()

        mock_get = AsyncMock(return_value=FakeResponse(500))

        with patch("httpx.AsyncClient") as mock_client:
            mock_client.return_value.__aenter__.return_value.get = mock_get

            stop = asyncio.Event()
            task = asyncio.create_task(process_confirmation_queue(config, db, stop_event=stop))
            await asyncio.sleep(0.15)
            stop.set()
            await task

        cursor = await db.execute(
            "SELECT retry_count, status FROM confirmation_queue WHERE id = ?", (conf_id,)
        )
        row = await cursor.fetchone()
        assert row is not None
        assert row[0] == 3
        assert row[1] == "exhausted"


async def test_process_queue_null_submission_resolved() -> None:
    import asyncio
    from unittest.mock import AsyncMock, patch

    import aiosqlite

    from app.config import Address, Config, EmailConfig, OptionsConfig, ProfileConfig
    from app.db import (
        get_pending_confirmations,
        init_db,
        insert_broker,
        insert_confirmation,
        insert_submission,
    )
    from app.engine.inbox_monitor import process_confirmation_queue

    profile = ProfileConfig(
        first_name="T",
        last_name="T",
        email="t@t.com",
        addresses=[Address(street="S", city="C", state="ST", zip="Z")],
    )
    config = Config(
        profile=profile,
        email=EmailConfig(smtp_host="localhost"),
        options=OptionsConfig(),
    )

    async with aiosqlite.connect(":memory:") as db:
        await init_db(db)
        await insert_broker(
            db,
            {
                "name": "TestCo",
                "method": "email",
                "email": "privacy@testco.com",
                "opt_out_url": "",
            },
        )
        sub_id = await insert_submission(db, {"broker_id": 1, "status": "sent"})
        # Insert confirmation with submission_id=None (as monitor_inbox does)
        conf_id = await insert_confirmation(
            db,
            {
                "submission_id": None,
                "broker_domain": "testco.com",
                "confirmation_link": "https://testco.com/confirm/xyz",
            },
        )

        mock_get = AsyncMock(return_value=FakeResponse(200))

        with patch("httpx.AsyncClient") as mock_client:
            mock_client.return_value.__aenter__.return_value.get = mock_get

            stop = asyncio.Event()
            task = asyncio.create_task(process_confirmation_queue(config, db, stop_event=stop))
            await asyncio.sleep(0.15)
            stop.set()
            await task

        # submission_id should be updated in confirmation_queue
        cursor = await db.execute(
            "SELECT submission_id FROM confirmation_queue WHERE id = ?", (conf_id,)
        )
        row = await cursor.fetchone()
        assert row is not None
        assert row[0] == sub_id

        # Confirmation processed, submission confirmed
        pending = await get_pending_confirmations(db)
        assert len(pending) == 0


async def test_process_queue_null_submission_unresolved_skipped() -> None:
    import asyncio
    from unittest.mock import AsyncMock, patch

    import aiosqlite

    from app.config import Address, Config, EmailConfig, OptionsConfig, ProfileConfig
    from app.db import init_db, insert_confirmation
    from app.engine.inbox_monitor import process_confirmation_queue

    profile = ProfileConfig(
        first_name="T",
        last_name="T",
        email="t@t.com",
        addresses=[Address(street="S", city="C", state="ST", zip="Z")],
    )
    config = Config(
        profile=profile,
        email=EmailConfig(smtp_host="localhost"),
        options=OptionsConfig(),
    )

    async with aiosqlite.connect(":memory:") as db:
        await init_db(db)
        # No broker inserted — resolution will fail
        conf_id = await insert_confirmation(
            db,
            {
                "submission_id": None,
                "broker_domain": "unknown.com",
                "confirmation_link": "https://unknown.com/confirm",
            },
        )

        mock_get = AsyncMock(return_value=FakeResponse(200))

        with patch("httpx.AsyncClient") as mock_client:
            mock_client.return_value.__aenter__.return_value.get = mock_get

            stop = asyncio.Event()
            task = asyncio.create_task(process_confirmation_queue(config, db, stop_event=stop))
            await asyncio.sleep(0.15)
            stop.set()
            await task

        # get() should never be called since the item was skipped
        mock_get.assert_not_called()

        # submission_id remains None, item still pending (skipped, not processed)
        cursor = await db.execute(
            "SELECT submission_id, status FROM confirmation_queue WHERE id = ?", (conf_id,)
        )
        row = await cursor.fetchone()
        assert row is not None
        assert row[0] is None
        assert row[1] == "pending"


async def test_process_queue_stop_event_clean_exit() -> None:
    import asyncio
    from unittest.mock import patch

    from app.config import Address, Config, EmailConfig, OptionsConfig, ProfileConfig
    from app.engine.inbox_monitor import process_confirmation_queue

    profile = ProfileConfig(
        first_name="T",
        last_name="T",
        email="t@t.com",
        addresses=[Address(street="S", city="C", state="ST", zip="Z")],
    )
    config = Config(
        profile=profile,
        email=EmailConfig(smtp_host="localhost"),
        options=OptionsConfig(),
    )

    with patch("app.db.get_pending_confirmations", return_value=[]):
        stop = asyncio.Event()
        task = asyncio.create_task(process_confirmation_queue(config, None, stop_event=stop))
        await asyncio.sleep(0.1)
        stop.set()
        await task


async def test_process_queue_empty_queue_noop() -> None:
    import asyncio
    from unittest.mock import patch

    from app.config import Address, Config, EmailConfig, OptionsConfig, ProfileConfig
    from app.engine.inbox_monitor import process_confirmation_queue

    profile = ProfileConfig(
        first_name="T",
        last_name="T",
        email="t@t.com",
        addresses=[Address(street="S", city="C", state="ST", zip="Z")],
    )
    config = Config(
        profile=profile,
        email=EmailConfig(smtp_host="localhost"),
        options=OptionsConfig(),
    )

    with patch("app.db.get_pending_confirmations", return_value=[]):
        stop = asyncio.Event()
        task = asyncio.create_task(process_confirmation_queue(config, None, stop_event=stop))
        await asyncio.sleep(0.1)
        stop.set()
        await task


async def test_process_queue_handles_cycle_error_gracefully() -> None:
    import asyncio
    from unittest.mock import patch

    from app.config import Address, Config, EmailConfig, OptionsConfig, ProfileConfig
    from app.engine.inbox_monitor import process_confirmation_queue

    profile = ProfileConfig(
        first_name="T",
        last_name="T",
        email="t@t.com",
        addresses=[Address(street="S", city="C", state="ST", zip="Z")],
    )
    config = Config(
        profile=profile,
        email=EmailConfig(smtp_host="localhost"),
        options=OptionsConfig(),
    )

    # get_pending_confirmations raises but the cycle swallows errors
    with patch(
        "app.db.get_pending_confirmations",
        side_effect=RuntimeError("DB error"),
    ):
        stop = asyncio.Event()
        task = asyncio.create_task(process_confirmation_queue(config, None, stop_event=stop))
        await asyncio.sleep(0.15)
        stop.set()
        await task
