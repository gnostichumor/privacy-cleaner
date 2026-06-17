"""FastAPI APIRouter: dashboard routes and API endpoints.

All API routes are async and read/write the shared aiosqlite connection that
``app.main`` owns. The DB and config dependencies are resolved lazily (inside
``get_db_conn`` / ``get_app_config``) to avoid a circular import with
``app.main``, which imports ``router`` from this module at startup.
"""

from __future__ import annotations

import csv
import io
import secrets
from pathlib import Path
from typing import Annotated, Any

import aiosqlite
from fastapi import APIRouter, Depends, Header, HTTPException, Response
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse

from app.config import Config
from app.db import (
    get_active_job_for_broker,
    get_audit_records,
    get_broker,
    get_brokers_by_method,
    get_job,
    get_latest_submission,
    get_metrics,
    get_pipeline,
    get_recent_runs,
    get_stats,
    insert_job,
    update_submission_status,
)

_AUDIT_FIELDS = [
    "broker_name",
    "method",
    "opt_out_url",
    "status",
    "submitted_at",
    "confirmed_at",
    "error_message",
    "run_id",
    "confirmation_link",
    "sent_content",
]

router = APIRouter()


async def get_db_conn() -> aiosqlite.Connection:
    """Dependency: the shared aiosqlite connection from app.main."""
    from app.main import get_db

    return await get_db()


async def get_app_config() -> Config:
    """Dependency: the loaded Config from app.main."""
    from app.main import get_config

    return await get_config()


DbConn = Annotated[aiosqlite.Connection, Depends(get_db_conn)]
AppConfig = Annotated[Config, Depends(get_app_config)]


async def require_api_key(
    config: AppConfig,
    x_api_key: Annotated[str | None, Header()] = None,
) -> None:
    """Guard all /api/* routes. If no key is configured, auth is disabled;
    otherwise the request must present a matching ``X-API-Key`` header."""
    expected = config.options.dashboard_api_key.get_secret_value()
    if not expected:
        return
    if not x_api_key or not secrets.compare_digest(x_api_key, expected):
        raise HTTPException(status_code=401, detail="Invalid or missing API key")


RequireApiKey = Depends(require_api_key)

_STATIC_DIR = Path(__file__).parent / "static"


@router.get("/")
async def dashboard() -> FileResponse:
    """Serve the single-page dashboard."""
    index = _STATIC_DIR / "index.html"
    if not index.is_file():
        raise HTTPException(status_code=404, detail="Dashboard not found")
    return FileResponse(index, media_type="text/html")


@router.get("/health")
async def health() -> dict[str, str]:
    """Shallow liveness probe — the process is up. No external dependencies."""
    return {"status": "ok"}


@router.get("/readyz")
async def readyz() -> JSONResponse:
    """Deep readiness probe: the app can serve traffic only if the DB answers
    and the background scheduler is running. Returns 503 (not 500) when a
    dependency is down, so orchestrators can distinguish not-ready from crashed.
    Left unauthenticated like /health so probes need no API key."""
    from app.main import get_scheduler

    checks: dict[str, str] = {}

    try:
        from app.main import get_db

        conn = await get_db()
        await conn.execute("SELECT 1")
        checks["database"] = "ok"
    except Exception:  # noqa: BLE001 — any failure means "not ready"
        checks["database"] = "error"

    scheduler = get_scheduler()
    checks["scheduler"] = "ok" if scheduler is not None and scheduler.running else "error"

    ready = all(state == "ok" for state in checks.values())
    return JSONResponse(
        status_code=200 if ready else 503,
        content={"status": "ready" if ready else "not_ready", "checks": checks},
    )


def _render_metrics(metrics: dict[str, Any]) -> str:
    """Render the metrics dict as Prometheus text exposition (version 0.0.4).

    Pure function so it can be unit-tested directly. Emits one HELP/TYPE block
    per metric family, then one sample line per status key present.
    """
    lines: list[str] = [
        "# HELP privacy_cleaner_brokers_total Total brokers configured.",
        "# TYPE privacy_cleaner_brokers_total gauge",
        f"privacy_cleaner_brokers_total {metrics['brokers_total']}",
        "# HELP privacy_cleaner_submissions_total Submissions by status.",
        "# TYPE privacy_cleaner_submissions_total gauge",
    ]
    for status, count in metrics["submissions_by_status"].items():
        lines.append(f'privacy_cleaner_submissions_total{{status="{status}"}} {count}')
    lines += [
        "# HELP privacy_cleaner_jobs_total Background jobs by status.",
        "# TYPE privacy_cleaner_jobs_total gauge",
    ]
    for status, count in metrics["jobs_by_status"].items():
        lines.append(f'privacy_cleaner_jobs_total{{status="{status}"}} {count}')
    return "\n".join(lines) + "\n"


@router.get("/metrics")
async def metrics(conn: DbConn) -> PlainTextResponse:
    """Prometheus-style operational counters in text exposition format.

    Intentionally left unauthenticated (like /health and /readyz) so scrapers
    need no API key; the dashboard port binds to loopback by default, so this
    is not exposed publicly.
    """
    data = await get_metrics(conn)
    return PlainTextResponse(
        content=_render_metrics(data),
        media_type="text/plain; version=0.0.4",
    )


@router.get("/api/stats", dependencies=[RequireApiKey])
async def api_stats(conn: DbConn) -> dict[str, Any]:
    """Dashboard stats bar: totals, sent this cycle, confirmed, pending manual."""
    try:
        return await get_stats(conn)
    except Exception as exc:  # noqa: BLE001 — surface DB failures as 500
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.get("/api/pipeline", dependencies=[RequireApiKey])
async def api_pipeline(
    conn: DbConn,
) -> list[dict[str, Any]]:
    """Full broker pipeline with each broker's latest submission status."""
    try:
        return await get_pipeline(conn)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.get("/api/manual", dependencies=[RequireApiKey])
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


@router.get("/api/runs", dependencies=[RequireApiKey])
async def api_runs(
    conn: DbConn,
) -> list[dict[str, Any]]:
    """Run history: the last 12 runs, newest first, keyed by run_id."""
    try:
        runs = await get_recent_runs(conn, limit=12)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    for r in runs:
        r["run_id"] = r.pop("id")
    return runs


@router.get("/api/audit", dependencies=[RequireApiKey])
async def api_audit(conn: DbConn) -> list[dict[str, Any]]:
    """Proof-of-opt-out evidence: one row per submission joined to its broker
    and confirmation link, newest first."""
    try:
        return await get_audit_records(conn)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.get("/api/audit.csv", dependencies=[RequireApiKey])
async def api_audit_csv(conn: DbConn) -> Response:
    """The same audit evidence as a downloadable CSV (always includes a header row)."""
    try:
        records = await get_audit_records(conn)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=_AUDIT_FIELDS)
    writer.writeheader()
    writer.writerows(records)
    return Response(
        content=buf.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=audit.csv"},
    )


@router.post("/api/submit/{broker_id}", dependencies=[RequireApiKey])
async def api_submit(broker_id: int, conn: DbConn) -> JSONResponse:
    """Enqueue a broker's opt-out as a background job. Returns 202 with the job id.
    Manual brokers are rejected (400). If an active job already exists for the
    broker, that job is returned instead of enqueuing a duplicate."""
    broker = await get_broker(conn, broker_id)
    if broker is None:
        raise HTTPException(status_code=404, detail=f"Broker {broker_id} not found")

    method = broker.get("method")
    if method == "manual":
        raise HTTPException(status_code=400, detail="Manual brokers cannot be automated")
    if method not in ("email", "form"):
        raise HTTPException(status_code=400, detail=f"Unsupported method: {method}")

    existing = await get_active_job_for_broker(conn, broker_id)
    if existing is not None:
        return JSONResponse(
            status_code=202,
            content={"job_id": existing["id"], "status": existing["status"]},
        )

    job_id = await insert_job(conn, broker_id, method)
    return JSONResponse(status_code=202, content={"job_id": job_id, "status": "queued"})


@router.get("/api/jobs/{job_id}", dependencies=[RequireApiKey])
async def api_job(job_id: int, conn: DbConn) -> dict[str, Any]:
    """Return a single job's status for dashboard polling."""
    job = await get_job(conn, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"Job {job_id} not found")
    return job


@router.post("/api/confirm/{broker_id}", dependencies=[RequireApiKey])
async def api_confirm(broker_id: int, conn: DbConn) -> dict[str, Any]:
    """Mark a broker's latest submission confirmed ("Mark Done"). 404 if the
    broker has no submission to confirm."""
    submission = await get_latest_submission(conn, broker_id)
    if submission is None:
        raise HTTPException(
            status_code=404, detail=f"No submission to confirm for broker {broker_id}"
        )
    try:
        await update_submission_status(conn, submission["id"], "confirmed")
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return {"broker_id": broker_id, "status": "confirmed"}
