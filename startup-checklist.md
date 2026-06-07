# Startup Checklist — privacy-cleaner

## Prerequisites
- [ ] Python 3.12+
- [ ] Docker (for `make build`, `make run`, `make import-brokers`, `make shell`)
- [ ] Dependencies installed: `pip install -r requirements.txt -r requirements-dev.txt`

## Verify you can run
- [ ] `make lint` — ruff check + ruff format --check (passes clean on 32 files)
- [ ] `make type-check` — mypy app/ (passes clean; 13 source files)
- [ ] `make test` — pytest with coverage (95 tests, 86% coverage)
- [ ] `make check` — runs lint → type-check → test (full pre-commit gate)
- [ ] `make fmt` — auto-formats code (ruff format + ruff check --fix)

## State awareness
- **Phase 2 complete.** Foundation + email engine implemented and tested.
  - `app/config.py` — Pydantic v2 config models with `load_config()`
  - `app/db.py` — Full CRUD for brokers/submissions/confirmation_queue/runs (aiosqlite, parameterized SQL)
  - `app/email_templates.py` — 3 Jinja2 plain-text templates (GENERIC, CCPA, CONFIRMATION_REQUIRED)
  - `app/engine/email_engine.py` — SMTP sender via aiosmtplib: `send_optout_email()`, `send_batch()`, CLI
  - `app/main.py` — FastAPI lifespan (load config, init db, shutdown), `/health` endpoint
  - `scripts/import_brokers.py` — Seeds DB from `data/brokers.yaml` with error handling
  - Alembic migration `8458da365fd4` (initial_schema) — manual DDL, upgrade/downgrade tested
  - `data/brokers.yaml` — 30 brokers (10 email, 15 form, 5 manual)
- Remaining engine modules (`browser_engine.py`, `inbox_monitor.py`) and `scheduler.py` are async stubs.
- Docker base image is `mcr.microsoft.com/playwright/python:v1.44.0-jammy` (Playwright + Python 3.12 bundled).
- Config is mounted at `/app/config.yaml:ro` inside the container. State DB at `/app/state.db`.

## Key files to read first
- `AGENTS.md` — conventions, architecture, commands, testing, do-not-modify
- `pyproject.toml` — Ruff, mypy, pytest config
- `Makefile` — all project commands
- `Dockerfile` + `docker-compose.yml` — container setup
- `tests/test_health.py` — smoke test that imports and calls every module
- `tests/fixtures/` — FakeSMTP, FakeIMAP, browser route helpers (use these, don't mock by hand)
- `IMPLEMENTATION_PLAN.md` — detailed bead-by-bead plan for remaining phases
