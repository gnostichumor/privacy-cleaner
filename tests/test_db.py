"""Tests for app.db — database schema and CRUD functions."""

import asyncio
from collections.abc import AsyncGenerator
from typing import Any

import aiosqlite
import pytest

from app.db import (
    INDEXES_DDL,
    _validate_actions,
    get_active_job_for_broker,
    get_all_brokers,
    get_audit_records,
    get_broker,
    get_brokers_by_method,
    get_brokers_by_ownership_group,
    get_eligible_brokers,
    get_job,
    get_latest_submission,
    get_metrics,
    get_next_queued_job,
    get_pending_confirmations,
    get_pipeline,
    get_recent_runs,
    get_stats,
    get_submissions_by_broker,
    increment_retry,
    init_db,
    insert_broker,
    insert_brokers,
    insert_confirmation,
    insert_job,
    insert_run,
    insert_submission,
    mark_confirmation_processed,
    mark_job_done,
    mark_job_failed,
    mark_job_running,
    reconcile_run,
    requeue_running_jobs,
    update_run,
    update_submission_status,
)


@pytest.fixture()
async def db() -> AsyncGenerator[aiosqlite.Connection, None]:
    """In-memory database with schema initialized."""
    conn = await aiosqlite.connect(":memory:")
    conn.row_factory = aiosqlite.Row
    await init_db(conn)
    yield conn
    await conn.close()


def _sample_broker(
    name: str = "Acxiom", method: str = "email", **overrides: object
) -> dict[str, Any]:
    """Build a minimal broker dict for testing."""
    broker: dict[str, Any] = {"name": name, "method": method}
    broker.update(overrides)
    return broker


async def _insert_sample_broker(conn: aiosqlite.Connection, **overrides: object) -> int:
    return await insert_broker(conn, _sample_broker(**overrides))  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Schema tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_init_db_creates_all_tables(db: aiosqlite.Connection) -> None:
    tables = ["brokers", "submissions", "confirmation_queue", "runs"]
    for t in tables:
        cursor = await db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (t,)
        )
        assert await cursor.fetchone() is not None, f"Table {t} missing"


@pytest.mark.asyncio
async def test_init_db_creates_all_indexes(db: aiosqlite.Connection) -> None:
    expected = [s.split(" ON ")[0].replace("CREATE INDEX IF NOT EXISTS ", "") for s in INDEXES_DDL]
    cursor = await db.execute("SELECT name FROM sqlite_master WHERE type='index'")
    index_names = {r[0] async for r in cursor}
    for idx in expected:
        assert idx in index_names, f"Index {idx} missing"


# ---------------------------------------------------------------------------
# Broker CRUD
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_insert_broker_roundtrip(db: aiosqlite.Connection) -> None:
    broker = {
        "name": "TestBroker",
        "method": "email",
        "email": "test@example.com",
        "opt_out_url": "https://example.com/optout",
        "ownership_group": "TestGroup",
        "notes": "test note",
        "processing_days": 14,
    }
    rowid = await insert_broker(db, broker)
    assert rowid > 0

    fetched = await get_broker(db, rowid)
    assert fetched is not None
    assert fetched["name"] == "TestBroker"
    assert fetched["method"] == "email"
    assert fetched["email"] == "test@example.com"
    assert fetched["opt_out_url"] == "https://example.com/optout"
    assert fetched["ownership_group"] == "TestGroup"
    assert fetched["notes"] == "test note"
    assert fetched["processing_days"] == 14


@pytest.mark.asyncio
async def test_insert_brokers_batch_returns_correct_count(db: aiosqlite.Connection) -> None:
    brokers = [
        _sample_broker(name="B1", method="email"),
        _sample_broker(name="B2", method="form"),
        _sample_broker(name="B3", method="manual"),
    ]
    count = await insert_brokers(db, brokers)
    assert count == 3


@pytest.mark.asyncio
async def test_insert_broker_ignore_duplicate(db: aiosqlite.Connection) -> None:
    rowid1 = await _insert_sample_broker(db, name="UniqueBroker")
    rowid2 = await _insert_sample_broker(db, name="UniqueBroker")
    assert rowid1 > 0
    assert rowid2 == rowid1  # INSERT OR IGNORE returns existing rowid
    # Only one row exists
    brokers = await get_all_brokers(db)
    assert len(brokers) == 1


@pytest.mark.asyncio
async def test_get_all_brokers_ordered_by_name(db: aiosqlite.Connection) -> None:
    await _insert_sample_broker(db, name="Charlie")
    await _insert_sample_broker(db, name="Alpha")
    await _insert_sample_broker(db, name="Bravo")
    brokers = await get_all_brokers(db)
    assert [b["name"] for b in brokers] == ["Alpha", "Bravo", "Charlie"]


@pytest.mark.asyncio
async def test_get_brokers_by_method(db: aiosqlite.Connection) -> None:
    await _insert_sample_broker(db, name="Email1", method="email")
    await _insert_sample_broker(db, name="Form1", method="form")
    await _insert_sample_broker(db, name="Email2", method="email")
    email_brokers = await get_brokers_by_method(db, "email")
    form_brokers = await get_brokers_by_method(db, "form")
    manual_brokers = await get_brokers_by_method(db, "manual")
    assert len(email_brokers) == 2
    assert len(form_brokers) == 1
    assert len(manual_brokers) == 0


@pytest.mark.asyncio
async def test_get_brokers_by_ownership_group(db: aiosqlite.Connection) -> None:
    await _insert_sample_broker(db, name="PC1", ownership_group="PeopleConnect")
    await _insert_sample_broker(db, name="PC2", ownership_group="PeopleConnect")
    await _insert_sample_broker(db, name="Other", ownership_group="OtherGroup")
    await _insert_sample_broker(db, name="NoneGroup")
    pc = await get_brokers_by_ownership_group(db, "PeopleConnect")
    assert len(pc) == 2
    assert {b["name"] for b in pc} == {"PC1", "PC2"}


# ---------------------------------------------------------------------------
# Eligible brokers (skip logic)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_get_eligible_brokers_includes_never_submitted(db: aiosqlite.Connection) -> None:
    await _insert_sample_broker(db, name="NeverSubmitted", method="email")
    eligible = await get_eligible_brokers(db, "email", 30)
    assert len(eligible) == 1
    assert eligible[0]["name"] == "NeverSubmitted"


@pytest.mark.asyncio
async def test_get_eligible_brokers_excludes_recently_submitted(db: aiosqlite.Connection) -> None:
    bid = await _insert_sample_broker(db, name="AlreadySent", method="email")
    await insert_submission(
        db,
        {
            "broker_id": bid,
            "status": "sent",
            "submitted_at": "2026-06-01T00:00:00",  # recent
        },
    )
    eligible = await get_eligible_brokers(db, "email", 30)
    assert len(eligible) == 0


@pytest.mark.asyncio
async def test_get_eligible_brokers_includes_expired_submissions(db: aiosqlite.Connection) -> None:
    bid = await _insert_sample_broker(db, name="OldSubmission", method="email")
    await insert_submission(
        db,
        {
            "broker_id": bid,
            "status": "sent",
            "submitted_at": "2026-01-01T00:00:00",  # 5+ months ago
        },
    )
    eligible = await get_eligible_brokers(db, "email", 30)
    assert len(eligible) == 1
    assert eligible[0]["name"] == "OldSubmission"


@pytest.mark.asyncio
async def test_get_eligible_brokers_respects_method_filter(db: aiosqlite.Connection) -> None:
    await _insert_sample_broker(db, name="EmailBroker", method="email")
    await _insert_sample_broker(db, name="FormBroker", method="form")
    eligible = await get_eligible_brokers(db, "email", 30)
    assert len(eligible) == 1
    assert eligible[0]["name"] == "EmailBroker"


# ---------------------------------------------------------------------------
# Submission CRUD
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_submission_lifecycle(db: aiosqlite.Connection) -> None:
    bid = await _insert_sample_broker(db, name="TestBroker")

    # Insert
    sid = await insert_submission(
        db,
        {
            "broker_id": bid,
            "status": "sent",
        },
    )
    assert sid > 0

    # Update to confirmed
    await update_submission_status(db, sid, "confirmed")
    subs = await get_submissions_by_broker(db, bid)
    assert len(subs) == 1
    assert subs[0]["status"] == "confirmed"

    # Latest submission
    latest = await get_latest_submission(db, bid)
    assert latest is not None
    assert latest["status"] == "confirmed"


@pytest.mark.asyncio
async def test_update_submission_with_error_message(db: aiosqlite.Connection) -> None:
    bid = await _insert_sample_broker(db, name="FailBroker")
    sid = await insert_submission(db, {"broker_id": bid, "status": "sent"})
    await update_submission_status(db, sid, "failed", error_message="Connection refused")
    latest = await get_latest_submission(db, bid)
    assert latest is not None
    assert latest["status"] == "failed"
    assert latest["error_message"] == "Connection refused"


@pytest.mark.asyncio
async def test_get_latest_submission_none_for_no_submissions(db: aiosqlite.Connection) -> None:
    bid = await _insert_sample_broker(db, name="NoSubBroker")
    latest = await get_latest_submission(db, bid)
    assert latest is None


# ---------------------------------------------------------------------------
# Confirmation Queue CRUD
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_confirmation_queue_lifecycle(db: aiosqlite.Connection) -> None:
    cid = await insert_confirmation(
        db,
        {
            "broker_domain": "spokeo.com",
            "confirmation_link": "https://spokeo.com/confirm/123",
            "email_subject": "Confirm your opt-out",
            "email_from": "no-reply@spokeo.com",
        },
    )
    assert cid > 0

    pending = await get_pending_confirmations(db)
    assert len(pending) == 1
    assert pending[0]["broker_domain"] == "spokeo.com"


@pytest.mark.asyncio
async def test_mark_confirmation_processed(db: aiosqlite.Connection) -> None:
    cid = await insert_confirmation(db, {"broker_domain": "test.com"})
    await mark_confirmation_processed(db, cid, "confirmed")
    pending = await get_pending_confirmations(db)
    assert len(pending) == 0  # no longer pending


@pytest.mark.asyncio
async def test_increment_retry_exhausts_at_3(db: aiosqlite.Connection) -> None:
    cid = await insert_confirmation(db, {"broker_domain": "test.com"})
    await increment_retry(db, cid)  # 1
    await increment_retry(db, cid)  # 2
    await increment_retry(db, cid)  # 3 → exhausted
    pending = await get_pending_confirmations(db)
    assert len(pending) == 0


@pytest.mark.asyncio
async def test_get_pending_excludes_exhausted(db: aiosqlite.Connection) -> None:
    cid = await insert_confirmation(db, {"broker_domain": "test.com"})
    await increment_retry(db, cid)
    await increment_retry(db, cid)
    await increment_retry(db, cid)  # exhausted
    pending = await get_pending_confirmations(db)
    assert len(pending) == 0


# ---------------------------------------------------------------------------
# Run CRUD
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_run_lifecycle(db: aiosqlite.Connection) -> None:
    rid = await insert_run(db, {"total_brokers": 30})
    assert rid > 0

    await update_run(
        db,
        rid,
        {
            "completed_at": "2026-06-01T09:00:00",
            "sent_count": 8,
            "failed_count": 2,
            "skipped_count": 20,
            "status": "completed",
        },
    )

    runs = await get_recent_runs(db, limit=5)
    assert len(runs) == 1
    assert runs[0]["id"] == rid
    assert runs[0]["sent_count"] == 8
    assert runs[0]["failed_count"] == 2
    assert runs[0]["status"] == "completed"


@pytest.mark.asyncio
async def test_get_recent_runs_ordered_by_started_at_desc(db: aiosqlite.Connection) -> None:
    for _ in range(3):
        await insert_run(db, {"total_brokers": 30})
        # brief sleep to ensure different timestamps
        await asyncio.sleep(0.01)

    runs = await get_recent_runs(db, limit=12)
    assert len(runs) == 3
    # newest first
    assert runs[0]["started_at"] >= runs[1]["started_at"] >= runs[2]["started_at"]


@pytest.mark.asyncio
async def test_get_stats_empty_db(db: aiosqlite.Connection) -> None:
    stats = await get_stats(db)
    assert stats["total_brokers"] == 0
    assert stats["sent_this_cycle"] == 0
    assert stats["confirmed"] == 0
    assert stats["pending_manual"] == 0
    assert stats["last_run_at"] is None


@pytest.mark.asyncio
async def test_get_stats_with_data(db: aiosqlite.Connection) -> None:
    await _insert_sample_broker(db, name="E1", method="email")
    await _insert_sample_broker(db, name="F1", method="form")
    await _insert_sample_broker(db, name="M1", method="manual")

    stats = await get_stats(db)
    assert stats["total_brokers"] == 3
    assert stats["pending_manual"] == 1
    assert stats["last_run_at"] is None


# ---------------------------------------------------------------------------
# Pipeline tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_get_pipeline_empty_db(db: aiosqlite.Connection) -> None:
    assert await get_pipeline(db) == []


@pytest.mark.asyncio
async def test_get_pipeline_sorted_by_method_then_name(db: aiosqlite.Connection) -> None:
    await _insert_sample_broker(db, name="Zeta", method="email")
    await _insert_sample_broker(db, name="Alpha", method="email")
    await _insert_sample_broker(db, name="Beta", method="form")
    await _insert_sample_broker(db, name="Gamma", method="manual")

    pipeline = await get_pipeline(db)
    assert [(p["method"], p["name"]) for p in pipeline] == [
        ("email", "Alpha"),
        ("email", "Zeta"),
        ("form", "Beta"),
        ("manual", "Gamma"),
    ]


@pytest.mark.asyncio
async def test_get_pipeline_broker_without_submission_has_null_status(
    db: aiosqlite.Connection,
) -> None:
    await _insert_sample_broker(db, name="NeverSent", method="email", opt_out_url="https://x.test")
    pipeline = await get_pipeline(db)
    assert len(pipeline) == 1
    row = pipeline[0]
    assert row["name"] == "NeverSent"
    assert row["opt_out_url"] == "https://x.test"
    assert row["last_status"] is None
    assert row["last_submitted_at"] is None


@pytest.mark.asyncio
async def test_get_pipeline_reflects_most_recent_submission(db: aiosqlite.Connection) -> None:
    bid = await _insert_sample_broker(db, name="Multi", method="email")
    await insert_submission(
        db, {"broker_id": bid, "status": "sent", "submitted_at": "2026-01-01T00:00:00"}
    )
    await insert_submission(
        db, {"broker_id": bid, "status": "confirmed", "submitted_at": "2026-06-01T00:00:00"}
    )
    pipeline = await get_pipeline(db)
    assert len(pipeline) == 1
    assert pipeline[0]["last_status"] == "confirmed"
    assert pipeline[0]["last_submitted_at"] == "2026-06-01T00:00:00"


@pytest.mark.asyncio
async def test_get_pipeline_exposes_last_error(db: aiosqlite.Connection) -> None:
    bid = await _insert_sample_broker(db, name="Failing", method="form")
    await insert_submission(
        db,
        {
            "broker_id": bid,
            "status": "failed",
            "error_message": "timeout waiting for selector",
            "submitted_at": "2026-06-01T00:00:00",
        },
    )
    pipeline = await get_pipeline(db)
    assert pipeline[0]["last_status"] == "failed"
    assert pipeline[0]["last_error"] == "timeout waiting for selector"


@pytest.mark.asyncio
async def test_get_pipeline_last_error_null_without_submission(db: aiosqlite.Connection) -> None:
    await _insert_sample_broker(db, name="NeverSent", method="email")
    pipeline = await get_pipeline(db)
    assert pipeline[0]["last_error"] is None


@pytest.mark.asyncio
async def test_run_error_detail_stored_and_returned(db: aiosqlite.Connection) -> None:
    rid = await insert_run(db, {"total_brokers": 1})
    await update_run(db, rid, {"status": "failed", "error_detail": "db locked"})
    runs = await get_recent_runs(db, limit=1)
    assert runs[0]["status"] == "failed"
    assert runs[0]["error_detail"] == "db locked"


# ---------------------------------------------------------------------------
# Edge cases
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_get_broker_nonexistent_returns_none(db: aiosqlite.Connection) -> None:
    result = await get_broker(db, 99999)
    assert result is None


@pytest.mark.asyncio
async def test_update_run_ignores_unknown_fields(db: aiosqlite.Connection) -> None:
    rid = await insert_run(db, {"total_brokers": 30})
    await update_run(db, rid, {"nonexistent_field": "value"})  # no-op, no error
    runs = await get_recent_runs(db, limit=1)
    assert runs[0]["status"] == "running"  # unchanged


@pytest.mark.asyncio
async def test_increment_retry_nonexistent_no_error(db: aiosqlite.Connection) -> None:
    # Should not raise
    await increment_retry(db, 99999)


# ---------------------------------------------------------------------------
# Action serialization (Bead 3.0)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_insert_broker_with_list_actions_round_trips(db: aiosqlite.Connection) -> None:
    actions = [
        {"type": "navigate", "value": "https://example.com"},
        {"type": "fill", "selector": "input[name='email']", "value": "{{email}}"},
        {"type": "click", "selector": "button[type='submit']"},
    ]
    bid = await insert_broker(
        db,
        _sample_broker("TestForm", method="form", actions=actions),
    )
    broker = await get_broker(db, bid)
    assert broker is not None
    assert broker["actions"] == actions
    assert isinstance(broker["actions"], list)


@pytest.mark.asyncio
async def test_insert_broker_with_json_string_actions(db: aiosqlite.Connection) -> None:
    import json

    actions = [{"type": "navigate", "value": "https://x.com"}]
    bid = await insert_broker(
        db,
        _sample_broker("JsonBroker", method="form", actions=json.dumps(actions)),
    )
    broker = await get_broker(db, bid)
    assert broker is not None
    assert broker["actions"] == actions
    assert isinstance(broker["actions"], list)


@pytest.mark.asyncio
async def test_insert_broker_with_none_actions(db: aiosqlite.Connection) -> None:
    bid = await insert_broker(
        db,
        _sample_broker("NoActions", method="form", actions=None),
    )
    broker = await get_broker(db, bid)
    assert broker is not None
    assert broker["actions"] == []


@pytest.mark.asyncio
async def test_get_eligible_brokers_returns_list_actions(db: aiosqlite.Connection) -> None:
    actions = [{"type": "navigate", "value": "https://x.com"}]
    await insert_broker(db, _sample_broker("E1", method="form", actions=actions))
    brokers = await get_eligible_brokers(db, "form", 30)
    assert len(brokers) == 1
    assert brokers[0]["actions"] == actions
    assert isinstance(brokers[0]["actions"], list)


@pytest.mark.asyncio
async def test_deserialize_empty_string_actions(db: aiosqlite.Connection) -> None:
    """_deserialize_actions('') should return []."""
    # Insert a broker with actions="" via raw SQL to bypass _serialize_actions
    await db.execute(
        "INSERT INTO brokers (name, method, actions) VALUES (?, ?, ?)",
        ("EmptyActions", "form", ""),
    )
    await db.commit()
    cursor = await db.execute("SELECT id FROM brokers WHERE name = ?", ("EmptyActions",))
    row = await cursor.fetchone()
    assert row is not None
    broker = await get_broker(db, row[0])
    assert broker is not None
    assert broker["actions"] == []


@pytest.mark.asyncio
async def test_get_all_brokers_returns_list_actions(db: aiosqlite.Connection) -> None:
    actions = [{"type": "click", "selector": ".btn"}]
    await insert_broker(db, _sample_broker("A1", method="form", actions=actions))
    brokers = await get_all_brokers(db)
    assert any(b["name"] == "A1" for b in brokers)
    for b in brokers:
        assert isinstance(b.get("actions"), list)


# ---------------------------------------------------------------------------
# Action schema validation
# ---------------------------------------------------------------------------


def test_validate_empty_actions_passes() -> None:
    _validate_actions([])


def test_validate_known_types_pass() -> None:
    _validate_actions(
        [
            {"type": "navigate", "value": "https://example.com"},
            {"type": "fill", "selector": "input", "value": "test"},
            {"type": "click", "selector": "button"},
            {"type": "wait", "value": "1000"},
            {"type": "select_option", "selector": "select", "value": "opt"},
            {"type": "screenshot"},
            {"type": "extract", "selector": ".result a"},
        ]
    )


def test_validate_unknown_type_raises() -> None:
    with pytest.raises(ValueError, match="unknown type"):
        _validate_actions([{"type": "invalid_type"}])


def test_validate_missing_fields_raises() -> None:
    with pytest.raises(ValueError, match="missing required fields"):
        _validate_actions([{"type": "fill", "selector": "input"}])


def test_validate_non_https_navigate_raises() -> None:
    with pytest.raises(ValueError, match="must start with https://"):
        _validate_actions([{"type": "navigate", "value": "http://example.com"}])


def test_validate_selector_too_long_raises() -> None:
    with pytest.raises(ValueError, match="selector exceeds 500"):
        _validate_actions([{"type": "fill", "selector": "x" * 501, "value": "v"}])


def test_validate_wait_without_selector_or_value_raises() -> None:
    with pytest.raises(ValueError, match="must have 'selector' or 'value'"):
        _validate_actions([{"type": "wait"}])


def test_validate_value_too_long_raises() -> None:
    with pytest.raises(ValueError, match="value exceeds 2048"):
        _validate_actions([{"type": "fill", "selector": "x", "value": "v" * 2049}])


@pytest.mark.asyncio
async def test_insert_and_get_job(db: aiosqlite.Connection) -> None:
    bid = await _insert_sample_broker(db, name="JobCo", method="form")
    job_id = await insert_job(db, bid, "form")
    job = await get_job(db, job_id)
    assert job is not None
    assert job["broker_id"] == bid
    assert job["method"] == "form"
    assert job["status"] == "queued"
    assert job["submission_id"] is None
    assert job["error_detail"] is None


@pytest.mark.asyncio
async def test_get_job_missing_returns_none(db: aiosqlite.Connection) -> None:
    assert await get_job(db, 99999) is None


@pytest.mark.asyncio
async def test_get_next_queued_job_fifo(db: aiosqlite.Connection) -> None:
    bid = await _insert_sample_broker(db, name="Q", method="email")
    first = await insert_job(db, bid, "email")
    await insert_job(db, bid, "email")
    nxt = await get_next_queued_job(db)
    assert nxt is not None
    assert nxt["id"] == first  # oldest queued first


@pytest.mark.asyncio
async def test_get_next_queued_job_none_when_empty(db: aiosqlite.Connection) -> None:
    assert await get_next_queued_job(db) is None


@pytest.mark.asyncio
async def test_get_active_job_for_broker(db: aiosqlite.Connection) -> None:
    bid = await _insert_sample_broker(db, name="A", method="form")
    job_id = await insert_job(db, bid, "form")
    active = await get_active_job_for_broker(db, bid)
    assert active is not None and active["id"] == job_id


@pytest.mark.asyncio
async def test_get_active_job_for_broker_none_when_terminal(db: aiosqlite.Connection) -> None:
    bid = await _insert_sample_broker(db, name="Bterm", method="form")
    job_id = await insert_job(db, bid, "form")
    await mark_job_done(db, job_id)
    assert await get_active_job_for_broker(db, bid) is None


@pytest.mark.asyncio
async def test_mark_job_running_sets_started_at(db: aiosqlite.Connection) -> None:
    bid = await _insert_sample_broker(db, name="R", method="email")
    job_id = await insert_job(db, bid, "email")
    await mark_job_running(db, job_id)
    job = await get_job(db, job_id)
    assert job is not None
    assert job["status"] == "running"
    assert job["started_at"] is not None


@pytest.mark.asyncio
async def test_mark_job_done_links_submission(db: aiosqlite.Connection) -> None:
    bid = await _insert_sample_broker(db, name="D", method="email")
    sub_id = await insert_submission(db, {"broker_id": bid, "status": "sent"})
    job_id = await insert_job(db, bid, "email")
    await mark_job_done(db, job_id, submission_id=sub_id)
    job = await get_job(db, job_id)
    assert job is not None
    assert job["status"] == "done"
    assert job["finished_at"] is not None
    assert job["submission_id"] == sub_id


@pytest.mark.asyncio
async def test_mark_job_failed_records_detail(db: aiosqlite.Connection) -> None:
    bid = await _insert_sample_broker(db, name="F", method="form")
    job_id = await insert_job(db, bid, "form")
    await mark_job_failed(db, job_id, "boom")
    job = await get_job(db, job_id)
    assert job is not None
    assert job["status"] == "failed"
    assert job["error_detail"] == "boom"
    assert job["finished_at"] is not None


@pytest.mark.asyncio
async def test_requeue_running_jobs(db: aiosqlite.Connection) -> None:
    bid = await _insert_sample_broker(db, name="RQ", method="email")
    job_id = await insert_job(db, bid, "email")
    await mark_job_running(db, job_id)
    count = await requeue_running_jobs(db)
    assert count == 1
    job = await get_job(db, job_id)
    assert job is not None
    assert job["status"] == "queued"
    assert job["started_at"] is None


@pytest.mark.asyncio
async def test_get_pipeline_includes_active_job_status(db: aiosqlite.Connection) -> None:
    bid = await _insert_sample_broker(db, name="Pjob", method="form")
    await insert_job(db, bid, "form")  # queued
    row = (await get_pipeline(db))[0]
    assert row["active_job_status"] == "queued"


@pytest.mark.asyncio
async def test_get_pipeline_active_job_status_null_when_none(db: aiosqlite.Connection) -> None:
    await _insert_sample_broker(db, name="Pnone", method="form")
    row = (await get_pipeline(db))[0]
    assert row["active_job_status"] is None


# ---------------------------------------------------------------------------
# Metrics
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_get_metrics_empty_db(db: aiosqlite.Connection) -> None:
    metrics = await get_metrics(db)
    assert metrics == {
        "brokers_total": 0,
        "submissions_by_status": {},
        "jobs_by_status": {},
    }


@pytest.mark.asyncio
async def test_get_metrics_counts(db: aiosqlite.Connection) -> None:
    b1 = await _insert_sample_broker(db, name="B1", method="email")
    b2 = await _insert_sample_broker(db, name="B2", method="form")
    await insert_submission(db, {"broker_id": b1, "status": "sent"})
    await insert_submission(db, {"broker_id": b1, "status": "sent"})
    await insert_submission(db, {"broker_id": b2, "status": "failed"})
    await insert_job(db, b2, "form")
    await insert_job(db, b2, "form")

    metrics = await get_metrics(db)
    assert metrics["brokers_total"] == 2
    assert metrics["submissions_by_status"] == {"sent": 2, "failed": 1}
    assert metrics["jobs_by_status"] == {"queued": 2}


@pytest.mark.asyncio
async def test_insert_job_with_run_id(db: aiosqlite.Connection) -> None:
    rid = await insert_run(db, {"total_brokers": 1})
    bid = await _insert_sample_broker(db, name="RJ", method="email")
    job_id = await insert_job(db, bid, "email", run_id=rid)
    job = await get_job(db, job_id)
    assert job is not None
    assert job["run_id"] == rid


@pytest.mark.asyncio
async def test_insert_job_defaults_run_id_none(db: aiosqlite.Connection) -> None:
    bid = await _insert_sample_broker(db, name="RJ2", method="form")
    job_id = await insert_job(db, bid, "form")
    job = await get_job(db, job_id)
    assert job is not None
    assert job["run_id"] is None


@pytest.mark.asyncio
async def test_reconcile_run_counts_and_completion(db: aiosqlite.Connection) -> None:
    rid = await insert_run(db, {"total_brokers": 3})
    b1 = await _insert_sample_broker(db, name="rr1", method="email")
    b2 = await _insert_sample_broker(db, name="rr2", method="form")
    b3 = await _insert_sample_broker(db, name="rr3", method="form")

    s1 = await insert_submission(db, {"broker_id": b1, "status": "sent"})
    j1 = await insert_job(db, b1, "email", run_id=rid)
    await mark_job_done(db, j1, submission_id=s1)

    s2 = await insert_submission(db, {"broker_id": b2, "status": "skipped"})
    j2 = await insert_job(db, b2, "form", run_id=rid)
    await mark_job_done(db, j2, submission_id=s2)

    j3 = await insert_job(db, b3, "form", run_id=rid)
    await mark_job_failed(db, j3, "boom")

    j4 = await insert_job(db, b1, "email", run_id=rid)  # still queued

    await reconcile_run(db, rid)
    run = (await get_recent_runs(db, limit=1))[0]
    assert run["sent_count"] == 1
    assert run["skipped_count"] == 1
    assert run["failed_count"] == 1
    assert run["status"] == "running"  # j4 still pending

    await mark_job_done(db, j4, submission_id=None)
    await reconcile_run(db, rid)
    run = (await get_recent_runs(db, limit=1))[0]
    assert run["status"] == "completed"
    assert run["completed_at"] is not None


@pytest.mark.asyncio
async def test_reconcile_run_does_not_resurrect_failed_run(db: aiosqlite.Connection) -> None:
    rid = await insert_run(db, {"total_brokers": 0})
    await update_run(db, rid, {"status": "failed", "error_detail": "setup boom"})
    await reconcile_run(db, rid)  # no jobs → would otherwise complete
    run = (await get_recent_runs(db, limit=1))[0]
    assert run["status"] == "failed"


@pytest.mark.asyncio
async def test_get_audit_records_joins_evidence(db: aiosqlite.Connection) -> None:
    bid = await _insert_sample_broker(
        db, name="AuditCo", method="email", opt_out_url="https://a.test/optout"
    )
    sid = await insert_submission(
        db,
        {
            "broker_id": bid,
            "status": "sent",
            "submitted_at": "2026-06-01T00:00:00",
        },
    )
    await insert_confirmation(
        db,
        {
            "submission_id": sid,
            "broker_domain": "a.test",
            "confirmation_link": "https://a.test/confirm?t=abc",
        },
    )

    records = await get_audit_records(db)
    assert len(records) == 1
    rec = records[0]
    assert rec["broker_name"] == "AuditCo"
    assert rec["method"] == "email"
    assert rec["status"] == "sent"
    assert rec["submitted_at"] == "2026-06-01T00:00:00"
    assert rec["confirmation_link"] == "https://a.test/confirm?t=abc"
    assert rec["opt_out_url"] == "https://a.test/optout"


@pytest.mark.asyncio
async def test_get_audit_records_empty(db: aiosqlite.Connection) -> None:
    assert await get_audit_records(db) == []


@pytest.mark.asyncio
async def test_insert_submission_with_sent_content(db: aiosqlite.Connection) -> None:
    bid = await _insert_sample_broker(db, name="SC", method="email")
    sid = await insert_submission(
        db, {"broker_id": bid, "status": "sent", "sent_content": "Subject: X\n\nbody text"}
    )
    cur = await db.execute("SELECT sent_content FROM submissions WHERE id = ?", (sid,))
    row = await cur.fetchone()
    assert tuple(row)[0] == "Subject: X\n\nbody text"


@pytest.mark.asyncio
async def test_get_audit_records_includes_sent_content(db: aiosqlite.Connection) -> None:
    bid = await _insert_sample_broker(db, name="SC2", method="email")
    await insert_submission(
        db,
        {
            "broker_id": bid,
            "status": "sent",
            "sent_content": "hello body",
            "submitted_at": "2026-06-01T00:00:00",
        },
    )
    rec = (await get_audit_records(db))[0]
    assert rec["sent_content"] == "hello body"
