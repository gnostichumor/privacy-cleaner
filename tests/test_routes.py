"""Tests for app.web.routes — dashboard API and action endpoints.

Uses httpx.AsyncClient + ASGITransport so the app and the in-memory aiosqlite
connection share one event loop. Lifespan is bypassed (we set app.main._db /
._config directly) to avoid the real DB file and background tasks.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator

import aiosqlite
import pytest
from httpx import ASGITransport, AsyncClient

import app.main as main_mod
import app.web.routes as routes_mod
from app.config import Address, Config, EmailConfig, OptionsConfig, ProfileConfig
from app.db import init_db, insert_broker, insert_run, insert_submission


def _make_config(*, dry_run: bool = True) -> Config:
    return Config(
        profile=ProfileConfig(
            first_name="T",
            last_name="U",
            email="t@t.com",
            addresses=[Address(street="S", city="C", state="ST", zip="Z")],
        ),
        email=EmailConfig(smtp_host="localhost", smtp_port=587),
        options=OptionsConfig(dry_run=dry_run),
    )


@pytest.fixture()
async def client_db() -> AsyncGenerator[tuple[AsyncClient, aiosqlite.Connection], None]:
    conn = await aiosqlite.connect(":memory:")
    conn.row_factory = aiosqlite.Row
    await init_db(conn)

    saved_db, saved_config = main_mod._db, main_mod._config
    main_mod._db = conn
    main_mod._config = _make_config()

    transport = ASGITransport(app=main_mod.app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client, conn

    main_mod._db = saved_db
    main_mod._config = saved_config
    await conn.close()


# ---------------------------------------------------------------------------
# Read routes
# ---------------------------------------------------------------------------


async def test_health(client_db: tuple[AsyncClient, aiosqlite.Connection]) -> None:
    client, _ = client_db
    resp = await client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


async def test_stats_empty_db(client_db: tuple[AsyncClient, aiosqlite.Connection]) -> None:
    client, _ = client_db
    resp = await client.get("/api/stats")
    assert resp.status_code == 200
    assert resp.json() == {
        "total_brokers": 0,
        "sent_this_cycle": 0,
        "confirmed": 0,
        "pending_manual": 0,
        "last_run_at": None,
    }


async def test_pipeline_sorted_and_projected(
    client_db: tuple[AsyncClient, aiosqlite.Connection],
) -> None:
    client, conn = client_db
    await insert_broker(conn, {"name": "Zeta", "method": "email"})
    await insert_broker(conn, {"name": "Alpha", "method": "email"})
    await insert_broker(conn, {"name": "Beta", "method": "form"})

    resp = await client.get("/api/pipeline")
    assert resp.status_code == 200
    rows = resp.json()
    assert [(r["method"], r["name"]) for r in rows] == [
        ("email", "Alpha"),
        ("email", "Zeta"),
        ("form", "Beta"),
    ]
    assert set(rows[0].keys()) == {
        "broker_id",
        "name",
        "method",
        "opt_out_url",
        "last_status",
        "last_submitted_at",
        "last_error",
        "active_job_status",
    }


async def test_manual_returns_only_manual(
    client_db: tuple[AsyncClient, aiosqlite.Connection],
) -> None:
    client, conn = client_db
    await insert_broker(conn, {"name": "E1", "method": "email"})
    await insert_broker(
        conn,
        {
            "name": "M1",
            "method": "manual",
            "opt_out_url": "https://m1.test",
            "notes": "mail a form",
        },
    )

    resp = await client.get("/api/manual")
    assert resp.status_code == 200
    data = resp.json()
    assert len(data) == 1
    assert data[0] == {
        "broker_id": data[0]["broker_id"],
        "name": "M1",
        "opt_out_url": "https://m1.test",
        "notes": "mail a form",
    }


async def test_runs_newest_first_keyed_run_id(
    client_db: tuple[AsyncClient, aiosqlite.Connection],
) -> None:
    client, conn = client_db
    for _ in range(15):
        await insert_run(conn, {"total_brokers": 30})

    resp = await client.get("/api/runs")
    assert resp.status_code == 200
    runs = resp.json()
    assert len(runs) == 12  # capped
    assert "run_id" in runs[0]
    assert "id" not in runs[0]
    assert runs[0]["started_at"] >= runs[-1]["started_at"]


# ---------------------------------------------------------------------------
# Action routes
# ---------------------------------------------------------------------------


async def test_submit_enqueues_job(
    client_db: tuple[AsyncClient, aiosqlite.Connection],
) -> None:
    client, conn = client_db
    bid = await insert_broker(conn, {"name": "F1", "method": "form", "actions": []})

    resp = await client.post(f"/api/submit/{bid}")
    assert resp.status_code == 202
    body = resp.json()
    assert body["status"] == "queued"
    assert isinstance(body["job_id"], int)


async def test_submit_dedups_active_job(
    client_db: tuple[AsyncClient, aiosqlite.Connection],
) -> None:
    client, conn = client_db
    bid = await insert_broker(conn, {"name": "F2", "method": "form", "actions": []})

    first = (await client.post(f"/api/submit/{bid}")).json()["job_id"]
    second = (await client.post(f"/api/submit/{bid}")).json()
    assert second["job_id"] == first  # no duplicate enqueue


async def test_submit_manual_broker_rejected(
    client_db: tuple[AsyncClient, aiosqlite.Connection],
) -> None:
    client, conn = client_db
    bid = await insert_broker(conn, {"name": "M1", "method": "manual"})

    resp = await client.post(f"/api/submit/{bid}")
    assert resp.status_code == 400
    assert "Manual" in resp.json()["detail"]


async def test_submit_missing_broker_404(
    client_db: tuple[AsyncClient, aiosqlite.Connection],
) -> None:
    client, _ = client_db
    resp = await client.post("/api/submit/99999")
    assert resp.status_code == 404


async def test_confirm_marks_latest_submission(
    client_db: tuple[AsyncClient, aiosqlite.Connection],
) -> None:
    client, conn = client_db
    bid = await insert_broker(conn, {"name": "E1", "method": "email"})
    sid = await insert_submission(conn, {"broker_id": bid, "status": "sent"})

    resp = await client.post(f"/api/confirm/{bid}")
    assert resp.status_code == 200
    assert resp.json() == {"broker_id": bid, "status": "confirmed"}

    cursor = await conn.execute("SELECT status FROM submissions WHERE id = ?", (sid,))
    row = await cursor.fetchone()
    assert row[0] == "confirmed"


async def test_confirm_without_submission_404(
    client_db: tuple[AsyncClient, aiosqlite.Connection],
) -> None:
    client, conn = client_db
    bid = await insert_broker(conn, {"name": "E1", "method": "email"})

    resp = await client.post(f"/api/confirm/{bid}")
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# Root route + error handling
# ---------------------------------------------------------------------------


async def test_root_serves_html(client_db: tuple[AsyncClient, aiosqlite.Connection]) -> None:
    client, _ = client_db
    resp = await client.get("/")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/html")


async def test_db_error_returns_500(
    client_db: tuple[AsyncClient, aiosqlite.Connection],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, _ = client_db

    async def _boom(_conn: aiosqlite.Connection) -> dict[str, object]:
        msg = "db exploded"
        raise RuntimeError(msg)

    monkeypatch.setattr(routes_mod, "get_stats", _boom)
    resp = await client.get("/api/stats")
    assert resp.status_code == 500
    assert "db exploded" in resp.json()["detail"]


# ---------------------------------------------------------------------------
# API key authentication
# ---------------------------------------------------------------------------


async def test_api_open_when_no_key_configured(
    client_db: tuple[AsyncClient, aiosqlite.Connection],
) -> None:
    # Default fixture config has no dashboard_api_key -> auth disabled.
    client, _ = client_db
    assert (await client.get("/api/stats")).status_code == 200


async def test_api_requires_key_when_configured(
    client_db: tuple[AsyncClient, aiosqlite.Connection],
) -> None:
    from pydantic import SecretStr

    client, _ = client_db
    main_mod._config.options.dashboard_api_key = SecretStr("s3cret")  # type: ignore[union-attr]

    # No header -> 401
    assert (await client.get("/api/stats")).status_code == 401
    # Wrong key -> 401
    assert (await client.get("/api/stats", headers={"X-API-Key": "nope"})).status_code == 401
    # Correct key -> 200
    assert (await client.get("/api/stats", headers={"X-API-Key": "s3cret"})).status_code == 200
    # Health stays open regardless.
    assert (await client.get("/health")).status_code == 200


async def test_submit_requires_key_when_configured(
    client_db: tuple[AsyncClient, aiosqlite.Connection],
) -> None:
    from pydantic import SecretStr

    client, conn = client_db
    main_mod._config.options.dashboard_api_key = SecretStr("s3cret")  # type: ignore[union-attr]
    bid = await insert_broker(conn, {"name": "E1", "method": "email"})

    assert (await client.post(f"/api/submit/{bid}")).status_code == 401
    assert (
        await client.post(f"/api/submit/{bid}", headers={"X-API-Key": "s3cret"})
    ).status_code == 202


async def test_get_job_returns_status(
    client_db: tuple[AsyncClient, aiosqlite.Connection],
) -> None:
    client, conn = client_db
    bid = await insert_broker(conn, {"name": "FormCo", "method": "form", "actions": []})
    job_id = (await client.post(f"/api/submit/{bid}")).json()["job_id"]
    resp = await client.get(f"/api/jobs/{job_id}")
    assert resp.status_code == 200
    body = resp.json()
    assert body["id"] == job_id
    assert body["status"] == "queued"
    assert body["broker_id"] == bid


async def test_get_job_404_when_missing(
    client_db: tuple[AsyncClient, aiosqlite.Connection],
) -> None:
    client, _conn = client_db
    resp = await client.get("/api/jobs/99999")
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# Metrics endpoint
# ---------------------------------------------------------------------------


def test_render_metrics_exposition() -> None:
    body = routes_mod._render_metrics(
        {
            "brokers_total": 3,
            "submissions_by_status": {"sent": 2, "failed": 1},
            "jobs_by_status": {"queued": 1},
        }
    )
    assert "# HELP privacy_cleaner_brokers_total Total brokers configured." in body
    assert "# TYPE privacy_cleaner_brokers_total gauge" in body
    assert "privacy_cleaner_brokers_total 3" in body
    assert 'privacy_cleaner_submissions_total{status="sent"} 2' in body
    assert 'privacy_cleaner_submissions_total{status="failed"} 1' in body
    assert 'privacy_cleaner_jobs_total{status="queued"} 1' in body
    # Each HELP/TYPE block appears exactly once.
    assert body.count("# TYPE privacy_cleaner_submissions_total gauge") == 1
    assert body.endswith("\n")


async def test_metrics_returns_prometheus_text(
    client_db: tuple[AsyncClient, aiosqlite.Connection],
) -> None:
    client, conn = client_db
    await insert_broker(conn, {"name": "E1", "method": "email"})
    await insert_broker(conn, {"name": "E2", "method": "form"})

    resp = await client.get("/metrics")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/plain")
    assert "privacy_cleaner_brokers_total 2" in resp.text


async def test_metrics_open_without_key_when_configured(
    client_db: tuple[AsyncClient, aiosqlite.Connection],
) -> None:
    from pydantic import SecretStr

    client, _ = client_db
    main_mod._config.options.dashboard_api_key = SecretStr("s3cret")  # type: ignore[union-attr]

    # /metrics stays open for scrapers even when an API key is configured.
    assert (await client.get("/metrics")).status_code == 200


async def test_audit_json(client_db: tuple[AsyncClient, aiosqlite.Connection]) -> None:
    client, conn = client_db
    bid = await insert_broker(
        conn, {"name": "AC", "method": "email", "opt_out_url": "https://a.test/o"}
    )
    await insert_submission(
        conn, {"broker_id": bid, "status": "sent", "submitted_at": "2026-06-01T00:00:00"}
    )
    resp = await client.get("/api/audit")
    assert resp.status_code == 200
    rows = resp.json()
    assert rows[0]["broker_name"] == "AC"
    assert rows[0]["status"] == "sent"
    assert rows[0]["opt_out_url"] == "https://a.test/o"


async def test_audit_csv(client_db: tuple[AsyncClient, aiosqlite.Connection]) -> None:
    client, conn = client_db
    bid = await insert_broker(conn, {"name": "AC", "method": "email"})
    await insert_submission(conn, {"broker_id": bid, "status": "sent"})
    resp = await client.get("/api/audit.csv")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/csv")
    assert "attachment" in resp.headers.get("content-disposition", "")
    body = resp.text
    assert "broker_name" in body.splitlines()[0]  # header row
    assert "AC" in body


async def test_audit_requires_key_when_configured(
    client_db: tuple[AsyncClient, aiosqlite.Connection],
) -> None:
    from pydantic import SecretStr

    client, conn = client_db
    main_mod._config.options.dashboard_api_key = SecretStr("s3cret")  # type: ignore[union-attr]
    bid = await insert_broker(conn, {"name": "AC", "method": "email"})
    await insert_submission(conn, {"broker_id": bid, "status": "sent"})

    assert (await client.get("/api/audit")).status_code == 401
    assert (await client.get("/api/audit.csv")).status_code == 401
    assert (await client.get("/api/audit", headers={"X-API-Key": "s3cret"})).status_code == 200


async def test_audit_includes_sent_content(
    client_db: tuple[AsyncClient, aiosqlite.Connection],
) -> None:
    client, conn = client_db
    bid = await insert_broker(conn, {"name": "SC", "method": "email"})
    await insert_submission(
        conn, {"broker_id": bid, "status": "sent", "sent_content": "Subject: X\n\nbody text"}
    )
    rows = (await client.get("/api/audit")).json()
    assert rows[0]["sent_content"] == "Subject: X\n\nbody text"

    csv_text = (await client.get("/api/audit.csv")).text
    assert "sent_content" in csv_text.splitlines()[0]  # CSV header column
