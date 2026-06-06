"""Fake SMTP server fixture for email engine tests.

Drop-in replacement for aiosmtplib.SMTP used via async context manager.
Captures sent messages for test assertions via the public ``sent`` list.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from email.message import EmailMessage
from typing import Any

import pytest


@dataclass
class CapturedEmail:
    """A single captured email with sender, recipients, subject, and body."""

    sender: str
    recipients: list[str]
    subject: str
    body: str


@dataclass
class FakeSMTP:
    """Async context manager compatible fake for aiosmtplib.SMTP.

    Injects into tests by mocking ``aiosmtplib.SMTP`` to return an instance
    of this class.

    Set ``_fail_with`` to a ``(connect | login | send_message, Exception)``
    tuple before usage to simulate SMTP errors.
    """

    sent: list[CapturedEmail] = field(default_factory=list)
    _fail_with: tuple[str, Exception] | None = None

    hostname: str = ""
    port: int = 587
    username: str = ""
    password: str = ""

    def __init__(
        self,
        hostname: str = "",
        port: int = 587,
        username: str = "",
        password: str = "",
        **kwargs: Any,
    ) -> None:
        self.hostname = hostname
        self.port = port
        self.username = username
        self.password = password
        self.sent = []

    async def __aenter__(self) -> FakeSMTP:
        if self._fail_with and self._fail_with[0] == "connect":
            raise self._fail_with[1]
        if self.username:
            await self.login(self.username, self.password)
        return self

    async def __aexit__(self, *args: object) -> None:
        pass

    async def login(self, username: str, password: str) -> None:
        if self._fail_with and self._fail_with[0] == "login":
            raise self._fail_with[1]

    async def send_message(self, message: EmailMessage) -> tuple[dict[Any, Any], str]:
        if self._fail_with and self._fail_with[0] == "send_message":
            raise self._fail_with[1]

        sender = str(message["From"])
        raw_recipients = message.get_all("To", [])
        recipients = [str(addr) for addr in raw_recipients]
        subject = str(message["Subject"])
        body = ""
        for part in message.walk():
            if part.get_content_type() == "text/plain":
                payload = part.get_payload(decode=True)
                if isinstance(payload, bytes):
                    body = payload.decode("utf-8", errors="replace")
                else:
                    body = str(payload)
                break
        else:
            body = str(message.get_payload())

        self.sent.append(
            CapturedEmail(
                sender=sender,
                recipients=recipients,
                subject=subject,
                body=body,
            )
        )
        return {}, "250 OK"


@pytest.fixture()
def fake_smtp() -> FakeSMTP:
    """Return a fresh FakeSMTP instance for test isolation."""
    return FakeSMTP()
