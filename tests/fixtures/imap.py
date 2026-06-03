"""Fake IMAP fixture for inbox monitor tests."""

from dataclasses import dataclass, field

import pytest


@dataclass
class FakeIMAP:
    """Minimal IMAP double. Populate .messages before test."""

    messages: list[dict[str, str]] = field(default_factory=list)
    selected_folder: str = ""

    async def wait_hello_from_server(self) -> None:
        pass

    async def login(self, user: str, password: str) -> tuple[str, list[bytes]]:
        return "OK", [b"LOGIN completed"]

    async def select(self, folder: str = "INBOX") -> tuple[str, list[bytes]]:
        self.selected_folder = folder
        return "OK", [str(len(self.messages)).encode()]

    async def search(self, *args: object) -> tuple[str, list[bytes]]:
        ids = b" ".join(str(i + 1).encode() for i in range(len(self.messages)))
        return "OK", [ids]

    async def logout(self) -> None:
        pass


@pytest.fixture()
def fake_imap() -> FakeIMAP:
    return FakeIMAP()
