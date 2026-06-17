"""APScheduler orchestration — monthly cron across all broker methods.

Beads 5.1–5.3: scheduler startup, orchestration pipeline, run tracking.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

import aiosqlite
from apscheduler.schedulers.asyncio import AsyncIOScheduler

from app.config import Config
from app.redaction import redact_error

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Bead 5.1 — Monthly cron scheduler
# ---------------------------------------------------------------------------


async def start_scheduler(config: Config, db: aiosqlite.Connection) -> AsyncIOScheduler:
    """Create and start the APScheduler with a monthly orchestration job.

    Parses the 5-field cron expression from ``config.schedule.cron``.
    Default: ``"0 9 1 * *"`` → 9am on the 1st of every month.
    """
    minute, hour, day, month, day_of_week = config.schedule.cron.split()

    scheduler = AsyncIOScheduler()
    scheduler.add_job(
        run_orchestration,
        trigger="cron",
        minute=minute,
        hour=hour,
        day=day,
        month=month,
        day_of_week=day_of_week,
        args=[config, db],
        id="monthly_orchestration",
        replace_existing=True,
    )
    scheduler.start()

    job = scheduler.get_job("monthly_orchestration")
    logger.info(
        "Scheduler started (cron=%s), next run: %s",
        config.schedule.cron,
        job.next_run_time.isoformat() if job and job.next_run_time else "unknown",
    )
    return scheduler


# ---------------------------------------------------------------------------
# Bead 5.2 — Orchestration pipeline
# ---------------------------------------------------------------------------


async def run_orchestration(config: Config, db: aiosqlite.Connection) -> dict[str, Any]:
    """Enqueue the monthly opt-out batch as background jobs.

    Eligible email and form brokers (skip logic via ``get_eligible_brokers``,
    capped at ``schedule.batch_size`` per method) are enqueued as ``jobs`` tagged
    with this run's id. The persistent job worker drains them and
    :func:`app.db.reconcile_run` keeps the run's counts current and marks it
    completed — the same execution path the dashboard's on-demand submits use.
    Manual brokers are logged (they require human action).
    """
    from app.db import (
        get_all_brokers,
        get_brokers_by_method,
        get_eligible_brokers,
        insert_job,
        insert_run,
        reconcile_run,
        update_run,
    )

    total_brokers = await get_all_brokers(db)
    manual_brokers = await get_brokers_by_method(db, "manual")
    run_id = await insert_run(
        db,
        {
            "total_brokers": len(total_brokers),
            "sent_count": 0,
            "confirmed_count": 0,
            "failed_count": 0,
            "skipped_count": 0,
            "manual_count": len(manual_brokers),
            "status": "running",
        },
    )

    email_eligible: list[dict[str, Any]] = []
    form_eligible: list[dict[str, Any]] = []
    enqueued = 0
    try:
        batch_size = config.schedule.batch_size
        re_list_after = config.schedule.re_lists_after_days
        email_eligible = (await get_eligible_brokers(db, "email", re_list_after))[:batch_size]
        form_eligible = (await get_eligible_brokers(db, "form", re_list_after))[:batch_size]

        for broker in email_eligible:
            await insert_job(db, broker["id"], "email", run_id=run_id)
            enqueued += 1
        for broker in form_eligible:
            await insert_job(db, broker["id"], "form", run_id=run_id)
            enqueued += 1

        manual_names = [
            f"{b.get('name', 'unknown')} ({b.get('opt_out_url', 'no url')})" for b in manual_brokers
        ]
        logger.info(
            "Enqueued %d job(s) for run %d (%d email, %d form); %d manual broker(s): %s",
            enqueued,
            run_id,
            len(email_eligible),
            len(form_eligible),
            len(manual_brokers),
            ", ".join(manual_names) if manual_names else "none",
        )

        if enqueued == 0:
            # Nothing for the worker to drain — settle the run immediately.
            await reconcile_run(db, run_id)

    except Exception as exc:
        logger.exception("Orchestration failed")
        await update_run(
            db,
            run_id,
            {
                "completed_at": datetime.now(UTC).isoformat(),
                "status": "failed",
                "error_detail": redact_error(str(exc)),
            },
        )
        raise

    return {
        "run_id": run_id,
        "enqueued": enqueued,
        "email_enqueued": len(email_eligible),
        "form_enqueued": len(form_eligible),
        "manual": [
            {"name": b.get("name"), "opt_out_url": b.get("opt_out_url")} for b in manual_brokers
        ],
    }
