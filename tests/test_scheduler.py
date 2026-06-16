"""Tests for scheduler — orchestration pipeline and run tracking (Phase 5)."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import aiosqlite
import pytest

from app.config import Config, EmailConfig, OptionsConfig, ProfileConfig, ScheduleConfig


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
# Bead 5.2 — run_orchestration pipeline
# ---------------------------------------------------------------------------


async def test_run_orchestration_calls_send_batch_and_run_form_batch() -> None:
    from app.scheduler import run_orchestration

    config = _make_config()
    mock_db = MagicMock(spec=aiosqlite.Connection)

    fake_email_results = [
        {"broker_id": 1, "broker_name": "A", "status": "sent"},
        {"broker_id": 2, "broker_name": "B", "status": "failed", "error": "err"},
    ]
    fake_form_results = [
        {"broker_id": 3, "broker_name": "C", "status": "submitted"},
        {"broker_id": 4, "broker_name": "D", "status": "skipped"},
    ]

    with (
        patch("app.db.get_all_brokers", new_callable=AsyncMock, return_value=[{}, {}]),
        patch("app.db.insert_run", new_callable=AsyncMock, return_value=1),
        patch("app.db.update_run", new_callable=AsyncMock),
        patch(
            "app.engine.email_engine.send_batch",
            new_callable=AsyncMock,
            return_value=fake_email_results,
        ) as mock_send_batch,
        patch(
            "app.engine.browser_engine.run_form_batch",
            new_callable=AsyncMock,
            return_value=fake_form_results,
        ) as mock_run_form,
        patch(
            "app.db.get_brokers_by_method",
            new_callable=AsyncMock,
            return_value=[{"name": "ManualCo", "opt_out_url": "https://manual.com/optout"}],
        ),
    ):
        result = await run_orchestration(config, mock_db)

    mock_send_batch.assert_called_once_with(config, mock_db)
    mock_run_form.assert_called_once_with(config, mock_db)

    assert result["email"]["sent"] == 1
    assert result["email"]["failed"] == 1
    assert result["form"]["submitted"] == 1
    assert result["form"]["skipped"] == 1
    assert len(result["manual"]) == 1
    assert result["manual"][0]["name"] == "ManualCo"


async def test_run_orchestration_email_stage_failure_does_not_block_form() -> None:
    from app.scheduler import run_orchestration

    config = _make_config()
    mock_db = MagicMock(spec=aiosqlite.Connection)

    fake_form_results = [{"broker_id": 3, "broker_name": "C", "status": "submitted"}]

    with (
        patch("app.db.get_all_brokers", new_callable=AsyncMock, return_value=[{}, {}]),
        patch("app.db.insert_run", new_callable=AsyncMock, return_value=1),
        patch("app.db.update_run", new_callable=AsyncMock),
        patch(
            "app.engine.email_engine.send_batch",
            new_callable=AsyncMock,
            side_effect=RuntimeError("SMTP down"),
        ),
        patch(
            "app.engine.browser_engine.run_form_batch",
            new_callable=AsyncMock,
            return_value=fake_form_results,
        ) as mock_run_form,
        patch("app.db.get_brokers_by_method", new_callable=AsyncMock, return_value=[]),
    ):
        result = await run_orchestration(config, mock_db)

    mock_run_form.assert_called_once()
    assert result["email"]["sent"] == 0
    assert result["email"]["failed"] == 0
    assert result["email"]["total"] == 0
    assert result["form"]["submitted"] == 1


async def test_run_orchestration_form_stage_failure_does_not_block_manual() -> None:
    from app.scheduler import run_orchestration

    config = _make_config()
    mock_db = MagicMock(spec=aiosqlite.Connection)

    fake_email_results = [{"broker_id": 1, "broker_name": "A", "status": "sent"}]

    with (
        patch("app.db.get_all_brokers", new_callable=AsyncMock, return_value=[{}, {}]),
        patch("app.db.insert_run", new_callable=AsyncMock, return_value=1),
        patch("app.db.update_run", new_callable=AsyncMock),
        patch(
            "app.engine.email_engine.send_batch",
            new_callable=AsyncMock,
            return_value=fake_email_results,
        ),
        patch(
            "app.engine.browser_engine.run_form_batch",
            new_callable=AsyncMock,
            side_effect=RuntimeError("Playwright crash"),
        ),
        patch(
            "app.db.get_brokers_by_method",
            new_callable=AsyncMock,
            return_value=[{"name": "ManualCo", "opt_out_url": "https://m.com"}],
        ),
    ):
        result = await run_orchestration(config, mock_db)

    assert result["email"]["sent"] == 1
    assert result["form"]["total"] == 0
    assert len(result["manual"]) == 1


async def test_run_orchestration_failure_records_redacted_error_detail() -> None:
    from app.scheduler import run_orchestration

    config = _make_config()
    mock_db = MagicMock(spec=aiosqlite.Connection)

    with (
        patch("app.db.get_all_brokers", new_callable=AsyncMock, return_value=[{}]),
        patch("app.db.insert_run", new_callable=AsyncMock, return_value=7),
        patch("app.db.update_run", new_callable=AsyncMock) as mock_update_run,
        patch("app.engine.email_engine.send_batch", new_callable=AsyncMock, return_value=[]),
        patch("app.engine.browser_engine.run_form_batch", new_callable=AsyncMock, return_value=[]),
        # The manual stage isn't wrapped in an inner try/except, so a raise here
        # hits the orchestration's outer failure handler.
        patch(
            "app.db.get_brokers_by_method",
            new_callable=AsyncMock,
            side_effect=RuntimeError("lookup failed for user@example.com"),
        ),
        pytest.raises(RuntimeError),
    ):
        await run_orchestration(config, mock_db)

    # The failure path must mark the run failed with a redacted reason.
    failed_calls = [
        c for c in mock_update_run.call_args_list if c.args[2].get("status") == "failed"
    ]
    assert failed_calls, "expected an update_run(status='failed') call"
    detail = failed_calls[-1].args[2].get("error_detail") or ""
    assert "user@example.com" not in detail
    assert "[EMAIL]" in detail


async def test_run_orchestration_logs_manual_brokers() -> None:
    from app.scheduler import run_orchestration

    config = _make_config()
    mock_db = MagicMock(spec=aiosqlite.Connection)

    manual_list = [
        {"name": "M1", "opt_out_url": "https://m1.com"},
        {"name": "M2", "opt_out_url": "https://m2.com"},
    ]

    with (
        patch("app.db.get_all_brokers", new_callable=AsyncMock, return_value=[{}, {}]),
        patch("app.db.insert_run", new_callable=AsyncMock, return_value=1),
        patch("app.db.update_run", new_callable=AsyncMock),
        patch(
            "app.engine.email_engine.send_batch",
            new_callable=AsyncMock,
            return_value=[],
        ),
        patch(
            "app.engine.browser_engine.run_form_batch",
            new_callable=AsyncMock,
            return_value=[],
        ),
        patch(
            "app.db.get_brokers_by_method",
            new_callable=AsyncMock,
            return_value=manual_list,
        ),
    ):
        result = await run_orchestration(config, mock_db)

    assert len(result["manual"]) == 2
    assert result["manual"][0]["name"] == "M1"
    assert result["manual"][1]["opt_out_url"] == "https://m2.com"


# ---------------------------------------------------------------------------
# Bead 5.3 — Run tracking
# ---------------------------------------------------------------------------


async def test_run_orchestration_inserts_run_at_start() -> None:
    from app.scheduler import run_orchestration

    config = _make_config()
    mock_db = MagicMock(spec=aiosqlite.Connection)

    with (
        patch("app.db.get_all_brokers", new_callable=AsyncMock, return_value=[{}, {}, {}]),
        patch("app.db.insert_run", new_callable=AsyncMock, return_value=42) as mock_insert,
        patch("app.db.update_run", new_callable=AsyncMock),
        patch(
            "app.engine.email_engine.send_batch",
            new_callable=AsyncMock,
            return_value=[],
        ),
        patch(
            "app.engine.browser_engine.run_form_batch",
            new_callable=AsyncMock,
            return_value=[],
        ),
        patch(
            "app.db.get_brokers_by_method",
            new_callable=AsyncMock,
            return_value=[],
        ),
    ):
        await run_orchestration(config, mock_db)

    mock_insert.assert_called_once()
    insert_kwargs = mock_insert.call_args[0][1]
    assert insert_kwargs["total_brokers"] == 3
    assert insert_kwargs["status"] == "running"


async def test_run_orchestration_updates_run_on_completion() -> None:
    from app.scheduler import run_orchestration

    config = _make_config()
    mock_db = MagicMock(spec=aiosqlite.Connection)

    fake_email = [{"broker_id": 1, "broker_name": "A", "status": "sent"}]
    fake_form = [
        {"broker_id": 2, "broker_name": "B", "status": "submitted"},
        {"broker_id": 3, "broker_name": "C", "status": "failed"},
    ]

    with (
        patch("app.db.get_all_brokers", new_callable=AsyncMock, return_value=[{}, {}, {}]),
        patch("app.db.insert_run", new_callable=AsyncMock, return_value=7),
        patch("app.db.update_run", new_callable=AsyncMock) as mock_update,
        patch(
            "app.engine.email_engine.send_batch",
            new_callable=AsyncMock,
            return_value=fake_email,
        ),
        patch(
            "app.engine.browser_engine.run_form_batch",
            new_callable=AsyncMock,
            return_value=fake_form,
        ),
        patch(
            "app.db.get_brokers_by_method",
            new_callable=AsyncMock,
            return_value=[{"name": "M", "opt_out_url": "https://m.com"}],
        ),
    ):
        await run_orchestration(config, mock_db)

    mock_update.assert_called_once()
    update_args = mock_update.call_args[0]
    assert update_args[0] == mock_db
    assert update_args[1] == 7
    updates = update_args[2]
    assert updates["status"] == "completed"
    assert updates["sent_count"] == 1
    assert updates["failed_count"] == 1
    assert updates["manual_count"] == 1


async def test_run_orchestration_marks_run_failed_on_exception() -> None:
    from app.scheduler import run_orchestration

    config = _make_config()
    mock_db = MagicMock(spec=aiosqlite.Connection)

    with (
        patch("app.db.get_all_brokers", new_callable=AsyncMock, return_value=[{}, {}]),
        patch("app.db.insert_run", new_callable=AsyncMock, return_value=5),
        patch("app.db.update_run", new_callable=AsyncMock) as mock_update,
        patch(
            "app.engine.email_engine.send_batch",
            new_callable=AsyncMock,
            return_value=[],
        ),
        patch(
            "app.engine.browser_engine.run_form_batch",
            new_callable=AsyncMock,
            return_value=[],
        ),
        patch(
            "app.db.get_brokers_by_method",
            new_callable=AsyncMock,
            side_effect=RuntimeError("DB crash"),
        ),
        pytest.raises(RuntimeError, match="DB crash"),
    ):
        await run_orchestration(config, mock_db)

    # update_run should be called once with status=failed
    # (insert_run was called, then update_run with failed)
    mock_update.assert_called_once()
    updates = mock_update.call_args[0][2]
    assert updates["status"] == "failed"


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
