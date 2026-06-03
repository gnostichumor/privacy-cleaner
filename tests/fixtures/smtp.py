"""Fake SMTP server fixture for email engine tests."""

from dataclasses import dataclass, field

import pytest


@dataclass
class CapturedEmail:
    sender: str
    recipients: list[str]
    content: str


@dataclass
class FakeSMTP:
    sent: list[CapturedEmail] = field(default_factory=list)

    async def connect(self) -> None:
        pass

    async def login(self, user: str, password: str) -> None:
        pass

    async def sendmail(self, sender: str, recipients: list[str], content: str) -> None:
        self.sent.append(CapturedEmail(sender, recipients, content))

    async def quit(self) -> None:
        pass


@pytest.fixture()
def fake_smtp() -> FakeSMTP:
    return FakeSMTP()
