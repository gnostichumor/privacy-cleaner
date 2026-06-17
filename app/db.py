"""Async SQLite layer: DDL, CRUD for brokers/submissions/confirmation_queue/runs."""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from typing import Any

import aiosqlite

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# DDL
# ---------------------------------------------------------------------------

BROKERS_DDL = """
CREATE TABLE IF NOT EXISTS brokers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    method TEXT NOT NULL CHECK(method IN ('email','form','manual')),
    email TEXT,
    opt_out_url TEXT,
    ownership_group TEXT,
    suppression_url TEXT,
    email_fallback TEXT,
    requires_profile_url INTEGER DEFAULT 0,
    requires_captcha INTEGER DEFAULT 0,
    requires_email_confirmation INTEGER DEFAULT 0,
    requires_id_verification INTEGER DEFAULT 0,
    requires_phone_verification INTEGER DEFAULT 0,
    captcha_solvable INTEGER DEFAULT 0,
    processing_days INTEGER,
    preferred_template TEXT,
    notes TEXT,
    actions TEXT,
    created_at TEXT DEFAULT (datetime('now')),
    updated_at TEXT DEFAULT (datetime('now'))
);
"""

SUBMISSIONS_DDL = """
CREATE TABLE IF NOT EXISTS submissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    broker_id INTEGER NOT NULL REFERENCES brokers(id),
    status TEXT NOT NULL CHECK(status IN ('pending','sent','submitted','confirmed','failed','skipped')),
    error_message TEXT,
    submitted_at TEXT DEFAULT (datetime('now')),
    confirmed_at TEXT,
    run_id INTEGER REFERENCES runs(id),
    sent_content TEXT
);
"""

CONFIRMATION_QUEUE_DDL = """
CREATE TABLE IF NOT EXISTS confirmation_queue (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    submission_id INTEGER REFERENCES submissions(id),
    broker_domain TEXT NOT NULL,
    confirmation_link TEXT,
    email_subject TEXT,
    email_from TEXT,
    received_at TEXT DEFAULT (datetime('now')),
    processed INTEGER DEFAULT 0,
    retry_count INTEGER DEFAULT 0,
    status TEXT DEFAULT 'pending' CHECK(status IN ('pending','confirmed','failed','exhausted'))
);
"""

RUNS_DDL = """
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at TEXT DEFAULT (datetime('now')),
    completed_at TEXT,
    total_brokers INTEGER,
    sent_count INTEGER DEFAULT 0,
    confirmed_count INTEGER DEFAULT 0,
    failed_count INTEGER DEFAULT 0,
    skipped_count INTEGER DEFAULT 0,
    manual_count INTEGER DEFAULT 0,
    status TEXT DEFAULT 'running' CHECK(status IN ('running','completed','failed')),
    error_detail TEXT
);
"""

JOBS_DDL = """
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    broker_id INTEGER NOT NULL REFERENCES brokers(id),
    method TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued'
        CHECK(status IN ('queued','running','done','failed')),
    created_at TEXT DEFAULT (datetime('now')),
    started_at TEXT,
    finished_at TEXT,
    error_detail TEXT,
    submission_id INTEGER REFERENCES submissions(id),
    run_id INTEGER REFERENCES runs(id)
);
"""

INDEXES_DDL = [
    "CREATE INDEX IF NOT EXISTS idx_submissions_broker ON submissions(broker_id);",
    "CREATE INDEX IF NOT EXISTS idx_submissions_status ON submissions(status);",
    "CREATE INDEX IF NOT EXISTS idx_confirmation_queue_status ON confirmation_queue(status);",
    "CREATE INDEX IF NOT EXISTS idx_runs_started ON runs(started_at);",
    "CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status);",
]


async def init_db(conn: aiosqlite.Connection) -> None:
    """Create all tables and indexes if they do not exist."""
    for ddl in [BROKERS_DDL, SUBMISSIONS_DDL, CONFIRMATION_QUEUE_DDL, RUNS_DDL, JOBS_DDL]:
        await conn.execute(ddl)
    for ddl in INDEXES_DDL:
        await conn.execute(ddl)
    await conn.commit()
    logger.info("Database schema initialized.")


# ---------------------------------------------------------------------------
# Broker CRUD
# ---------------------------------------------------------------------------

_BROKER_FIELDS = (
    "id, name, method, email, opt_out_url, ownership_group, suppression_url, "
    "email_fallback, requires_profile_url, requires_captcha, "
    "requires_email_confirmation, requires_id_verification, "
    "requires_phone_verification, captcha_solvable, processing_days, "
    "preferred_template, notes, actions, created_at, updated_at"
)


def _serialize_actions(actions: object) -> str | None:
    """Serialize broker actions for storage in the TEXT column.

    Accepts a list, a JSON string, or None.  Returns a JSON string or None.
    This is tolerant so that both the YAML importer (which passes lists) and
    direct callers (which may pass strings) work correctly.
    """
    if actions is None:
        return None
    if isinstance(actions, str):
        return actions
    return json.dumps(actions)


_ALLOWED_ACTION_TYPES = frozenset(
    {"navigate", "fill", "click", "wait", "select_option", "screenshot", "extract"}
)

_ACTION_REQUIRED_FIELDS: dict[str, frozenset[str]] = {
    "navigate": frozenset({"value"}),
    "fill": frozenset({"selector", "value"}),
    "click": frozenset({"selector"}),
    "wait": frozenset(),  # either selector or value, checked below
    "select_option": frozenset({"selector", "value"}),
    "screenshot": frozenset(),
    "extract": frozenset({"selector"}),
}


def _validate_actions(actions: list[dict[str, Any]]) -> None:
    """Validate that every action adheres to the schema. Raises ValueError."""
    for i, action in enumerate(actions):
        if not isinstance(action, dict):
            raise ValueError(f"Action {i}: expected dict, got {type(action).__name__}")
        action_type = action.get("type")
        if not isinstance(action_type, str):
            raise ValueError(f"Action {i}: missing or invalid 'type' field")
        if action_type not in _ALLOWED_ACTION_TYPES:
            raise ValueError(
                f"Action {i}: unknown type '{action_type}' "
                f"(allowed: {', '.join(sorted(_ALLOWED_ACTION_TYPES))})"
            )

        required = _ACTION_REQUIRED_FIELDS.get(action_type, frozenset())
        missing = required - frozenset(action.keys())
        if missing:
            raise ValueError(
                f"Action {i} ({action_type}): missing required fields: {', '.join(sorted(missing))}"
            )

        selector = action.get("selector")
        if isinstance(selector, str) and len(selector) > 500:
            raise ValueError(f"Action {i} ({action_type}): selector exceeds 500 character limit")

        value = action.get("value")
        if isinstance(value, str):
            if len(value) > 2048:
                raise ValueError(f"Action {i} ({action_type}): value exceeds 2048 character limit")
            if action_type == "navigate" and not value.startswith("https://"):
                raise ValueError(f"Action {i} (navigate): URL must start with https://")

        if action_type == "wait" and not selector and not action.get("value"):
            raise ValueError(f"Action {i} (wait): must have 'selector' or 'value' field")


def _deserialize_actions(actions: object) -> list[dict[str, Any]]:
    """Deserialize broker actions from the TEXT column back to a list.

    Always returns a list so engine code can unconditionally iterate.
    """
    if actions in (None, ""):
        return []
    if isinstance(actions, list):
        result = actions
    elif isinstance(actions, str):
        result = json.loads(actions)
    else:
        raise TypeError(f"Unsupported actions value: {type(actions).__name__}")
    _validate_actions(result)
    return result


def _broker_from_row(row: aiosqlite.Row) -> dict[str, Any]:
    """Convert a database row into a broker dict."""
    keys = _BROKER_FIELDS.replace(" ", "").split(",")
    broker = dict(zip(keys, row))
    broker["actions"] = _deserialize_actions(broker.get("actions"))
    return broker


async def insert_broker(conn: aiosqlite.Connection, broker: dict[str, Any]) -> int:
    """Insert a single broker. Returns the new row id. Uses INSERT OR IGNORE."""
    cursor = await conn.execute(
        """INSERT OR IGNORE INTO brokers
           (name, method, email, opt_out_url, ownership_group, suppression_url,
            email_fallback, requires_profile_url, requires_captcha,
            requires_email_confirmation, requires_id_verification,
            requires_phone_verification, captcha_solvable, processing_days,
            preferred_template, notes, actions)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            broker["name"],
            broker["method"],
            broker.get("email"),
            broker.get("opt_out_url"),
            broker.get("ownership_group"),
            broker.get("suppression_url"),
            broker.get("email_fallback"),
            int(broker.get("requires_profile_url", False)),
            int(broker.get("requires_captcha", False)),
            int(broker.get("requires_email_confirmation", False)),
            int(broker.get("requires_id_verification", False)),
            int(broker.get("requires_phone_verification", False)),
            int(broker.get("captcha_solvable", False)),
            broker.get("processing_days"),
            broker.get("preferred_template"),
            broker.get("notes"),
            _serialize_actions(broker.get("actions")),
        ),
    )
    await conn.commit()
    return cursor.lastrowid or 0


async def insert_brokers(conn: aiosqlite.Connection, brokers: list[dict[str, Any]]) -> int:
    """Insert a batch of brokers. Returns count of newly inserted rows."""
    cursor = await conn.execute("SELECT COUNT(*) FROM brokers")
    row = await cursor.fetchone()
    before: int = int(tuple(row)[0]) if row else 0
    for broker in brokers:
        await insert_broker(conn, broker)
    cursor = await conn.execute("SELECT COUNT(*) FROM brokers")
    row = await cursor.fetchone()
    after: int = int(tuple(row)[0]) if row else 0
    return after - before


async def get_broker(conn: aiosqlite.Connection, broker_id: int) -> dict[str, Any] | None:
    """Fetch a single broker by id."""
    cursor = await conn.execute(f"SELECT {_BROKER_FIELDS} FROM brokers WHERE id = ?", (broker_id,))
    row = await cursor.fetchone()
    return _broker_from_row(row) if row else None


async def get_all_brokers(conn: aiosqlite.Connection) -> list[dict[str, Any]]:
    """Return all brokers ordered by name."""
    cursor = await conn.execute(f"SELECT {_BROKER_FIELDS} FROM brokers ORDER BY name")
    rows = await cursor.fetchall()
    return [_broker_from_row(r) for r in rows]


async def get_brokers_by_method(conn: aiosqlite.Connection, method: str) -> list[dict[str, Any]]:
    """Return brokers filtered by method."""
    cursor = await conn.execute(
        f"SELECT {_BROKER_FIELDS} FROM brokers WHERE method = ? ORDER BY name",
        (method,),
    )
    rows = await cursor.fetchall()
    return [_broker_from_row(r) for r in rows]


async def get_brokers_by_ownership_group(
    conn: aiosqlite.Connection, group: str
) -> list[dict[str, Any]]:
    """Return brokers filtered by ownership_group."""
    cursor = await conn.execute(
        f"SELECT {_BROKER_FIELDS} FROM brokers WHERE ownership_group = ? ORDER BY name",
        (group,),
    )
    rows = await cursor.fetchall()
    return [_broker_from_row(r) for r in rows]


async def get_eligible_brokers(
    conn: aiosqlite.Connection,
    method: str,
    re_list_after_days: int,
) -> list[dict[str, Any]]:
    """Return brokers of given method whose last submission is either null
    or older than re_list_after_days. Single source of truth for skip logic."""
    cursor = await conn.execute(
        f"""SELECT b.{_BROKER_FIELDS.replace(", ", ", b.")}
            FROM brokers b
            LEFT JOIN (
                SELECT broker_id, MAX(submitted_at) as last_submitted
                FROM submissions
                GROUP BY broker_id
            ) s ON b.id = s.broker_id
            WHERE b.method = ?
              AND (
                  s.last_submitted IS NULL
                  OR s.last_submitted < datetime('now', ? || ' days')
              )
            ORDER BY b.name""",
        (method, f"-{re_list_after_days}"),
    )
    rows = await cursor.fetchall()
    return [_broker_from_row(r) for r in rows]


# ---------------------------------------------------------------------------
# Submission CRUD
# ---------------------------------------------------------------------------


async def insert_submission(conn: aiosqlite.Connection, submission: dict[str, Any]) -> int:
    """Insert a submission row. Returns the new row id."""
    cursor = await conn.execute(
        """INSERT INTO submissions
           (broker_id, status, error_message, submitted_at, confirmed_at, run_id, sent_content)
           VALUES (?, ?, ?, COALESCE(?, datetime('now')), ?, ?, ?)""",
        (
            submission["broker_id"],
            submission["status"],
            submission.get("error_message"),
            submission.get("submitted_at"),
            submission.get("confirmed_at"),
            submission.get("run_id"),
            submission.get("sent_content"),
        ),
    )
    await conn.commit()
    return cursor.lastrowid or 0


async def update_submission_status(
    conn: aiosqlite.Connection,
    submission_id: int,
    status: str,
    error_message: str | None = None,
) -> None:
    """Update a submission's status and optionally its error_message."""
    if error_message is not None:
        await conn.execute(
            "UPDATE submissions SET status = ?, error_message = ? WHERE id = ?",
            (status, error_message, submission_id),
        )
    else:
        await conn.execute(
            "UPDATE submissions SET status = ? WHERE id = ?",
            (status, submission_id),
        )
    await conn.commit()


async def get_submissions_by_broker(
    conn: aiosqlite.Connection, broker_id: int, limit: int = 10
) -> list[dict[str, Any]]:
    """Return recent submissions for a broker, newest first."""
    cursor = await conn.execute(
        """SELECT id, broker_id, status, error_message, submitted_at, confirmed_at,
                  run_id, sent_content
           FROM submissions WHERE broker_id = ? ORDER BY submitted_at DESC LIMIT ?""",
        (broker_id, limit),
    )
    rows = await cursor.fetchall()
    keys = [
        "id",
        "broker_id",
        "status",
        "error_message",
        "submitted_at",
        "confirmed_at",
        "run_id",
        "sent_content",
    ]
    return [dict(zip(keys, r)) for r in rows]


async def get_latest_submission(
    conn: aiosqlite.Connection, broker_id: int
) -> dict[str, Any] | None:
    """Return the most recent submission for a broker, or None."""
    subs = await get_submissions_by_broker(conn, broker_id, limit=1)
    return subs[0] if subs else None


# ---------------------------------------------------------------------------
# Confirmation Queue CRUD
# ---------------------------------------------------------------------------


async def insert_confirmation(conn: aiosqlite.Connection, confirmation: dict[str, Any]) -> int:
    """Insert a row into the confirmation queue. Returns the new row id."""
    cursor = await conn.execute(
        """INSERT INTO confirmation_queue
           (submission_id, broker_domain, confirmation_link, email_subject,
            email_from, received_at, processed, retry_count, status)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            confirmation.get("submission_id"),
            confirmation["broker_domain"],
            confirmation.get("confirmation_link"),
            confirmation.get("email_subject"),
            confirmation.get("email_from"),
            confirmation.get("received_at"),
            confirmation.get("processed", 0),
            confirmation.get("retry_count", 0),
            confirmation.get("status", "pending"),
        ),
    )
    await conn.commit()
    return cursor.lastrowid or 0


async def get_pending_confirmations(
    conn: aiosqlite.Connection,
) -> list[dict[str, Any]]:
    """Return confirmation queue items where status='pending' and retry_count < 3."""
    cursor = await conn.execute(
        """SELECT id, submission_id, broker_domain, confirmation_link,
                  email_subject, email_from, received_at, processed, retry_count, status
           FROM confirmation_queue
           WHERE status = 'pending' AND retry_count < 3
           ORDER BY received_at"""
    )
    rows = await cursor.fetchall()
    keys = [
        "id",
        "submission_id",
        "broker_domain",
        "confirmation_link",
        "email_subject",
        "email_from",
        "received_at",
        "processed",
        "retry_count",
        "status",
    ]
    return [dict(zip(keys, r)) for r in rows]


async def mark_confirmation_processed(
    conn: aiosqlite.Connection, confirmation_id: int, status: str
) -> None:
    """Mark a confirmation as processed and set its status."""
    await conn.execute(
        "UPDATE confirmation_queue SET processed = 1, status = ? WHERE id = ?",
        (status, confirmation_id),
    )
    await conn.commit()


async def increment_retry(conn: aiosqlite.Connection, confirmation_id: int) -> None:
    """Increment retry_count. If it reaches 3, set status to 'exhausted'."""
    cursor = await conn.execute(
        "SELECT retry_count FROM confirmation_queue WHERE id = ?",
        (confirmation_id,),
    )
    row = await cursor.fetchone()
    if row is None:
        return
    new_count = row[0] + 1
    if new_count >= 3:
        await conn.execute(
            "UPDATE confirmation_queue SET retry_count = ?, status = 'exhausted' WHERE id = ?",
            (new_count, confirmation_id),
        )
    else:
        await conn.execute(
            "UPDATE confirmation_queue SET retry_count = ? WHERE id = ?",
            (new_count, confirmation_id),
        )
    await conn.commit()


# ---------------------------------------------------------------------------
# Run CRUD
# ---------------------------------------------------------------------------


async def insert_run(conn: aiosqlite.Connection, run: dict[str, Any]) -> int:
    """Insert a run row. Returns the new row id."""
    cursor = await conn.execute(
        """INSERT INTO runs
           (total_brokers, sent_count, confirmed_count,
            failed_count, skipped_count, manual_count, status)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (
            run.get("total_brokers"),
            run.get("sent_count", 0),
            run.get("confirmed_count", 0),
            run.get("failed_count", 0),
            run.get("skipped_count", 0),
            run.get("manual_count", 0),
            run.get("status", "running"),
        ),
    )
    await conn.commit()
    return cursor.lastrowid or 0


async def update_run(conn: aiosqlite.Connection, run_id: int, updates: dict[str, Any]) -> None:
    """Update fields on an existing run row."""
    allowed = {
        "completed_at",
        "total_brokers",
        "sent_count",
        "confirmed_count",
        "failed_count",
        "skipped_count",
        "manual_count",
        "status",
        "error_detail",
    }
    sets = []
    values: list[Any] = []
    for k, v in updates.items():
        if k in allowed:
            sets.append(f"{k} = ?")
            values.append(v)
    if not sets:
        return
    values.append(run_id)
    await conn.execute(f"UPDATE runs SET {', '.join(sets)} WHERE id = ?", values)
    await conn.commit()


async def get_recent_runs(conn: aiosqlite.Connection, limit: int = 12) -> list[dict[str, Any]]:
    """Return recent runs, newest first."""
    cursor = await conn.execute(
        """SELECT id, started_at, completed_at, total_brokers, sent_count,
                  confirmed_count, failed_count, skipped_count, manual_count, status,
                  error_detail
           FROM runs ORDER BY started_at DESC LIMIT ?""",
        (limit,),
    )
    rows = await cursor.fetchall()
    keys = [
        "id",
        "started_at",
        "completed_at",
        "total_brokers",
        "sent_count",
        "confirmed_count",
        "failed_count",
        "skipped_count",
        "manual_count",
        "status",
        "error_detail",
    ]
    return [dict(zip(keys, r)) for r in rows]


async def get_stats(conn: aiosqlite.Connection) -> dict[str, Any]:
    """Return summary stats for the dashboard."""
    # total brokers
    cursor = await conn.execute("SELECT COUNT(*) FROM brokers")
    row = await cursor.fetchone()
    total_brokers = tuple(row)[0] if row else 0

    # most recent run id
    cursor = await conn.execute("SELECT id, started_at FROM runs ORDER BY started_at DESC LIMIT 1")
    last_run = await cursor.fetchone()
    last_run_tuple = tuple(last_run) if last_run else None
    last_run_at = last_run_tuple[1] if last_run_tuple else None
    last_run_id = last_run_tuple[0] if last_run_tuple else None

    if last_run_id:
        cursor = await conn.execute(
            "SELECT COUNT(*) FROM submissions WHERE run_id = ?", (last_run_id,)
        )
        row = await cursor.fetchone()
        sent_this_cycle = tuple(row)[0] if row else 0
        cursor = await conn.execute(
            "SELECT COUNT(*) FROM submissions WHERE run_id = ? AND status = 'confirmed'",
            (last_run_id,),
        )
        row = await cursor.fetchone()
        confirmed = tuple(row)[0] if row else 0
    else:
        sent_this_cycle = 0
        confirmed = 0

    cursor = await conn.execute("SELECT COUNT(*) FROM brokers WHERE method = 'manual'")
    row = await cursor.fetchone()
    pending_manual = tuple(row)[0] if row else 0

    return {
        "total_brokers": total_brokers,
        "sent_this_cycle": sent_this_cycle,
        "confirmed": confirmed,
        "pending_manual": pending_manual,
        "last_run_at": last_run_at,
    }


async def get_metrics(conn: aiosqlite.Connection) -> dict[str, Any]:
    """Return operational counters for the /metrics endpoint.

    Counts brokers, plus submissions and jobs grouped by status. Status dicts
    are empty when no rows exist.
    """
    cursor = await conn.execute("SELECT COUNT(*) FROM brokers")
    row = await cursor.fetchone()
    brokers_total = int(tuple(row)[0]) if row else 0

    cursor = await conn.execute("SELECT status, COUNT(*) FROM submissions GROUP BY status")
    submissions_by_status = {str(r[0]): int(r[1]) for r in await cursor.fetchall()}

    cursor = await conn.execute("SELECT status, COUNT(*) FROM jobs GROUP BY status")
    jobs_by_status = {str(r[0]): int(r[1]) for r in await cursor.fetchall()}

    return {
        "brokers_total": brokers_total,
        "submissions_by_status": submissions_by_status,
        "jobs_by_status": jobs_by_status,
    }


async def get_pipeline(conn: aiosqlite.Connection) -> list[dict[str, Any]]:
    """Return every broker joined to its most recent submission, for the
    dashboard pipeline table. Sorted by method then name. Brokers with no
    submission have ``last_status`` and ``last_submitted_at`` set to ``None``."""
    cursor = await conn.execute(
        """SELECT b.id, b.name, b.method, b.opt_out_url,
                  s.status, s.submitted_at, s.error_message,
                  (SELECT j.status FROM jobs j
                   WHERE j.broker_id = b.id AND j.status IN ('queued','running')
                   ORDER BY j.id DESC LIMIT 1) AS active_job_status
           FROM brokers b
           LEFT JOIN submissions s
             ON s.id = (
                 SELECT id FROM submissions
                 WHERE broker_id = b.id
                 ORDER BY submitted_at DESC, id DESC
                 LIMIT 1
             )
           ORDER BY b.method, b.name"""
    )
    rows = await cursor.fetchall()
    return [
        {
            "broker_id": r[0],
            "name": r[1],
            "method": r[2],
            "opt_out_url": r[3],
            "last_status": r[4],
            "last_submitted_at": r[5],
            "last_error": r[6],
            "active_job_status": r[7],
        }
        for r in rows
    ]


async def get_audit_records(conn: aiosqlite.Connection) -> list[dict[str, Any]]:
    """Per-submission opt-out evidence for the audit trail / export (P2-5).

    One row per submission, joined to its broker and (if any) the confirmation
    link captured by the inbox monitor. Newest first.
    """
    cursor = await conn.execute(
        """SELECT b.name, b.method, b.opt_out_url,
                  s.status, s.submitted_at, s.confirmed_at, s.error_message, s.run_id,
                  c.confirmation_link, s.sent_content
           FROM submissions s
           JOIN brokers b ON b.id = s.broker_id
           LEFT JOIN confirmation_queue c ON c.submission_id = s.id
           ORDER BY s.submitted_at DESC, s.id DESC"""
    )
    rows = await cursor.fetchall()
    keys = [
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
    return [dict(zip(keys, r)) for r in rows]


# ---------------------------------------------------------------------------
# Jobs (background queue — P1-1)
# ---------------------------------------------------------------------------

_JOB_COLUMNS = (
    "id, broker_id, method, status, created_at, "
    "started_at, finished_at, error_detail, submission_id, run_id"
)
_JOB_KEYS = [
    "id",
    "broker_id",
    "method",
    "status",
    "created_at",
    "started_at",
    "finished_at",
    "error_detail",
    "submission_id",
    "run_id",
]


def _job_from_row(row: Any) -> dict[str, Any]:
    return dict(zip(_JOB_KEYS, row))


async def insert_job(
    conn: aiosqlite.Connection, broker_id: int, method: str, *, run_id: int | None = None
) -> int:
    """Enqueue a job for a broker. ``run_id`` links it to a scheduled run
    (None for on-demand dashboard submits). Returns the new job id."""
    cursor = await conn.execute(
        "INSERT INTO jobs (broker_id, method, status, run_id) VALUES (?, ?, 'queued', ?)",
        (broker_id, method, run_id),
    )
    await conn.commit()
    return int(cursor.lastrowid or 0)


async def get_job(conn: aiosqlite.Connection, job_id: int) -> dict[str, Any] | None:
    """Return a job by id, or None."""
    cursor = await conn.execute(f"SELECT {_JOB_COLUMNS} FROM jobs WHERE id = ?", (job_id,))
    row = await cursor.fetchone()
    return _job_from_row(row) if row else None


async def get_next_queued_job(conn: aiosqlite.Connection) -> dict[str, Any] | None:
    """Return the oldest queued job (FIFO by id), or None."""
    cursor = await conn.execute(
        f"SELECT {_JOB_COLUMNS} FROM jobs WHERE status = 'queued' ORDER BY id LIMIT 1"
    )
    row = await cursor.fetchone()
    return _job_from_row(row) if row else None


async def get_active_job_for_broker(
    conn: aiosqlite.Connection, broker_id: int
) -> dict[str, Any] | None:
    """Return the most recent non-terminal (queued/running) job for a broker, or None."""
    cursor = await conn.execute(
        f"SELECT {_JOB_COLUMNS} FROM jobs "
        "WHERE broker_id = ? AND status IN ('queued','running') "
        "ORDER BY id DESC LIMIT 1",
        (broker_id,),
    )
    row = await cursor.fetchone()
    return _job_from_row(row) if row else None


async def mark_job_running(conn: aiosqlite.Connection, job_id: int) -> None:
    await conn.execute(
        "UPDATE jobs SET status='running', started_at=datetime('now') WHERE id = ?",
        (job_id,),
    )
    await conn.commit()


async def mark_job_done(
    conn: aiosqlite.Connection, job_id: int, *, submission_id: int | None = None
) -> None:
    await conn.execute(
        "UPDATE jobs SET status='done', finished_at=datetime('now'), submission_id=? WHERE id = ?",
        (submission_id, job_id),
    )
    await conn.commit()


async def mark_job_failed(
    conn: aiosqlite.Connection,
    job_id: int,
    error_detail: str,
    *,
    submission_id: int | None = None,
) -> None:
    await conn.execute(
        "UPDATE jobs SET status='failed', finished_at=datetime('now'), "
        "error_detail=?, submission_id=? WHERE id = ?",
        (error_detail, submission_id, job_id),
    )
    await conn.commit()


async def requeue_running_jobs(conn: aiosqlite.Connection) -> int:
    """Reset orphaned 'running' jobs to 'queued' on startup. Returns count reset."""
    cursor = await conn.execute(
        "UPDATE jobs SET status='queued', started_at=NULL WHERE status='running'"
    )
    await conn.commit()
    return int(cursor.rowcount)


async def reconcile_run(conn: aiosqlite.Connection, run_id: int) -> None:
    """Recompute a run's aggregate counts from its jobs' linked submissions and
    mark it completed once no jobs remain queued/running.

    Counts: sent = submissions sent/submitted, skipped = submissions skipped,
    failed = jobs in 'failed' state. A run already marked 'failed' (orchestration
    setup error) is never resurrected to 'completed'.
    """
    cursor = await conn.execute(
        """SELECT
             SUM(CASE WHEN s.status IN ('sent','submitted') THEN 1 ELSE 0 END),
             SUM(CASE WHEN s.status = 'skipped' THEN 1 ELSE 0 END),
             SUM(CASE WHEN j.status = 'failed' THEN 1 ELSE 0 END),
             SUM(CASE WHEN j.status IN ('queued','running') THEN 1 ELSE 0 END)
           FROM jobs j
           LEFT JOIN submissions s ON s.id = j.submission_id
           WHERE j.run_id = ?""",
        (run_id,),
    )
    row = await cursor.fetchone()
    sent, skipped, failed, pending = (int(x or 0) for x in (tuple(row) if row else (0, 0, 0, 0)))

    updates: dict[str, Any] = {
        "sent_count": sent,
        "skipped_count": skipped,
        "failed_count": failed,
    }
    if pending == 0:
        cur = await conn.execute("SELECT status FROM runs WHERE id = ?", (run_id,))
        current = await cur.fetchone()
        if current and tuple(current)[0] != "failed":
            updates["status"] = "completed"
            updates["completed_at"] = datetime.now(UTC).isoformat()
    await update_run(conn, run_id, updates)
