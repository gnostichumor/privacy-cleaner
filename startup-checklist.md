# Startup Checklist — privacy-cleaner

## Prerequisites
- [ ] Python 3.12+
- [ ] Docker (for `make build`, `make run`, `make import-brokers`, `make shell`)
- [ ] Dependencies installed: `pip install -r requirements.txt -r requirements-dev.txt`

## Verify you can run
- [ ] `make lint` — ruff check + ruff format --check (passes clean)
- [ ] `make type-check` — mypy app/ (passes clean; 12 source files checked)
- [ ] `make test` — pytest with coverage (5 tests, smoke-tests all importable stubs)
- [ ] `make check` — runs lint → type-check → test (full pre-commit gate)
- [ ] `make fmt` — auto-formats code (ruff format + ruff check --fix)

## State awareness
- **Phase 1 scaffold only.** `app/main.py`, `app/config.py`, `app/db.py`, `scripts/import_brokers.py` are TODO stubs.
- `app/web/routes.py` has a working `/health` endpoint (partial Phase 6 ahead of schedule).
- Engine modules (`email_engine.py`, `browser_engine.py`, `inbox_monitor.py`) and `scheduler.py` are async stubs that log intent — callable, return None.
- `data/brokers.yaml` is empty (`brokers: []`). No brokers defined yet.
- Alembic is configured but has zero migration versions. `migrations/env.py` has `target_metadata = None`.
- Docker base image is `mcr.microsoft.com/playwright/python:v1.44.0-jammy` (Playwright + Python 3.12 bundled).
- Config is mounted at `/app/config.yaml:ro` inside the container. State DB at `/app/state.db`.

## Key files to read first
- `AGENTS.md` — conventions, architecture, commands, testing, do-not-modify
- `pyproject.toml` — Ruff, mypy, pytest config
- `Makefile` — all project commands
- `Dockerfile` + `docker-compose.yml` — container setup
- `tests/test_health.py` — smoke test that imports and calls every stub
- `tests/fixtures/` — FakeSMTP, FakeIMAP, browser route helpers (use these, don't mock by hand)
