# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Authoritative docs

`AGENTS.md` is the primary reference — it carries the full module map, per-module exports/coverage, conventions, testing patterns, and a "do not modify" list. Read it first. This file summarizes the big picture and points at what's non-obvious. Also useful: `startup-checklist.md` (env setup + state awareness), `IMPLEMENTATION_PLAN.md` (bead-by-bead plan), `README.md` (quick start).

## What this is

`privacy-cleaner` (a.k.a. open-delete) is an automated data-broker opt-out tool. It emails opt-out requests, submits web forms via headless browser, watches an IMAP inbox for confirmation links, and runs the whole thing on a monthly cron. Single Docker container: FastAPI + aiosqlite + Playwright. **All six phases complete** (config/DB foundation, email engine, browser engine, IMAP inbox monitor, scheduler, web dashboard) plus the P0–P2 hardening roadmap (API-key auth, SecretStr/env secrets, env-driven paths, supply-chain CI, structured logging, deep `/readyz`, failure surfacing, background job queue, compose healthcheck, E2E container smoke, `/metrics`, audit export, and cron→queue unification). See `docs/architecture-gaps.md` for the roadmap status and `human-readme.md` for a walkthrough.

## Commands

Run everything through the Makefile — `PY := .venv/bin/python`, so tools resolve from the local venv without activation.

| Command | Runs |
|---------|------|
| `make check` | lint → type-check → test — **the full pre-commit gate, run before any commit** |
| `make lint` | `ruff check` + `ruff format --check` (does NOT type-check) |
| `make fmt` | `ruff format` + `ruff check --fix` |
| `make type-check` | `mypy app/` (strict) |
| `make test` | pytest with coverage (fails under 80%) |
| `make build` / `make run` / `make down` | docker compose lifecycle |
| `make import-brokers` | seed DB from `data/brokers.yaml` inside the container |

Single test: `.venv/bin/python -m pytest tests/test_browser_engine.py::test_name`. pytest runs in `asyncio_mode = "auto"` — async tests need no `@pytest.mark.asyncio`.

CLI entrypoints for manual/dry-run exercise (each module is runnable):
`python -m app.engine.email_engine --dry-run [--broker NAME]`,
`python -m app.engine.browser_engine --dry-run [--broker NAME]`,
`python -m app.engine.inbox_monitor [--dry-run --once --process-queue --interval N]`.

## Architecture big picture

Data flows: **`data/brokers.yaml` → `scripts/import_brokers.py` → SQLite (`app/db.py`)**, then the three engines act on DB rows and write submission/confirmation/run records back.

- **`app/config.py`** — Pydantic v2 models loaded once at startup; injected into routes via FastAPI `Depends(get_config)`.
- **`app/db.py`** — the data layer. Raw parameterized SQL over aiosqlite, no ORM, ~20 CRUD functions over 4 tables (brokers, submissions, confirmation_queue, runs). It also owns **action (de)serialization + schema validation** (`_serialize_actions`/`_deserialize_actions`/`_validate_actions`): the browser engine's declarative form steps live as a TEXT column here, and the engine always receives a validated `list[dict]`.
- **`app/engine/email_engine.py`** — SMTP via aiosmtplib, renders one of 3 Jinja2 plain-text templates (`app/email_templates.py`).
- **`app/engine/browser_engine.py`** — Playwright form automation driven by the declarative `actions` lists in `brokers.yaml`. Dispatches 7 action types (navigate/fill/click/wait/select_option/screenshot/extract); unknown types raise `ValueError`. Handles `{{variable}}` template resolution, PeopleConnect group dedup (group leader has full actions, members have `actions: []`), metadata-driven CAPTCHA (`requires_captcha` + CapSolver), SSRF protection (https-only + private-IP blocking), and PII redaction of errors before DB writes.
- **`app/engine/inbox_monitor.py`** — IMAP watcher via aioimaplib. Polls UNSEEN, parses MIME, matches sender/link domains to brokers, queues confirmation links, and `process_confirmation_queue()` resolves them.
- **`app/scheduler.py`** — APScheduler `AsyncIOScheduler` with a monthly cron (`config.schedule.cron`, default `0 9 1 * *`). `run_orchestration()` runs **email → form → manual** in sequence; a failure in one stage is logged and does not abort later stages; the whole run is tracked via `insert_run`/`update_run`.
- **`app/main.py`** — FastAPI entrypoint; `lifespan()` loads config, inits DB, and starts background tasks (inbox monitor + scheduler). `app/web/routes.py` currently serves `/health`; dashboard routes come in Phase 6.
- **`migrations/`** — Alembic with **manual** migrations only (no autogenerate, since the schema is raw SQL). `migrations/env.py` reads the `DATABASE_URL` env var for the SQLite path.

## Conventions that bite if ignored

- **All async, no sync I/O in `app/`.** Stub functions use `async def (*args, **kwargs) -> None`.
- **Raise, never swallow.** Log at the call site before re-raising. Every module uses `logging.getLogger(__name__)`.
- **mypy is strict** (relaxed only for `tests/*` and `app.web.routes`). Ruff line-length 100 with E501 ignored; `ANN` enforced everywhere except `tests/`, `scripts/`, `migrations/versions/` (see `pyproject.toml` per-file ignores).
- **Tests use the doubles in `tests/fixtures/`** (FakeSMTP, FakeIMAP, browser route helpers) — don't hand-roll mocks. DB tests use in-memory/temp SQLite. The browser engine accepts a `page=` parameter so tests inject a pre-configured Playwright Page with route interception; pass `validate_urls=False` in test environments.
- Two pinned requirements files: `requirements.txt` (runtime) and `requirements-dev.txt` (tooling). Python 3.12 in both venv and container.

## Do not modify (without the stated check)

- `data/brokers.yaml` method/email/url fields without verifying the live opt-out URL still works.
- Non-root user in the Dockerfile: the Noble base image's built-in `pwuser` (UID 1001).
- Docker base image `mcr.microsoft.com/playwright/python:v1.60.0-noble` (Playwright 1.60.0 + Python 3.12; matches the pip `playwright` pin). Must stay ≥3.12 — the code uses `datetime.UTC` (3.11+); jammy tags ship Python 3.10 and break startup.
- `Makefile` `PY` variable (must point at `.venv/bin/python`).
- `pyproject.toml` tool config — if you change it, update `AGENTS.md` to match.
