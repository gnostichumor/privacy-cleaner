> **Status: historical.** This plan is superseded — see AGENTS.md and docs/architecture-gaps.md for the current state of the application.

# Phase 6: Web Dashboard

Source of truth: `IMPLEMENTATION_PLAN.md` (Beads 6.1–6.3) and `PLAN.md` (Phase 6).
This document refines those into an atomic, dependency-ordered task list grounded
in the code that already exists (`app/db.py`, `app/main.py`, the two engines).

## Goals & Scope

Ship a single-page operator dashboard at `/` that reads live state from SQLite and
lets the operator trigger individual broker submissions. No build step, no CDN, no
JS framework — one inline-styled HTML file plus a handful of async FastAPI JSON routes.

**In scope**
- Read API routes: `/api/stats`, `/api/pipeline`, `/api/manual`, `/api/runs`.
- Action routes: `POST /api/submit/{broker_id}`, `POST /api/confirm/{broker_id}` ("Mark Done").
- Root route `GET /` serving `app/web/static/index.html` via `FileResponse`.
- Vanilla-JS dashboard with four panels: stats bar, pipeline table, manual list, run history.
- A `get_db` FastAPI dependency mirroring the existing `get_config`, plus the one
  missing read query (`get_pipeline`) in `app/db.py`.
- Tests in `tests/test_routes.py` using `TestClient` against an in-memory DB.

**Out of scope**
- Auth / multi-user (single-operator tool behind a private network).
- WebSockets / SSE — refresh is a 30 s `setInterval` poll.
- Mutating broker config from the UI; editing `brokers.yaml`.
- Pagination beyond the "last 12 runs" the spec calls for.

## Feature Breakdown

### Feature 1: Dashboard data API (Bead 6.1, read side)
- **What it does:** four async GET routes that query the DB and return JSON.
- **User-facing:** consumed by the page; also `curl`-inspectable.
- **Key decisions:**
  - `get_stats()` and `get_recent_runs()` already exist and already return the exact
    shapes the spec wants (`get_stats` returns `total_brokers/sent_this_cycle/confirmed/
    pending_manual/last_run_at`; `get_recent_runs` returns the run fields keyed by `id`).
    `/api/runs` maps `id → run_id` to match the documented response shape.
  - `/api/manual` is `get_brokers_by_method(conn, "manual")` projected to
    `{broker_id, name, opt_out_url, notes}`.
  - `/api/pipeline` needs a **new** query — see Feature 4 — joining each broker to its
    latest submission for `last_status` / `last_submitted_at`, sorted by method then name.

### Feature 2: Submission action API (Bead 6.1, write side)
- **What it does:** `POST /api/submit/{broker_id}` triggers a real opt-out for one broker;
  `POST /api/confirm/{broker_id}` ("Mark Done") records a manual confirmation on the
  latest submission.
- **User-facing:** "Submit Now" and "Mark Done" buttons in the pipeline table.
- **Key decisions:**
  - Dispatch by method: `email → send_optout_email()`, `form → run_broker_form()`,
    `manual → 400 {"error": "Manual brokers cannot be automated"}`.
  - Unknown `broker_id → 404`. DB/engine errors → 500 with sanitized detail.
  - Both engines already accept `db=` and record their own submission rows, so the route
    just forwards the loaded config's profile/email/options and returns the result status.

### Feature 3: Dashboard HTML (Bead 6.2 + 6.3)
- **What it does:** one self-contained `index.html` — four panels, client-side sort,
  30 s auto-refresh, per-panel loading/error states.
- **Key decisions:** inline `<style>` (~40 lines) + inline `<script>` (~120–150 lines),
  no external resources; status colour badges per the spec; `GET /` serves it via
  `FileResponse` with `Content-Type: text/html` (404 if the file is missing).

### Feature 4: DB + plumbing (foundational)
- **What it does:** adds the one missing read query and the route→DB wiring.
- **Key decisions:**
  - Add `get_pipeline(conn)` to `app/db.py` (raw parameterized SQL, project convention is
    that all SQL lives in `db.py`, not in routes).
  - Add a `get_db()` dependency in `app/main.py` mirroring `get_config()` — returns the
    module-level `_db` connection, raising if the app started improperly. Routes use
    `Depends(get_db)` / `Depends(get_config)`; tests already set `main._db` to an in-memory
    connection (see `tests/test_main.py::app_and_client`), so this wiring is test-friendly.

## Architecture Decisions

1. **SQL stays in `app/db.py`, not in routes.** The spec text says routes "query DB
   directly," but the established convention (AGENTS.md / `app/db.py` owns all SQL) wins.
   → Add `get_pipeline()` to `db.py`; routes call db functions only.
   *Alt considered:* inline SQL in routes — rejected, breaks the layering and mypy/lint
   boundary (`app.web.routes` is mypy-relaxed precisely because it should stay thin).

2. **DB injected via a `get_db` dependency, not a fresh connection per request.** The app
   owns one shared `aiosqlite` connection in `app.main._db`. Mirror `get_config`.
   *Alt:* open a connection per request — rejected; aiosqlite is single-connection here and
   the existing test harness already swaps `main._db`.

3. **`POST /api/submit` awaits the engine inline and returns the real result status.**
   Awaiting a 30 s `run_broker_form()` does not block the event loop (it's all async I/O),
   so other requests proceed. The response shape `{broker_id, status}` requires the actual
   status, which means waiting for completion.
   *Trade-off:* a slow form submit makes that one HTTP request take ~30 s; an aggressive
   client/proxy timeout could cut it. Documented as a known limitation; a future enhancement
   could move to `BackgroundTasks` + a `pending` status the UI polls. Not in scope now.

4. **"Mark Done" is a distinct `POST /api/confirm/{broker_id}` route.** Bead 6.2 mentions it
   but Bead 6.1's table omits it; we add it explicitly. It calls
   `update_submission_status()` on the latest submission → `confirmed` (404 if none).

5. **No new tables / migrations.** The `runs` table (Phase 5) and existing submission/broker
   tables cover every panel. Phase 6 is read-mostly plus two thin action routes.

## Task Breakdown

| # | Task | Complexity | Depends On |
|---|------|-----------|------------|
| 1 | `get_pipeline()` in `db.py` + `get_db()` dependency in `main.py` (foundational) | S | — |
| 2 | Unit tests for `get_pipeline()` (sort order, null-submission brokers) | S | 1 |
| 3 | Read routes: `/api/stats`, `/api/pipeline`, `/api/manual`, `/api/runs` | M | 1 |
| 4 | Action routes: `POST /api/submit/{id}`, `POST /api/confirm/{id}` | M | 1 |
| 5 | Root route `GET /` → `FileResponse(index.html)` | S | 3 |
| 6 | `tests/test_routes.py` covering all routes (shapes, 400/404/500 paths) | M | 3, 4, 5 |
| 7 | Build `app/web/static/index.html` — four panels, sort, auto-refresh | L | 3, 4 |
| 8 | Docs: update `AGENTS.md`, `README.md`, `startup-checklist.md`, mark beads done | S | 7 |

## Dependency Graph

```
1 (db query + get_db dependency)  ── foundational
├── 2 test get_pipeline
├── 3 read routes ───────────┐
│   └── 5 root route          │
├── 4 action routes ──────────┤
│                             ├── 6 route tests
│                             └── 7 dashboard HTML
                                  └── 8 docs
```

## Testing Strategy

- **Unit (`tests/test_db.py`):** `get_pipeline()` returns brokers sorted by method then
  name; a broker with no submissions yields `last_status=None`/`last_submitted_at=None`;
  a broker with multiple submissions reflects the most recent one.
- **Integration (`tests/test_routes.py`, `TestClient` + in-memory DB):**
  - `/api/stats` shape on an empty DB.
  - `/api/pipeline` sort order and projection.
  - `/api/manual` returns only `method='manual'`.
  - `/api/runs` returns ≤12, newest first, keyed `run_id`.
  - `POST /api/submit/{id}` on an email broker calls `send_optout_email` (patched) and
    returns its status; on a manual broker → 400; on a missing id → 404.
  - `POST /api/confirm/{id}` flips the latest submission to confirmed; no submission → 404.
  - `GET /` → 200 `text/html`; each panel route degrades to 500 with detail on a DB error.
- **Manual smoke:** `make run` then `curl localhost:8080/api/stats` (valid JSON),
  `curl -I localhost:8080/` (200, `text/html`), and open `http://localhost:8080` — four
  panels render with live SQLite data; "Submit Now" on a dry-run broker updates status.

## Acceptance Criteria

- [ ] `make check` passes (lint + strict mypy + tests ≥80% coverage).
- [ ] `GET /api/{stats,pipeline,manual,runs}` return the documented JSON shapes.
- [ ] `POST /api/submit/{id}` dispatches by method (email/form), 400 on manual, 404 on missing.
- [ ] `POST /api/confirm/{id}` marks the latest submission confirmed, 404 when none exists.
- [ ] `GET /` serves the dashboard as `text/html`; no external/CDN resources in the HTML.
- [ ] Dashboard renders all four panels with live data and auto-refreshes every 30 s.
- [ ] Per-panel error/loading states; a single failing fetch does not blank the page.
- [ ] `AGENTS.md` / `README.md` / `startup-checklist.md` updated; Beads 6.1–6.3 marked done.
