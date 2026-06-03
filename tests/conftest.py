"""Shared pytest fixtures."""
# asyncio_mode = "auto" in pyproject.toml handles async test detection.
# No anyio_backend needed — this project targets asyncio only.

from tests.fixtures.imap import FakeIMAP, fake_imap  # noqa: F401
from tests.fixtures.smtp import FakeSMTP, fake_smtp  # noqa: F401
