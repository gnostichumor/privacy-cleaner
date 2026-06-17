"""Background worker that drains the jobs queue (P1-1).

A single persistent asyncio loop (started in the FastAPI lifespan, mirroring
``monitor_inbox``) dispatches queued jobs to the engines, one at a time.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from typing import Any

import aiosqlite

from app.config import Config
from app.db import (
    get_broker,
    get_latest_submission,
    get_next_queued_job,
    mark_job_done,
    mark_job_failed,
    mark_job_running,
    reconcile_run,
    requeue_running_jobs,
)
from app.redaction import redact_error

logger = logging.getLogger(__name__)

_POLL_INTERVAL_SECONDS = 1.0


async def _reconcile_if_run(db: aiosqlite.Connection, job: dict[str, Any]) -> None:
    """If the job belongs to a scheduled run, recompute that run's aggregates."""
    run_id = job.get("run_id")
    if run_id is not None:
        await reconcile_run(db, run_id)


async def _run_one_job(config: Config, db: aiosqlite.Connection, job: dict[str, Any]) -> None:
    """Dispatch a single job to the matching engine and record the outcome."""
    job_id = job["id"]
    broker_id = job["broker_id"]
    method = job["method"]

    broker = await get_broker(db, broker_id)
    if broker is None:
        await mark_job_failed(db, job_id, f"broker {broker_id} not found")
        await _reconcile_if_run(db, job)
        return

    await mark_job_running(db, job_id)
    try:
        if method == "email":
            from app.engine.email_engine import send_optout_email

            result = await send_optout_email(
                broker, config.profile, config.email, dry_run=config.options.dry_run, db=db
            )
        else:
            from app.engine.browser_engine import run_broker_form

            result = await run_broker_form(
                broker, config.profile, config, dry_run=config.options.dry_run, db=db
            )
    except Exception as exc:
        logger.exception("Job %d (broker %d) raised", job_id, broker_id)
        sub = await get_latest_submission(db, broker_id)
        await mark_job_failed(
            db, job_id, redact_error(str(exc)), submission_id=sub["id"] if sub else None
        )
        await _reconcile_if_run(db, job)
        return

    sub = await get_latest_submission(db, broker_id)
    submission_id = sub["id"] if sub else None
    if result.get("status") == "failed":
        await mark_job_failed(
            db,
            job_id,
            redact_error(str(result.get("error") or "submission failed")),
            submission_id=submission_id,
        )
    else:
        await mark_job_done(db, job_id, submission_id=submission_id)
    await _reconcile_if_run(db, job)


async def process_job_queue(
    config: Config,
    db: aiosqlite.Connection,
    *,
    stop_event: asyncio.Event,
    poll_interval: float = _POLL_INTERVAL_SECONDS,
) -> None:
    """Persistent loop: re-enqueue orphaned jobs, then drain the queue until stopped."""
    requeued = await requeue_running_jobs(db)
    if requeued:
        logger.info("Re-enqueued %d orphaned running job(s) on startup", requeued)

    while not stop_event.is_set():
        job = await get_next_queued_job(db)
        if job is None:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop_event.wait(), timeout=poll_interval)
            continue
        await _run_one_job(config, db, job)
