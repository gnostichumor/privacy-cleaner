"""Fake IMAP fixture for inbox monitor tests."""

from dataclasses import dataclass, field
from email.message import EmailMessage
from typing import Any

import pytest


@dataclass
class FakeIMAP:
    """Minimal IMAP double. Populate .messages before test.

    Each message dict supports two modes:
    - ``raw``: pre-built RFC822 bytes (for complex MIME like multipart, base64)
    - ``from`` + ``subject`` + ``body``: auto-build minimal plain-text RFC822

    If ``raw`` is present it takes precedence over structured fields.
    """

    messages: list[dict[str, str]] = field(default_factory=list)
    selected_folder: str = ""

    # -- Connection lifecycle -------------------------------------------------

    async def wait_hello_from_server(self) -> None:
        pass

    async def login(self, user: str, password: str) -> tuple[str, list[bytes]]:
        return "OK", [b"LOGIN completed"]

    async def select(self, folder: str = "INBOX") -> tuple[str, list[bytes]]:
        self.selected_folder = folder
        return "OK", [str(len(self.messages)).encode()]

    async def logout(self) -> None:
        pass

    # -- Mailbox operations ---------------------------------------------------

    async def search(self, *args: object) -> tuple[str, list[bytes]]:
        """Return all message sequence numbers as a space-delimited string.

        Query criteria (``UNSEEN``, etc.) are ignored — tests control
        which messages are present in ``.messages``.
        """
        ids = b" ".join(str(i + 1).encode() for i in range(len(self.messages)))
        return "OK", [ids]

    async def fetch(self, message_set: bytes, message_parts: bytes) -> tuple[str, list[bytes]]:
        """Simulate IMAP FETCH command.

        Args:
            message_set: Sequence numbers, e.g. ``b"1"`` or ``b"1:3"``.
            message_parts: IMAP data item, e.g. ``b"(RFC822)"`` or
                ``b"(BODY[HEADER])"``.

        Returns:
            ``(result, lines)`` tuple mimicking aioimaplib ``Response``.
            Lines follow IMAP protocol format:
            ``b"* N FETCH (RFC822 {length}"`` + raw message bytes + ``b")"``.
        """
        seq = _parse_seq_number(message_set)
        if seq < 1 or seq > len(self.messages):
            return "NO", [b"No such message"]

        raw = _get_raw_rfc822(self.messages[seq - 1], message_parts)
        prefix = b"* %d FETCH (%s {%d}" % (seq, message_parts, len(raw))
        return "OK", [prefix, raw, b")"]

    async def store(self, message_set: bytes, command: str, *flags: Any) -> tuple[str, list[bytes]]:
        """Simulate IMAP STORE (used for marking SEEN). No-op."""
        return "OK", [b"STORE completed"]


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _parse_seq_number(message_set: bytes) -> int:
    """Parse a single IMAP sequence number (e.g. ``b"1"`` → 1)."""
    raw = message_set.decode("ascii", errors="replace")
    return int(raw.split(":")[0])


def _build_rfc822(msg: dict[str, str]) -> bytes:
    """Build a minimal RFC 822 message from structured fields."""
    email = EmailMessage()
    email["From"] = msg.get("from", "")
    email["To"] = msg.get("to", "recipient@example.com")
    email["Subject"] = msg.get("subject", "")
    email["Date"] = msg.get("date", "Mon, 01 Jan 2024 00:00:00 +0000")
    email.set_content(msg.get("body", ""))
    return email.as_bytes()


def _get_rfc822_raw(msg: dict[str, str]) -> bytes:
    """Return full RFC822 bytes for a message, preferring pre-built ``raw``."""
    if "raw" in msg:
        raw = msg["raw"]
        return raw.encode() if isinstance(raw, str) else raw
    return _build_rfc822(msg)


def _get_header_only(msg: dict[str, str]) -> bytes:
    """Return only the header portion of a message."""
    full = _get_rfc822_raw(msg)
    # Headers end at the first blank line (double CRLF)
    idx = full.find(b"\r\n\r\n")
    if idx == -1:
        idx = full.find(b"\n\n")
    if idx != -1:
        return full[:idx]
    return full


def _get_raw_rfc822(msg: dict[str, str], message_parts: bytes) -> bytes:
    """Dispatch between full message and header-only based on message_parts."""
    if b"HEADER" in message_parts.upper() and b"BODY" not in message_parts.upper():
        return _get_header_only(msg)
    return _get_rfc822_raw(msg)


# ---------------------------------------------------------------------------
# Pytest fixture
# ---------------------------------------------------------------------------


@pytest.fixture()
def fake_imap() -> FakeIMAP:
    return FakeIMAP()
