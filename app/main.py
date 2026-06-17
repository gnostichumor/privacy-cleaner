"""FastAPI app entrypoint. Lifespan: init_db + background monitors. Mounts web router."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable
from contextlib import asynccontextmanager

import aiosqlite
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from fastapi import FastAPI

from app.config import Config, get_config_path, get_database_path, load_config
from app.db import init_db
from app.engine.inbox_monitor import monitor_inbox, process_confirmation_queue
from app.engine.job_worker import process_job_queue
from app.logging_config import setup_logging
from app.scheduler import start_scheduler
from app.web.routes import router

logger = logging.getLogger(__name__)

_config: Config | None = None
_db: aiosqlite.Connection | None = None
_scheduler: AsyncIOScheduler | None = None


async def _supervise(coro: Awaitable[None], name: str) -> None:
    """Run a background coroutine, logging any crash instead of leaving an
    unretrieved task exception. Cancellation (graceful shutdown) propagates."""
    try:
        await coro
    except asyncio.CancelledError:
        raise
    except Exception:
        logger.exception("Background task %r crashed", name)


@asynccontextmanager
async def lifespan(application: FastAPI) -> asyncio.AbstractAsyncContextManager[None]:  # type: ignore[name-defined]
    global _config, _db, _scheduler
    _config = load_config(get_config_path())
    setup_logging(_config.options.log_level, _config.options.log_format)
    if not _config.options.dashboard_api_key.get_secret_value():
        logger.warning(
            "Dashboard API is UNAUTHENTICATED — no dashboard_api_key / DASHBOARD_API_KEY "
            "set. Set one before exposing port 8080 beyond localhost."
        )
    _db = await aiosqlite.connect(get_database_path())
    await init_db(_db)
    logger.info("Database initialized")

    stop_event = asyncio.Event()
    tasks = [
        asyncio.create_task(
            _supervise(monitor_inbox(_config, _db, stop_event=stop_event), "inbox-monitor")
        ),
        asyncio.create_task(
            _supervise(
                process_confirmation_queue(_config, _db, stop_event=stop_event),
                "confirmation-processor",
            )
        ),
        asyncio.create_task(
            _supervise(process_job_queue(_config, _db, stop_event=stop_event), "job-worker")
        ),
    ]
    logger.info("Inbox monitor, confirmation processor, and job worker started")

    _scheduler = await start_scheduler(_config, _db)
    logger.info("Monthly scheduler started")

    yield
    # shutdown
    _scheduler.shutdown()
    logger.info("Scheduler stopped")

    stop_event.set()
    await asyncio.gather(*tasks, return_exceptions=True)
    if _db:
        await _db.close()
    logger.info("Application shutdown complete")


app = FastAPI(lifespan=lifespan)
app.include_router(router)


async def get_config() -> Config:
    """FastAPI dependency: returns the loaded config instance."""
    if _config is None:
        msg = "Config not loaded — application not started properly"
        raise RuntimeError(msg)
    return _config


async def get_db() -> aiosqlite.Connection:
    """FastAPI dependency: returns the shared aiosqlite connection."""
    if _db is None:
        msg = "Database not connected — application not started properly"
        raise RuntimeError(msg)
    return _db


def get_scheduler() -> AsyncIOScheduler | None:
    """Return the background scheduler, or None if it hasn't started yet.

    Used by the /readyz probe; returns None (rather than raising) so readiness
    can report the scheduler as not-ready instead of erroring."""
    return _scheduler
