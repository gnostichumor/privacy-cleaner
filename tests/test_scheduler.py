"""Tests for scheduler — orchestration pipeline and run tracking (Phase 5)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from unittest.mock import AsyncMock, MagicMock, patch

import aiosqlite
import pytest

from app.config import Config, EmailConfig, OptionsConfig, ProfileConfig, ScheduleConfig
from app.db import init_db


def _make_config(cron: str = "0 9 1 * *") -> Config:
    from app.config import Address

    return Config(
        profile=ProfileConfig(
            first_name="T",
            last_name="T",
            email="t@t.com",
            addresses=[Address(street="S", city="C", state="ST", zip="Z")],
        ),
        email=EmailConfig(smtp_host="localhost"),
        schedule=ScheduleConfig(cron=cron),
        options=OptionsConfig(),
    )


# ---------------------------------------------------------------------------
# Bead 5.1 — start_scheduler
# ---------------------------------------------------------------------------


def test_start_scheduler_creates_job_with_default_cron() -> None:
    from app.scheduler import start_scheduler

    config = _make_config("0 9 1 * *")
    mock_db = MagicMock(spec=aiosqlite.Connection)

    with patch("app.scheduler.AsyncIOScheduler") as mock_scheduler_cls:
        mock_scheduler = mock_scheduler_cls.return_value
        mock_scheduler.get_job.return_value = MagicMock(next_run_time=None)
        mock_scheduler.start = MagicMock()

        async def _run() -> None:
            result = await start_scheduler(config, mock_db)
            assert result is mock_scheduler

        asyncio.run(_run())

    mock_scheduler.add_job.assert_called_once()
    call_kwargs = mock_scheduler.add_job.call_args.kwargs
    assert call_kwargs["trigger"] == "cron"
    assert call_kwargs["minute"] == "0"
    assert call_kwargs["hour"] == "9"
    assert call_kwargs["day"] == "1"
    assert call_kwargs["month"] == "*"
    assert call_kwargs["day_of_week"] == "*"
    assert call_kwargs["id"] == "monthly_orchestration"


def test_start_scheduler_parses_custom_cron() -> None:
    from app.scheduler import start_scheduler

    config = _make_config("30 14 15 * *")
    mock_db = MagicMock(spec=aiosqlite.Connection)

    with patch("app.scheduler.AsyncIOScheduler") as mock_scheduler_cls:
        mock_scheduler = mock_scheduler_cls.return_value
        mock_scheduler.get_job.return_value = MagicMock(next_run_time=None)
        mock_scheduler.start = MagicMock()

        async def _run() -> None:
            await start_scheduler(config, mock_db)

        asyncio.run(_run())

    call_kwargs = mock_scheduler.add_job.call_args.kwargs
    assert call_kwargs["minute"] == "30"
    assert call_kwargs["hour"] == "14"
    assert call_kwargs["day"] == "15"


# ---------------------------------------------------------------------------
# run_orchestration — enqueues jobs for the worker to drain (bpi)
# ---------------------------------------------------------------------------


@pytest.fixture()
async def odb() -> AsyncGenerator[aiosqlite.Connection, None]:
    conn = await aiosqlite.connect(":memory:")
    await init_db(conn)
    yield conn
    await conn.close()


async def test_run_orchestration_enqueues_eligible_jobs(odb: aiosqlite.Connection) -> None:
    from app.db import get_recent_runs, insert_broker
    from app.scheduler import run_orchestration

    await insert_broker(odb, {"name": "E1", "method": "email", "email": "e@x.com"})
    await insert_broker(odb, {"name": "F1", "method": "form"})
    await insert_broker(odb, {"name": "M1", "method": "manual"})

    result = await run_orchestration(_make_config(), odb)

    assert result["enqueued"] == 2
    assert len(result["manual"]) == 1

    run = (await get_recent_runs(odb, limit=1))[0]
    assert run["status"] == "running"
    assert run["manual_count"] == 1

    cur = await odb.execute("SELECT method, run_id, status FROM jobs ORDER BY method")
    jobs = await cur.fetchall()
    assert [j[0] for j in jobs] == ["email", "form"]
    assert all(j[1] == run["id"] and j[2] == "queued" for j in jobs)


async def test_run_orchestration_skips_recently_submitted(odb: aiosqlite.Connection) -> None:
    from app.db import insert_broker, insert_submission
    from app.scheduler import run_orchestration

    bid = await insert_broker(odb, {"name": "E1", "method": "email", "email": "e@x.com"})
    await insert_submission(
        odb, {"broker_id": bid, "status": "sent", "submitted_at": "2099-01-01T00:00:00"}
    )

    result = await run_orchestration(_make_config(), odb)
    assert result["enqueued"] == 0


async def test_run_orchestration_no_eligible_completes_immediately(
    odb: aiosqlite.Connection,
) -> None:
    from app.db import get_recent_runs, insert_broker
    from app.scheduler import run_orchestration

    await insert_broker(odb, {"name": "M1", "method": "manual"})
    result = await run_orchestration(_make_config(), odb)
    assert result["enqueued"] == 0
    run = (await get_recent_runs(odb, limit=1))[0]
    assert run["status"] == "completed"


async def test_run_orchestration_respects_batch_size(odb: aiosqlite.Connection) -> None:
    from app.db import insert_broker
    from app.scheduler import run_orchestration

    cfg = _make_config()
    cfg.schedule.batch_size = 1
    await insert_broker(odb, {"name": "E1", "method": "email", "email": "a@x.com"})
    await insert_broker(odb, {"name": "E2", "method": "email", "email": "b@x.com"})

    result = await run_orchestration(cfg, odb)
    assert result["email_enqueued"] == 1


async def test_run_orchestration_failure_records_redacted_error_detail(
    odb: aiosqlite.Connection,
) -> None:
    from app.db import get_recent_runs
    from app.scheduler import run_orchestration

    with (
        patch(
            "app.db.get_eligible_brokers",
            new=AsyncMock(side_effect=RuntimeError("lookup failed for user@example.com")),
        ),
        pytest.raises(RuntimeError),
    ):
        await run_orchestration(_make_config(), odb)

    run = (await get_recent_runs(odb, limit=1))[0]
    assert run["status"] == "failed"
    detail = run["error_detail"] or ""
    assert "user@example.com" not in detail
    assert "[EMAIL]" in detail


# ---------------------------------------------------------------------------
# Bead 5.4 — FastAPI lifespan wiring
# ---------------------------------------------------------------------------


def test_scheduler_wired_in_lifespan() -> None:
    from unittest.mock import AsyncMock, patch

    import app.main as main_mod

    config = _make_config()
    mock_db = AsyncMock()

    saved_config = main_mod._config
    saved_db = main_mod._db

    try:
        with (
            patch("app.main.load_config", return_value=config),
            patch(
                "app.main.aiosqlite.connect",
                new=AsyncMock(return_value=mock_db),
            ),
            patch("app.main.init_db", new_callable=AsyncMock),
            patch("app.main.monitor_inbox", new_callable=AsyncMock),
            patch("app.main.process_confirmation_queue", new_callable=AsyncMock),
            patch("app.main.start_scheduler", new_callable=AsyncMock) as mock_start_scheduler,
        ):
            mock_scheduler = MagicMock()
            mock_start_scheduler.return_value = mock_scheduler

            async def _run() -> None:
                async with main_mod.lifespan(main_mod.app):
                    mock_start_scheduler.assert_called_once_with(config, mock_db)

            asyncio.run(_run())

        mock_scheduler.shutdown.assert_called_once()
    finally:
        main_mod._config = saved_config
        main_mod._db = saved_db
