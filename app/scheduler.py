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
    """Run the full monthly orchestration pipeline: email → form → manual.

    Execution order and skip logic:

    1. **Email**: calls ``send_batch()`` (eligibility via ``get_eligible_brokers``).
    2. **Form**: calls ``run_form_batch()`` (PeopleConnect dedup handled internally).
    3. **Manual**: queries ``get_brokers_by_method("manual")`` and logs each.

    Each stage logs a summary.  Errors in one stage do not prevent
    subsequent stages from running.

    Returns a summary dict: ``{"email": {...}, "form": {...}, "manual": [...]}``.
    """
    from app.db import get_all_brokers, get_brokers_by_method, insert_run, update_run

    # --- Run tracking (Bead 5.3) --------------------------------------------
    total_brokers = await get_all_brokers(db)
    run_id = await insert_run(
        db,
        {
            "total_brokers": len(total_brokers),
            "sent_count": 0,
            "confirmed_count": 0,
            "failed_count": 0,
            "skipped_count": 0,
            "manual_count": 0,
            "status": "running",
        },
    )

    email_results: list[dict[str, Any]] = []
    form_results: list[dict[str, Any]] = []
    manual_brokers: list[dict[str, Any]] = []

    try:
        # --- Stage 1: Email brokers -----------------------------------------
        logger.info("--- Email stage starting ---")
        try:
            from app.engine.email_engine import send_batch

            email_results = await send_batch(config, db)
        except Exception:
            logger.exception("Email stage failed")
            email_results = []

        email_sent = sum(1 for r in email_results if r.get("status") == "sent")
        email_failed = sum(1 for r in email_results if r.get("status") == "failed")
        email_skipped = len(email_results) - email_sent - email_failed
        logger.info(
            "Email stage complete: %d sent, %d failed, %d skipped",
            email_sent,
            email_failed,
            email_skipped,
        )

        # --- Stage 2: Form brokers ------------------------------------------
        logger.info("--- Form stage starting ---")
        try:
            from app.engine.browser_engine import run_form_batch

            form_results = await run_form_batch(config, db)
        except Exception:
            logger.exception("Form stage failed")
            form_results = []

        form_submitted = sum(1 for r in form_results if r.get("status") == "submitted")
        form_failed = sum(1 for r in form_results if r.get("status") == "failed")
        form_skipped = len(form_results) - form_submitted - form_failed
        logger.info(
            "Form stage complete: %d submitted, %d failed, %d skipped",
            form_submitted,
            form_failed,
            form_skipped,
        )

        # --- Stage 3: Manual brokers ----------------------------------------
        logger.info("--- Manual stage starting ---")
        manual_brokers = await get_brokers_by_method(db, "manual")
        manual_names = [
            f"{b.get('name', 'unknown')} ({b.get('opt_out_url', 'no url')})" for b in manual_brokers
        ]
        logger.info(
            "Manual stage: %d brokers require manual opt-out: %s",
            len(manual_brokers),
            ", ".join(manual_names) if manual_names else "none",
        )

        # --- Update run as completed ----------------------------------------
        await update_run(
            db,
            run_id,
            {
                "completed_at": datetime.now(UTC).isoformat(),
                "sent_count": email_sent,
                "confirmed_count": 0,
                "failed_count": email_failed + form_failed,
                "skipped_count": email_skipped + form_skipped,
                "manual_count": len(manual_brokers),
                "status": "completed",
            },
        )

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
        "email": {
            "sent": email_sent,
            "failed": email_failed,
            "skipped": email_skipped,
            "total": len(email_results),
        },
        "form": {
            "submitted": form_submitted,
            "failed": form_failed,
            "skipped": form_skipped,
            "total": len(form_results),
        },
        "manual": [
            {"name": b.get("name"), "opt_out_url": b.get("opt_out_url")} for b in manual_brokers
        ],
    }
