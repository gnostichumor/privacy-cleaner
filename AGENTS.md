# Agent Context — privacy-cleaner

Automated data broker opt-out tool. FastAPI + aiosqlite, single Docker container.
Scaffold phase complete; most modules are stubs with TODOs.

**Before starting any work:** review `startup-checklist.md`, install dependencies, and run `make check` to confirm a clean baseline.

## Commands

| Command | What it runs |
|---------|-------------|
| `make lint` | ruff check + ruff format --check |
| `make fmt` | ruff format + ruff check --fix |
| `make type-check` | mypy app/ |
| `make test` | pytest (coverage, asyncio auto) |
| `make check` | lint → type-check → test (run before commit) |
| `make build` | docker compose build |
| `make run` | docker compose up -d |
| `make down` | docker compose down |
| `make import-brokers` | seed DB from brokers.yaml via container |
| `make clean` | remove __pycache__, *.pyc, state.db |

- `make lint` does NOT type-check. Use `make check` for the full gate.
- Non-root appuser (UID 1001) in Dockerfile — do not change.

## Architecture

```
app/main.py           # FastAPI entrypoint, lifespan (TODO)
app/config.py          # Pydantic v2 models, load_config() (TODO)
app/db.py              # DDL + CRUD, aiosqlite, raw SQL, parameterized (TODO)
app/logging_config.py  # setup_logging() — structured stdout logging
app/engine/email_engine.py    # SMTP sender via aiosmtplib (stub)
app/engine/browser_engine.py  # Playwright form automation (stub)
app/engine/inbox_monitor.py   # IMAP watcher via aioimaplib (stub)
app/scheduler.py       # APScheduler monthly cron (stub, callable)
app/web/routes.py      # APIRouter: /health live (partial Phase 6)
data/brokers.yaml      # Broker definitions (source of truth, currently empty)
scripts/import_brokers.py    # Seed DB from brokers.yaml (TODO)
```

## Conventions

- All async. No sync I/O in app/. Stub functions use `async` signatures with `*args, **kwargs`.
- DB: raw SQL, parameterized queries. No ORM. aiosqlite.
- Config: Pydantic v2 models, loaded at startup, passed as FastAPI dependency.
- Errors: raise, never swallow. Log at call site before re-raising.
- Logging: `logging.getLogger(__name__)` in every module.
- Ruff: line-length 100, E501 ignored (long SQL is fine). `ANN` rules enforced except in tests/ and scripts/.
- Mypy: strict mode. `disallow_untyped_decorators = false` for tests/ and app.web.routes.
- Alembic for DB migrations. `alembic revision --autogenerate -m "..."` — never edit `init_db()` DDL after Phase 1 ships.
- Two requirements files: `requirements.txt` (runtime) and `requirements-dev.txt` (lint, test, type-check). CI installs both.

## Testing

- pytest-asyncio with `asyncio_mode = "auto"`. No manual `@pytest.mark.asyncio` needed, but it's used in existing tests.
- Fake SMTP/IMAP/Browser doubles in `tests/fixtures/` — use these, do not mock by hand.
- Coverage floor: 80%. Stubs count toward coverage, but real implementations must add real tests.
- `tests/test_health.py` is the smoke test — validates all importable stubs.
- Config mount: `config.yaml` → `/app/config.yaml:ro` in the container.

## Bead dependency graph

Phase 1: 1.1 → 1.4, 1.2 → 1.3/1.5, 1.6 → 1.8
Phase 2: depends on 1.1, 1.2
Phase 3: depends on 1.1, 1.2, 1.8  (blocked until actions defined)
Phase 4: depends on 1.1, 1.2, 1.4
Phase 5: depends on 1.1, 1.2, 1.4
Phase 6: depends on 1.2, 1.4

## Do not modify

- `data/brokers.yaml` method/email/url fields without verifying the live opt-out URL works
- Non-root appuser setup in Dockerfile (UID 1001, group appuser)
- `pyproject.toml` tool config sections without updating this file
- Docker base image (`mcr.microsoft.com/playwright/python:v1.44.0-jammy`) — includes Playwright + Python 3.12
