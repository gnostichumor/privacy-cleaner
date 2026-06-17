"""Tests for app.engine.job_worker — background job dispatch + loop."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from unittest.mock import AsyncMock, patch

import aiosqlite
import pytest

from app.config import Address, Config, EmailConfig, OptionsConfig, ProfileConfig
from app.db import get_job, get_recent_runs, init_db, insert_broker, insert_job, insert_run
from app.engine.job_worker import _run_one_job, process_job_queue


def _config(dry_run: bool = False) -> Config:
    return Config(
        profile=ProfileConfig(
            first_name="T",
            last_name="T",
            email="t@t.com",
            addresses=[Address(street="S", city="C", state="ST", zip="Z")],
        ),
        email=EmailConfig(smtp_host="localhost"),
        options=OptionsConfig(dry_run=dry_run),
    )


@pytest.fixture()
async def db() -> AsyncGenerator[aiosqlite.Connection, None]:
    conn = await aiosqlite.connect(":memory:")
    await init_db(conn)
    yield conn
    await conn.close()


async def test_run_one_job_email_success_marks_done(db: aiosqlite.Connection) -> None:
    bid = await insert_broker(db, {"name": "E", "method": "email", "email": "x@e.com"})
    job_id = await insert_job(db, bid, "email")
    job = await get_job(db, job_id)
    assert job is not None

    async def _fake_send(*a: object, **k: object) -> dict[str, object]:
        return {"broker_id": bid, "broker_name": "E", "status": "sent"}

    with patch("app.engine.email_engine.send_optout_email", new=AsyncMock(side_effect=_fake_send)):
        await _run_one_job(_config(), db, job)

    out = await get_job(db, job_id)
    assert out is not None
    assert out["status"] == "done"


async def test_run_one_job_form_failed_result_marks_failed(db: aiosqlite.Connection) -> None:
    bid = await insert_broker(db, {"name": "F", "method": "form"})
    job_id = await insert_job(db, bid, "form")
    job = await get_job(db, job_id)
    assert job is not None

    async def _fake_form(*a: object, **k: object) -> dict[str, object]:
        return {"broker_id": bid, "broker_name": "F", "status": "failed", "error": "timeout"}

    with patch("app.engine.browser_engine.run_broker_form", new=AsyncMock(side_effect=_fake_form)):
        await _run_one_job(_config(), db, job)

    out = await get_job(db, job_id)
    assert out is not None
    assert out["status"] == "failed"
    assert out["error_detail"] == "timeout"


async def test_run_one_job_email_raise_marks_failed_redacted(db: aiosqlite.Connection) -> None:
    bid = await insert_broker(db, {"name": "E2", "method": "email", "email": "x@e.com"})
    job_id = await insert_job(db, bid, "email")
    job = await get_job(db, job_id)
    assert job is not None

    async def _boom(*a: object, **k: object) -> dict[str, object]:
        raise RuntimeError("rejected user@example.com")

    with patch("app.engine.email_engine.send_optout_email", new=AsyncMock(side_effect=_boom)):
        await _run_one_job(_config(), db, job)

    out = await get_job(db, job_id)
    assert out is not None
    assert out["status"] == "failed"
    assert "user@example.com" not in (out["error_detail"] or "")
    assert "[EMAIL]" in (out["error_detail"] or "")


async def test_run_one_job_broker_missing_marks_failed(db: aiosqlite.Connection) -> None:
    bid = await insert_broker(db, {"name": "Gone", "method": "email"})
    job_id = await insert_job(db, bid, "email")
    job = await get_job(db, job_id)
    assert job is not None
    await db.execute("DELETE FROM brokers WHERE id = ?", (bid,))
    await db.commit()

    await _run_one_job(_config(), db, job)
    out = await get_job(db, job_id)
    assert out is not None
    assert out["status"] == "failed"


async def _wait_for_status(db: aiosqlite.Connection, job_id: int, target: str) -> None:
    for _ in range(100):
        job = await get_job(db, job_id)
        if job and job["status"] == target:
            return
        await asyncio.sleep(0.02)
    raise AssertionError(f"job {job_id} did not reach {target}")


async def test_process_job_queue_drains_queued_job(db: aiosqlite.Connection) -> None:
    bid = await insert_broker(db, {"name": "E", "method": "email", "email": "x@e.com"})
    job_id = await insert_job(db, bid, "email")
    stop = asyncio.Event()

    async def _fake_send(*a: object, **k: object) -> dict[str, object]:
        return {"broker_id": bid, "broker_name": "E", "status": "sent"}

    with patch("app.engine.email_engine.send_optout_email", new=AsyncMock(side_effect=_fake_send)):
        task = asyncio.create_task(
            process_job_queue(_config(), db, stop_event=stop, poll_interval=0.02)
        )
        await _wait_for_status(db, job_id, "done")
        stop.set()
        await task

    out = await get_job(db, job_id)
    assert out is not None
    assert out["status"] == "done"


async def test_process_job_queue_requeues_running_on_start(db: aiosqlite.Connection) -> None:
    bid = await insert_broker(db, {"name": "E", "method": "email", "email": "x@e.com"})
    job_id = await insert_job(db, bid, "email")
    await db.execute("UPDATE jobs SET status='running' WHERE id = ?", (job_id,))
    await db.commit()
    stop = asyncio.Event()

    async def _fake_send(*a: object, **k: object) -> dict[str, object]:
        return {"broker_id": bid, "broker_name": "E", "status": "sent"}

    with patch("app.engine.email_engine.send_optout_email", new=AsyncMock(side_effect=_fake_send)):
        task = asyncio.create_task(
            process_job_queue(_config(), db, stop_event=stop, poll_interval=0.02)
        )
        await _wait_for_status(db, job_id, "done")  # requeued then processed
        stop.set()
        await task


async def test_run_one_job_reconciles_run_when_run_id(db: aiosqlite.Connection) -> None:
    rid = await insert_run(db, {"total_brokers": 1})
    bid = await insert_broker(db, {"name": "RC", "method": "email", "email": "x@e.com"})
    job_id = await insert_job(db, bid, "email", run_id=rid)
    job = await get_job(db, job_id)
    assert job is not None

    async def _fake_send(*a: object, **k: object) -> dict[str, object]:
        return {"broker_id": bid, "broker_name": "RC", "status": "sent"}

    with patch("app.engine.email_engine.send_optout_email", new=AsyncMock(side_effect=_fake_send)):
        await _run_one_job(_config(), db, job)

    # The job is the run's only job and it finished -> run reconciled to completed.
    run = (await get_recent_runs(db, limit=1))[0]
    assert run["status"] == "completed"
