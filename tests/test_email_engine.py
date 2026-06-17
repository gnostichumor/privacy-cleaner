"""Tests for app/engine/email_engine.py — SMTP sender and batch runner."""

from __future__ import annotations

from unittest.mock import patch

import aiosqlite
import pytest
from pydantic import SecretStr

from app.config import Address, EmailConfig, ProfileConfig
from app.db import get_latest_submission, init_db, insert_broker
from app.engine.email_engine import send_batch, send_optout_email
from tests.fixtures.smtp import FakeSMTP

# ---------------------------------------------------------------------------
# Test data
# ---------------------------------------------------------------------------

PROFILE = ProfileConfig(
    first_name="Jane",
    last_name="Doe",
    email="jane.doe@example.com",
    phone="555-0100",
    addresses=[Address(street="123 Main St", city="SF", state="CA", zip="94102")],
)

SMTP_CONFIG = EmailConfig(
    smtp_host="smtp.example.com",
    smtp_port=587,
    smtp_user="user@example.com",
    smtp_password=SecretStr("testpass"),  # pragma: allowlist secret
)


def _email_broker(name: str, email: str, **kwargs: object) -> dict[str, object]:
    base: dict[str, object] = {"name": name, "method": "email", "email": email}
    base.update(kwargs)
    return base


def _form_broker(name: str, url: str) -> dict[str, object]:
    return {"name": name, "method": "form", "opt_out_url": url}


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
async def db() -> aiosqlite.Connection:
    """In-memory database with schema initialized."""
    async with aiosqlite.connect(":memory:") as conn:
        conn.row_factory = aiosqlite.Row
        await init_db(conn)
        yield conn


@pytest.fixture()
def fake_smtp_instance() -> FakeSMTP:
    return FakeSMTP()


# ---------------------------------------------------------------------------
# send_optout_email tests
# ---------------------------------------------------------------------------


class TestSendOptoutEmail:
    """Tests for send_optout_email()."""

    async def test_sends_email_via_fake_smtp(self, db: aiosqlite.Connection) -> None:
        broker = _email_broker("Acxiom", "optout@acxiom.com")
        broker["id"] = await insert_broker(db, broker)
        fake = FakeSMTP()

        with patch("app.engine.email_engine.aiosmtplib.SMTP", return_value=fake):
            result = await send_optout_email(broker, PROFILE, SMTP_CONFIG, db=db)

        assert result["status"] == "sent"
        assert len(fake.sent) == 1
        email = fake.sent[0]
        assert email.recipients == ["optout@acxiom.com"]
        assert "Acxiom" in email.subject
        assert "Jane" in email.body
        assert "Doe" in email.body

    async def test_dry_run_does_not_connect_smtp(self, db: aiosqlite.Connection) -> None:
        broker = _email_broker("Acxiom", "optout@acxiom.com")

        result = await send_optout_email(broker, PROFILE, SMTP_CONFIG, dry_run=True, db=db)

        assert result["status"] == "dry_run"
        assert result["broker_name"] == "Acxiom"

    async def test_dry_run_does_not_call_smtp(self) -> None:
        broker = _email_broker("Acxiom", "optout@acxiom.com")

        with patch("app.engine.email_engine.aiosmtplib.SMTP") as mock_smtp:
            await send_optout_email(broker, PROFILE, SMTP_CONFIG, dry_run=True)
            mock_smtp.assert_not_called()

    async def test_records_submission_on_success(self, db: aiosqlite.Connection) -> None:
        broker = _email_broker("Acxiom", "optout@acxiom.com")
        broker["id"] = await insert_broker(db, broker)
        fake = FakeSMTP()

        with patch("app.engine.email_engine.aiosmtplib.SMTP", return_value=fake):
            await send_optout_email(broker, PROFILE, SMTP_CONFIG, db=db)

        latest = await get_latest_submission(db, broker["id"])  # type: ignore[arg-type]
        assert latest is not None
        assert latest["status"] == "sent"

    async def test_success_records_sent_content(self, db: aiosqlite.Connection) -> None:
        broker = _email_broker("Acxiom", "optout@acxiom.com")
        broker["id"] = await insert_broker(db, broker)
        fake = FakeSMTP()

        with patch("app.engine.email_engine.aiosmtplib.SMTP", return_value=fake):
            await send_optout_email(broker, PROFILE, SMTP_CONFIG, db=db)

        latest = await get_latest_submission(db, broker["id"])  # type: ignore[arg-type]
        assert latest is not None
        content = latest["sent_content"] or ""
        assert "Subject:" in content
        assert "Acxiom" in content  # broker name appears in subject/body
        assert PROFILE.first_name in content  # rendered template includes the profile

    async def test_smtp_connect_failure_records_failed(self, db: aiosqlite.Connection) -> None:
        broker = _email_broker("Acxiom", "optout@acxiom.com")
        broker["id"] = await insert_broker(db, broker)
        fake = FakeSMTP()
        fake._fail_with = ("connect", ConnectionRefusedError("connection refused"))

        with (
            patch("app.engine.email_engine.aiosmtplib.SMTP", return_value=fake),
            pytest.raises(ConnectionRefusedError),
        ):
            await send_optout_email(broker, PROFILE, SMTP_CONFIG, db=db)

        latest = await get_latest_submission(db, broker["id"])  # type: ignore[arg-type]
        assert latest is not None
        assert latest["status"] == "failed"
        assert "connection refused" in (latest["error_message"] or "").lower()

    async def test_failure_error_message_redacts_pii(self, db: aiosqlite.Connection) -> None:
        broker = _email_broker("Acxiom", "optout@acxiom.com")
        broker["id"] = await insert_broker(db, broker)
        fake = FakeSMTP()
        # An exception message that leaks the recipient address must be redacted
        # before it is persisted (and later surfaced in the dashboard).
        fake._fail_with = ("send_message", Exception("rejected recipient optout@acxiom.com"))

        with (
            patch("app.engine.email_engine.aiosmtplib.SMTP", return_value=fake),
            pytest.raises(Exception),  # noqa: B017
        ):
            await send_optout_email(broker, PROFILE, SMTP_CONFIG, db=db)

        latest = await get_latest_submission(db, broker["id"])  # type: ignore[arg-type]
        assert latest is not None
        assert latest["status"] == "failed"
        error = latest["error_message"] or ""
        assert "optout@acxiom.com" not in error
        assert "[EMAIL]" in error

    async def test_smtp_auth_failure_records_failed(self, db: aiosqlite.Connection) -> None:
        broker = _email_broker("Acxiom", "optout@acxiom.com")
        broker["id"] = await insert_broker(db, broker)
        fake = FakeSMTP(username="user@example.com", password="bad")
        fake._fail_with = ("login", Exception("SMTPAuthenticationError: bad credentials"))

        with (
            patch("app.engine.email_engine.aiosmtplib.SMTP", return_value=fake),
            pytest.raises(Exception),  # noqa: B017
        ):
            await send_optout_email(broker, PROFILE, SMTP_CONFIG, db=db)

        latest = await get_latest_submission(db, broker["id"])  # type: ignore[arg-type]
        assert latest is not None
        assert latest["status"] == "failed"

    async def test_uses_broker_preferred_template(self, db: aiosqlite.Connection) -> None:
        broker = _email_broker("Spokeo", "privacy@spokeo.com", preferred_template="TEMPLATE_CCPA")
        broker["id"] = await insert_broker(db, broker)
        fake = FakeSMTP()

        with patch("app.engine.email_engine.aiosmtplib.SMTP", return_value=fake):
            await send_optout_email(broker, PROFILE, SMTP_CONFIG, db=db)

        assert len(fake.sent) == 1
        assert "CCPA" in fake.sent[0].body
        assert "Do Not Sell" in fake.sent[0].body

    async def test_falls_back_to_default_template(self, db: aiosqlite.Connection) -> None:
        broker = _email_broker("Acxiom", "optout@acxiom.com")  # no preferred_template
        broker["id"] = await insert_broker(db, broker)
        fake = FakeSMTP()

        with patch("app.engine.email_engine.aiosmtplib.SMTP", return_value=fake):
            await send_optout_email(broker, PROFILE, SMTP_CONFIG, db=db)

        assert len(fake.sent) == 1
        assert "CCPA" not in fake.sent[0].body

    async def test_unknown_template_falls_back_to_generic(self, db: aiosqlite.Connection) -> None:
        broker = _email_broker("Acxiom", "optout@acxiom.com", preferred_template="NONEXISTENT")
        broker["id"] = await insert_broker(db, broker)
        fake = FakeSMTP()

        with patch("app.engine.email_engine.aiosmtplib.SMTP", return_value=fake):
            await send_optout_email(broker, PROFILE, SMTP_CONFIG, db=db)

        assert len(fake.sent) == 1

    async def test_subject_includes_broker_name(self, db: aiosqlite.Connection) -> None:
        broker = _email_broker("LexisNexis", "privacy@lexisnexis.com")
        broker["id"] = await insert_broker(db, broker)
        fake = FakeSMTP()

        with patch("app.engine.email_engine.aiosmtplib.SMTP", return_value=fake):
            await send_optout_email(broker, PROFILE, SMTP_CONFIG, db=db)

        assert "LexisNexis" in fake.sent[0].subject


# ---------------------------------------------------------------------------
# send_batch tests
# ---------------------------------------------------------------------------


class TestSendBatch:
    """Tests for send_batch()."""

    async def _seed_db(self, db: aiosqlite.Connection) -> list[dict[str, object]]:
        brokers: list[dict[str, object]] = [
            _email_broker("Acxiom", "a@example.com"),
            _email_broker("LexisNexis", "b@example.com"),
            _email_broker("Epsilon", "c@example.com"),
            _form_broker("Spokeo", "https://spokeo.com/optout"),
        ]
        for b in brokers:
            b["id"] = await insert_broker(db, b)
        return brokers

    async def test_batch_sends_only_email_brokers(self, db: aiosqlite.Connection) -> None:
        await self._seed_db(db)
        fake = FakeSMTP()

        from app.config import Config, ScheduleConfig

        config = Config(
            profile=PROFILE,
            email=SMTP_CONFIG,
            schedule=ScheduleConfig(batch_size=10, inter_request_delay_seconds=0),
        )

        with patch("app.engine.email_engine.aiosmtplib.SMTP", return_value=fake):
            results = await send_batch(config, db)

        assert len(results) == 3
        assert len(fake.sent) == 3
        names = {r["broker_name"] for r in results}
        assert names == {"Acxiom", "LexisNexis", "Epsilon"}

    async def test_batch_respects_batch_size(self, db: aiosqlite.Connection) -> None:
        await self._seed_db(db)
        fake = FakeSMTP()

        from app.config import Config, ScheduleConfig

        config = Config(
            profile=PROFILE,
            email=SMTP_CONFIG,
            schedule=ScheduleConfig(batch_size=2, inter_request_delay_seconds=0),
        )

        with patch("app.engine.email_engine.aiosmtplib.SMTP", return_value=fake):
            results = await send_batch(config, db)

        assert len(results) == 2

    async def test_batch_respects_delay(self, db: aiosqlite.Connection) -> None:
        await self._seed_db(db)
        fake = FakeSMTP()

        from app.config import Config, ScheduleConfig

        config = Config(
            profile=PROFILE,
            email=SMTP_CONFIG,
            schedule=ScheduleConfig(batch_size=10, inter_request_delay_seconds=2),
        )

        with (
            patch("app.engine.email_engine.aiosmtplib.SMTP", return_value=fake),
            patch("app.engine.email_engine.asyncio.sleep") as mock_sleep,
        ):
            await send_batch(config, db)

        # 3 brokers → 2 delays (after 1st and 2nd)
        assert mock_sleep.call_count == 2
        mock_sleep.assert_called_with(2)

    async def test_batch_skips_eligible_but_already_sent(self, db: aiosqlite.Connection) -> None:
        brokers = await self._seed_db(db)
        # Insert a recent submission for Acxiom (should be skipped by get_eligible_brokers)
        acxiom = brokers[0]
        await insert_broker(db, {"name": "Acxiom2", "method": "email", "email": "a2@x.com"})
        from app.db import insert_submission as db_insert

        await db_insert(db, {"broker_id": acxiom["id"], "status": "sent"})

        fake = FakeSMTP()

        from app.config import Config, ScheduleConfig

        config = Config(
            profile=PROFILE,
            email=SMTP_CONFIG,
            schedule=ScheduleConfig(batch_size=10, inter_request_delay_seconds=0),
        )

        with patch("app.engine.email_engine.aiosmtplib.SMTP", return_value=fake):
            results = await send_batch(config, db)

        # Acxiom was already sent recently — should not be eligible
        sent_names = {r["broker_name"] for r in results}
        assert "Acxiom" not in sent_names

    async def test_individual_failure_does_not_abort_batch(self, db: aiosqlite.Connection) -> None:
        await self._seed_db(db)
        # First SMTP call raises, subsequent calls succeed
        fail_fake = FakeSMTP()
        fail_fake._fail_with = ("send_message", ConnectionError("timeout"))
        ok_fake = FakeSMTP()

        from app.config import Config, ScheduleConfig

        config = Config(
            profile=PROFILE,
            email=SMTP_CONFIG,
            schedule=ScheduleConfig(batch_size=10, inter_request_delay_seconds=0),
        )

        with patch(
            "app.engine.email_engine.aiosmtplib.SMTP", side_effect=[fail_fake, ok_fake, ok_fake]
        ):
            results = await send_batch(config, db)

        assert len(results) == 3
        statuses = {r["status"] for r in results}
        assert "failed" in statuses
        assert "sent" in statuses
        assert len(ok_fake.sent) == 2

    async def test_results_list_has_one_entry_per_broker(self, db: aiosqlite.Connection) -> None:
        await self._seed_db(db)
        fake = FakeSMTP()

        from app.config import Config, ScheduleConfig

        config = Config(
            profile=PROFILE,
            email=SMTP_CONFIG,
            schedule=ScheduleConfig(batch_size=10, inter_request_delay_seconds=0),
        )

        with patch("app.engine.email_engine.aiosmtplib.SMTP", return_value=fake):
            results = await send_batch(config, db)

        assert len(results) == 3
        for r in results:
            assert "broker_id" in r
            assert "broker_name" in r
            assert "status" in r
