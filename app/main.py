"""FastAPI app entrypoint. Lifespan: init_db on startup. Mounts web router."""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager

import aiosqlite
from fastapi import FastAPI

from app.config import Config, load_config
from app.db import init_db
from app.web.routes import router

logger = logging.getLogger(__name__)

_config: Config | None = None
_db: aiosqlite.Connection | None = None


@asynccontextmanager
async def lifespan(application: FastAPI) -> asyncio.AbstractAsyncContextManager[None]:  # type: ignore[name-defined]
    global _config, _db
    config_path = "/app/config.yaml"
    _config = load_config(config_path)
    _db = await aiosqlite.connect("/app/state.db")
    await init_db(_db)
    logger.info("Database initialized")
    yield
    # shutdown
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
