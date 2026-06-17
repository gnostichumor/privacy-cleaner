# Design: Background job queue for `/api/submit` (P1-1)

**Status:** Approved design, ready for implementation planning.
**Bead:** `open-delete-observability-n5m`'s sibling P1-1 (`open-delete-submit-job-queue-wng`), GitHub #8.
**Branch:** `feat/job-queue`.

## Problem

`POST /api/submit/{broker_id}` (`app/web/routes.py`) awaits `run_broker_form()` /
`send_optout_email()` **inline**. A real form submit can take ~30s and will time out
behind a proxy, and the dashboard has no per-run progress. Move long-running submits to
a background job model the dashboard can poll.

## Scope

**In scope:** the dashboard's on-demand "Submit Now" path becomes asynchronous via a job
queue. **Out of scope (deliberate):** routing the monthly cron (`run_orchestration`)
through the queue — tracked as follow-up bead `open-delete-bpi` (see *Future work*).
`/api/confirm` stays synchronous (it is a fast DB update).

## Key decisions (resolved during brainstorming)

1. **Storage:** a dedicated `jobs` table. `submissions` stays the engine's audit output,
   unchanged. (Rejected: overloading `submissions.status`.)
2. **Worker:** a single persistent sequential consumer — an asyncio loop in the FastAPI
   lifespan, mirroring `monitor_inbox` / `process_confirmation_queue` (`_supervise` +
   `stop_event`). One job at a time. (Rejected: fire-and-forget tasks; concurrent pool.)
3. **Restart recovery:** orphaned `running` jobs are re-enqueued (`running → queued`) on
   startup — hands-off auto-retry. **Accepted trade-off:** a job that had partially acted
   before a crash could double-send; opt-out email/form re-submits are generally harmless,
   so auto-retry is preferred over manual intervention.

## 1. Data model — `jobs` table

```
jobs
  id            INTEGER PRIMARY KEY AUTOINCREMENT
  broker_id     INTEGER NOT NULL REFERENCES brokers(id)
  method        TEXT NOT NULL                 -- 'email' | 'form' (snapshot at enqueue)
  status        TEXT NOT NULL DEFAULT 'queued'
                CHECK(status IN ('queued','running','done','failed'))
  created_at    TEXT DEFAULT (datetime('now'))
  started_at    TEXT
  finished_at   TEXT
  error_detail  TEXT                          -- redacted via app.redaction.redact_error
  submission_id INTEGER REFERENCES submissions(id)  -- the audit row the engine wrote
```

- Added to `init_db` DDL **and** a new Alembic migration (same convention as
  `runs.error_detail`, migration `b1f2c3d4e5f6`).
- Index `idx_jobs_status` on `status` for the worker's "next queued" query.
- `submissions` is **unchanged**.

## 2. Worker — `process_job_queue(config, db, *, stop_event)`

Lives in a new module `app/engine/job_worker.py` (keeps `scheduler.py` focused on cron
orchestration). Started in `app/main.py` lifespan alongside the other background tasks via
`_supervise(..., "job-worker")`.

Loop:
1. On first entry: `requeue_running_jobs(db)` — `UPDATE jobs SET status='queued' WHERE
   status='running'` (restart recovery).
2. Claim oldest `queued` job → `mark_job_running` (sets `started_at`).
3. Dispatch by `method`: `send_optout_email` / `run_broker_form`, passing
   `config.options.dry_run` and the shared `db`.
4. Success → `mark_job_done` (sets `finished_at`, links `submission_id`).
   Exception → `mark_job_failed` with `redact_error(str(exc))`; the loop continues
   (one job never kills the worker — same discipline as `_supervise`).
5. When no `queued` job: `await asyncio.sleep(_POLL_INTERVAL)` (small hardcoded constant,
   e.g. 1.0s; not yet a config knob — YAGNI).

Sequential by design: honors the spirit of `inter_request_delay_seconds` (don't hammer
brokers) and keeps the worker trivially testable.

## 3. API changes (`app/web/routes.py`)

- `POST /api/submit/{broker_id}` → **enqueues** and returns **202** with
  `{"job_id": int, "status": "queued"}`. Manual brokers still rejected (400).
  **Dedup:** if the broker already has a `queued`/`running` job, return that existing job
  (no duplicate pile-up). Auth-gated (existing `RequireApiKey`).
- `GET /api/jobs/{job_id}` (new, auth-gated) →
  `{id, broker_id, method, status, error_detail, created_at, finished_at}`; 404 if absent.
- `get_pipeline()` gains `active_job_status` (the latest non-terminal job per broker, or
  `null`) so the dashboard reflects in-flight work after a full page reload.

## 4. Front-end flow (`app/web/static/index.html`)

On "Submit Now": POST → receive `job_id` → poll `GET /api/jobs/{job_id}` every ~2s,
showing a "queued…/running…" badge → on `done`/`failed`, refresh pipeline + stats
(failures already surface via the `last_error` tooltip from PR #28). After a page reload,
`active_job_status` from `/api/pipeline` keeps the badge accurate. Vanilla JS, no new deps.

## 5. DB functions (`app/db.py`)

`insert_job`, `get_next_queued_job`, `mark_job_running`, `mark_job_done`,
`mark_job_failed`, `get_job`, `get_active_job_for_broker` (dedup + pipeline),
`requeue_running_jobs` (startup recovery). Raw parameterized SQL, async, matching the
existing CRUD style.

## 6. Error handling

The worker catches per-job exceptions, records a **redacted** reason
(`app.redaction.redact_error`), marks the job `failed`, and continues. The lifespan's
`_supervise` wrapper logs any unexpected worker-loop crash without leaving an unretrieved
task exception.

## 7. Testing (TDD)

- **DB:** insert/get; status transitions (queued→running→done/failed); dedup via
  `get_active_job_for_broker`; `requeue_running_jobs`.
- **Worker:** processes a queued job → `done` (+ `submission_id` linked); engine exception
  → `failed` with redaction; restart recovery requeues `running` jobs; empty queue sleeps.
- **Routes:** submit returns 202 + `job_id`; dedup returns the existing job; manual → 400;
  `GET /api/jobs/{id}` 200/404; pipeline includes `active_job_status`.
- Doubles only (FakeSMTP, injected Playwright `Page` with `validate_urls=False`) — no real
  network.

## 8. Migration

New Alembic migration creates the `jobs` table + index; `init_db` DDL kept in sync.
Downgrade drops the table/index. Round-trip + downgrade-to-base tested (as with
`b1f2c3d4e5f6`).

## YAGNI / non-goals

Single worker (no pool); no priorities; no retry/backoff beyond restart re-enqueue; poll
interval a hardcoded constant; `/api/confirm` unchanged.

---

## Future work (context for later sessions)

This project is modeled on DeleteMe-style **continuous** privacy management. Mapping that
lifecycle against the codebase:

**Already automatic (no user input):**
- Scheduled re-submission — `scheduler.py` monthly cron → `run_orchestration()`.
- Re-listing cadence — `get_eligible_brokers(re_list_after_days)` re-hits only brokers
  whose last submission has aged past the threshold (default 30d).
- Confirmation handling — `inbox_monitor.py` polls IMAP and auto-resolves confirmation
  links via `process_confirmation_queue()`.

**Inherently manual (human required):** ID-verification brokers (`requires_id_verification`
→ `method: manual`); CAPTCHA (flag-gated + CapSolver).

**Could be automated, not built yet:**
1. **New-broker discovery** — `brokers.yaml` is hand-curated; no automatic registry/discovery.
2. **Removal verification** — nothing scans broker sites to confirm the record is *gone*;
   we only record that we *sent* the request. (P2-3 broker URL liveness is adjacent;
   P2-5 audit trail is about evidence.)

**Unify the execution path → follow-up bead `open-delete-bpi`:** route
`run_orchestration` through this same job queue (scheduled run and on-demand submits share
one worker, one rate-limiter, one failure record, one UI). Implementation notes live in
that bead: add a nullable `run_id` FK to `jobs`, enqueue one job per eligible broker
instead of calling engines inline, derive run aggregate counts from the run's jobs, and
drop the now-redundant per-stage delay logic (the worker already serializes).
