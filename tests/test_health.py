"""Smoke tests — validate stubs are importable and callable without error."""

import pytest

from app.config import Address


@pytest.mark.asyncio
async def test_email_engine_importable() -> None:
    from app.config import EmailConfig, ProfileConfig
    from app.engine.email_engine import send_optout_email

    broker = {"name": "Test", "email": "test@example.com"}
    profile = ProfileConfig(
        first_name="T",
        last_name="T",
        email="t@t.com",
        addresses=[Address(street="S", city="C", state="ST", zip="Z")],
    )
    smtp_cfg = EmailConfig(smtp_host="localhost", smtp_port=587)
    result = await send_optout_email(broker, profile, smtp_cfg, dry_run=True)
    assert result["status"] == "dry_run"


@pytest.mark.asyncio
async def test_browser_engine_importable() -> None:
    from app.config import Config, EmailConfig, OptionsConfig, ProfileConfig
    from app.engine.browser_engine import run_broker_form

    profile = ProfileConfig(
        first_name="T",
        last_name="T",
        email="t@t.com",
        addresses=[Address(street="S", city="C", state="ST", zip="Z")],
    )
    broker = {"name": "Test", "method": "form", "actions": []}
    config = Config(
        profile=profile,
        email=EmailConfig(smtp_host="localhost", smtp_port=587),
        options=OptionsConfig(dry_run=True),
    )
    result = await run_broker_form(broker, profile, config, dry_run=True)
    assert result["status"] == "dry_run"


@pytest.mark.asyncio
async def test_inbox_monitor_importable() -> None:
    import inspect

    from app.engine.inbox_monitor import (
        _extract_plain_body,
        _extract_sender_domain,
        _find_confirmation_link,
        monitor_inbox,
    )

    sig = inspect.signature(monitor_inbox)
    assert "config" in sig.parameters
    assert "db" in sig.parameters
    assert "stop_event" in sig.parameters
    assert callable(_extract_plain_body)
    assert callable(_extract_sender_domain)
    assert callable(_find_confirmation_link)


@pytest.mark.asyncio
async def test_scheduler_stub() -> None:
    from unittest.mock import MagicMock, patch

    from app.scheduler import start_scheduler

    mock_db = MagicMock()
    with patch("app.scheduler.AsyncIOScheduler") as mock_cls:
        mock_scheduler = mock_cls.return_value
        mock_scheduler.get_job.return_value = MagicMock(next_run_time=None)
        mock_scheduler.start = MagicMock()

        from app.config import (
            Address,
            Config,
            EmailConfig,
            OptionsConfig,
            ProfileConfig,
            ScheduleConfig,
        )

        config = Config(
            profile=ProfileConfig(
                first_name="T",
                last_name="T",
                email="t@t.com",
                addresses=[Address(street="S", city="C", state="ST", zip="Z")],
            ),
            email=EmailConfig(smtp_host="localhost"),
            schedule=ScheduleConfig(),
            options=OptionsConfig(),
        )
        await start_scheduler(config, mock_db)


def test_health_route() -> None:
    from app.web.routes import router

    # Router is importable and has at least one route
    assert any(r.path == "/health" for r in router.routes)
