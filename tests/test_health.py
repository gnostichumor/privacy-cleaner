"""Smoke tests — validate stubs are importable and callable without error."""

import pytest


@pytest.mark.asyncio
async def test_email_engine_stub() -> None:
    from app.engine.email_engine import send_optout_email

    await send_optout_email()


@pytest.mark.asyncio
async def test_browser_engine_stub() -> None:
    from app.engine.browser_engine import run_broker_form

    await run_broker_form()


@pytest.mark.asyncio
async def test_inbox_monitor_stub() -> None:
    from app.engine.inbox_monitor import monitor_inbox

    await monitor_inbox()


@pytest.mark.asyncio
async def test_scheduler_stub() -> None:
    from app.scheduler import start_scheduler

    await start_scheduler(None)


def test_health_route() -> None:
    from app.web.routes import router

    # Router is importable and has at least one route
    assert any(r.path == "/health" for r in router.routes)
