# Startup Checklist — privacy-cleaner

## Prerequisites
- [ ] Python 3.12+
- [ ] Docker (for `make build`, `make run`, `make import-brokers`, `make shell`)
- [ ] Dependencies installed: `pip install -r requirements.txt -r requirements-dev.txt`

## Verify you can run
- [ ] `make lint` — ruff check + ruff format --check (passes clean)
- [ ] `make type-check` — mypy app/ (passes clean; 13 source files)
- [ ] `make test` — pytest with coverage (153 tests, 82% coverage)
- [ ] `make check` — runs lint → type-check → test (full pre-commit gate)
- [ ] `make fmt` — auto-formats code (ruff format + ruff check --fix)

## State awareness
- **Phase 4 in progress.** IMAP inbox monitor under development.
  - `app/config.py` — Pydantic v2 config models with `load_config()`; `EmailConfig` has `imap_poll_interval_seconds` (default 900)
  - `app/db.py` — Full CRUD for brokers/submissions/confirmation_queue/runs + action serialization & schema validation (aiosqlite, parameterized SQL)
  - `app/email_templates.py` — 3 Jinja2 plain-text templates (GENERIC, CCPA, CONFIRMATION_REQUIRED)
  - `app/engine/email_engine.py` — SMTP sender via aiosmtplib: `send_optout_email()`, `send_batch()`, CLI
  - `app/engine/browser_engine.py` — Playwright form automation: `run_broker_form()`, `_execute_actions_on_page()`, `run_form_batch()`, CLI; action dispatcher (7 types + unknown rejection), template & address resolution, PeopleConnect dedup with DB persistence, CAPTCHA with sitekey extraction, SSRF protection (URL validation + route blocking), PII redaction, error sanitization
  - `app/main.py` — FastAPI lifespan (load config, init db, shutdown), `/health` endpoint
  - `scripts/import_brokers.py` — Seeds DB from `data/brokers.yaml` with error handling
  - Alembic migration `8458da365fd4` (initial_schema) — manual DDL, upgrade/downgrade tested
  - `data/brokers.yaml` — 30 brokers (10 email, 15 form, 5 manual)
- `inbox_monitor.py` has domain matching helpers (`_extract_domain_from_email`, `_extract_domain_from_url`, `_match_brokers_by_domain`); `monitor_inbox()` still a stub.
  - `scheduler.py` is an async stub.
- Docker base image is `mcr.microsoft.com/playwright/python:v1.44.0-jammy` (Playwright + Python 3.12 bundled).
- Config is mounted at `/app/config.yaml:ro` inside the container. State DB at `/app/state.db`.
- Screenshots saved to `/app/screenshots/` (opt-in via `screenshot_on_error: true`; parameterized, overridable in tests).

## Key files to read first
- `AGENTS.md` — conventions, architecture, commands, testing, do-not-modify
- `pyproject.toml` — Ruff, mypy, pytest config
- `Makefile` — all project commands
- `Dockerfile` + `docker-compose.yml` — container setup
- `tests/test_health.py` — smoke test that imports and calls every module
- `tests/fixtures/` — FakeSMTP, FakeIMAP, browser route helpers (use these, don't mock by hand)
- `IMPLEMENTATION_PLAN.md` — detailed bead-by-bead plan for remaining phases
