# Startup Checklist — privacy-cleaner

## Prerequisites
- [ ] Python 3.12+
- [ ] Docker (for `make build`, `make run`, `make import-brokers`, `make shell`)
- [ ] Dependencies installed: `pip install -r requirements.txt -r requirements-dev.txt`

## Verify you can run
- [ ] `make lint` — ruff check + ruff format --check (passes clean)
- [ ] `make type-check` — mypy app/ (passes clean; 13 source files)
- [ ] `make test` — pytest with coverage (335 tests, ~88% coverage)
- [ ] `make check` — runs lint → type-check → test (full pre-commit gate)
- [ ] `make fmt` — auto-formats code (ruff format + ruff check --fix)

## State awareness
- **All phases (1–6) complete, plus the P0–P2 hardening roadmap.** The hardening work is also done: API-key auth on `/api`, secrets via `SecretStr` + env overrides, configurable config/DB paths, supply-chain CI (pip-audit + detect-secrets + Trivy), structured (text|json) logging, deep `/readyz`, failure surfacing (`runs.error_detail`, pipeline `last_error`), the persistent job queue (`jobs` table + worker), container healthcheck, the E2E `make smoke` flow, Prometheus `/metrics`, audit/proof-of-opt-out export, and cron→queue orchestration. See `docs/architecture-gaps.md` for detail.
  - `app/config.py` — Pydantic v2 config models with `load_config()`, `get_config_path()`, `get_database_path()`; `EmailConfig` has `imap_poll_interval_seconds` (default 900); credentials typed as `SecretStr` with env overrides
  - `app/db.py` — Full CRUD over 5 tables (brokers, submissions, confirmation_queue, runs, jobs) + jobs-queue CRUD, `get_metrics()`, `get_audit_records()`, `reconcile_run()`, action serialization & schema validation (aiosqlite, parameterized SQL)
  - `app/email_templates.py` — 3 Jinja2 plain-text templates (GENERIC, CCPA, CONFIRMATION_REQUIRED)
  - `app/logging_config.py` — `setup_logging(level, fmt)` + `JsonFormatter` (text|json stdout logging, wired in lifespan)
  - `app/redaction.py` — `redact_error()` shared PII redaction + truncation, used by both engines + scheduler
  - `app/engine/email_engine.py` — SMTP sender via aiosmtplib: `send_optout_email()`, `send_batch()`, CLI
  - `app/engine/browser_engine.py` — Playwright form automation: `run_broker_form()`, `_execute_actions_on_page()`, `run_form_batch()`, CLI; action dispatcher (7 types + unknown rejection), template & address resolution, PeopleConnect dedup with DB persistence, CAPTCHA with sitekey extraction, SSRF protection (URL validation + route blocking), PII redaction, error sanitization
  - `app/engine/inbox_monitor.py` — IMAP watcher via aioimaplib: `monitor_inbox()` (connect, poll UNSEEN, parse MIME, match domain, queue confirmation, retry), `process_confirmation_queue()`, helpers, CLI (--dry-run, --interval, --once, --process-queue)
  - `app/engine/job_worker.py` — `process_job_queue()`: persistent worker draining the jobs table; dispatches to engines, marks done/failed (redacted), re-enqueues orphaned running jobs on startup
  - `app/scheduler.py` — APScheduler monthly cron: `start_scheduler()`, `run_orchestration()` enqueues run-tagged jobs (drained by job_worker; reconcile_run keeps run counts), logs manual
  - `app/main.py` — FastAPI lifespan (load config, setup logging, init db, start inbox monitor + confirmation processor + job worker + scheduler, shutdown), `get_config()`/`get_db()`/`get_scheduler()` dependencies, mounts the web router
  - `app/web/routes.py` — dashboard + JSON API: `GET /` (serves index.html), `/health`, `/readyz`, `/metrics`, `GET /api/{stats,pipeline,manual,runs,audit,audit.csv}`, `POST /api/submit/{id}` (enqueues, 202), `GET /api/jobs/{id}`, `POST /api/confirm/{id}`
  - `app/web/static/index.html` — single-page dashboard (4 panels, inline CSS+vanilla JS, 30s auto-refresh, polls job status on submit, no CDN)
  - `scripts/import_brokers.py` — Seeds DB from `data/brokers.yaml` with error handling
  - `scripts/check_broker_urls.py` — network-gated opt-out URL liveness check (pure `classify()` is unit-tested)
  - Alembic chain: `8458da365fd4` (initial) → `b1f2c3d4e5f6` (runs.error_detail) → `c2d3e4f5a6b7` (jobs table) → `d3e4f5a6b7c8` (jobs.run_id) — manual DDL, upgrade/downgrade tested
  - `data/brokers.yaml` — 30 brokers (10 email, 15 form, 5 manual)
- All six phases (foundation, email, browser, IMAP, scheduler, dashboard) plus the hardening roadmap are implemented and tested.
- Docker base image is `mcr.microsoft.com/playwright/python:v1.60.0-noble` (Playwright 1.60.0 + Python 3.12; matches the pip `playwright` pin). Runs as the image's built-in non-root `pwuser` (UID 1001).
- Config is mounted at `/app/config.yaml:ro` inside the container. State DB at `/app/state.db`. Both are overridable via `CONFIG_PATH` / `DATABASE_PATH` env vars (defaults retain the container layout) — handy for local/CI runs.
- Screenshots saved to `/app/screenshots/` (opt-in via `screenshot_on_error: true`; parameterized, overridable in tests).

## Key files to read first
- `AGENTS.md` — conventions, architecture, commands, testing, do-not-modify
- `pyproject.toml` — Ruff, mypy, pytest config
- `Makefile` — all project commands
- `Dockerfile` + `docker-compose.yml` — container setup
- `tests/test_health.py` — smoke test that imports and calls every module
- `tests/fixtures/` — FakeSMTP, FakeIMAP, browser route helpers (use these, don't mock by hand)
- `docs/architecture-gaps.md` — current state of the application and hardening roadmap
- `IMPLEMENTATION_PLAN.md` — historical bead-by-bead plan (superseded; see AGENTS.md)
