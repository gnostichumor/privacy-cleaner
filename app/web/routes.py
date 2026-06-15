"""FastAPI APIRouter: dashboard routes and API endpoints.

All API routes are async and read/write the shared aiosqlite connection that
``app.main`` owns. The DB and config dependencies are resolved lazily (inside
``get_db_conn`` / ``get_app_config``) to avoid a circular import with
``app.main``, which imports ``router`` from this module at startup.
"""

from __future__ import annotations

from typing import Annotated, Any

import aiosqlite
from fastapi import APIRouter, Depends, HTTPException

from app.db import (
    get_brokers_by_method,
    get_pipeline,
    get_recent_runs,
    get_stats,
)

router = APIRouter()


async def get_db_conn() -> aiosqlite.Connection:
    """Dependency: the shared aiosqlite connection from app.main."""
    from app.main import get_db

    return await get_db()


DbConn = Annotated[aiosqlite.Connection, Depends(get_db_conn)]


@router.get("/health")
async def health() -> dict[str, str]:
    """Liveness probe."""
    return {"status": "ok"}


@router.get("/api/stats")
async def api_stats(conn: DbConn) -> dict[str, Any]:
    """Dashboard stats bar: totals, sent this cycle, confirmed, pending manual."""
    try:
        return await get_stats(conn)
    except Exception as exc:  # noqa: BLE001 — surface DB failures as 500
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.get("/api/pipeline")
async def api_pipeline(
    conn: DbConn,
) -> list[dict[str, Any]]:
    """Full broker pipeline with each broker's latest submission status."""
    try:
        return await get_pipeline(conn)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.get("/api/manual")
async def api_manual(
    conn: DbConn,
) -> list[dict[str, Any]]:
    """Manual-required brokers, projected for the sidebar list."""
    try:
        brokers = await get_brokers_by_method(conn, "manual")
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return [
        {
            "broker_id": b["id"],
            "name": b["name"],
            "opt_out_url": b.get("opt_out_url"),
            "notes": b.get("notes"),
        }
        for b in brokers
    ]


@router.get("/api/runs")
async def api_runs(
    conn: DbConn,
) -> list[dict[str, Any]]:
    """Run history: the last 12 runs, newest first, keyed by run_id."""
    try:
        runs = await get_recent_runs(conn, limit=12)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return [{**r, "run_id": r.pop("id")} for r in runs]
