# Agent Context — privacy-cleaner

Automated data broker opt-out tool. FastAPI + aiosqlite, single Docker container.
**Phase 2 complete.** Email engine implemented and tested. Browser engine, IMAP monitor, and scheduler remain stubs.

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
- Prod Python 3.12 (Docker); dev venv may be 3.9 — use `from __future__ import annotations` for `X | Y` syntax.
- `scripts/` `tests/` `migrations/versions/` have per-file ruff lint ignores; see `pyproject.toml`.

## Architecture

```
app/main.py           # FastAPI entrypoint, lifespan (load config, init db, shutdown) ✓
app/config.py          # Pydantic v2 models, load_config() — Address, Profile, Email, Schedule, Captcha, Options, Config ✓
app/db.py              # DDL + full CRUD, aiosqlite, raw parameterized SQL, 4 tables + 4 indexes ✓
app/email_templates.py # 3 Jinja2 plain-text templates (GENERIC, CCPA, CONFIRMATION_REQUIRED) ✓
app/logging_config.py  # setup_logging() — structured stdout logging ✓
app/engine/email_engine.py    # SMTP sender via aiosmtplib — send_optout_email(), send_batch(), CLI ✓
app/engine/browser_engine.py  # Playwright form automation (stub — Phase 3, blocked on 1.8)
app/engine/inbox_monitor.py   # IMAP watcher via aioimaplib (stub — Phase 4)
app/scheduler.py       # APScheduler monthly cron (stub — Phase 5, callable, logs intent)
app/web/routes.py      # APIRouter: /health live ✓ (dashboard routes in Phase 6)
migrations/            # Alembic: env.py (DATABASE_URL override) + versions/8458da365fd4 (initial_schema) ✓
data/brokers.yaml      # 30 brokers: 10 email, 15 form (with declarative actions), 5 manual ✓
scripts/import_brokers.py    # Seed DB from data/brokers.yaml (yaml_path + db_path params) ✓
```

### Implemented (Phase 1 + 2)

| Module | Key exports | Tests | Coverage |
|--------|-------------|-------|----------|
| `app/config.py` | `load_config(path) → Config`, `Config`, `ProfileConfig`, `EmailConfig`, `ScheduleConfig`, `CaptchaConfig`, `OptionsConfig`, `Address`, `KNOWN_TEMPLATES` | 14 | 99% |
| `app/db.py` | `init_db(conn)`, `insert_broker()`, `insert_brokers()`, `get_broker()`, `get_all_brokers()`, `get_brokers_by_method()`, `get_brokers_by_ownership_group()`, `get_eligible_brokers()` (skip logic), `insert_submission()`, `update_submission_status()`, `get_submissions_by_broker()`, `get_latest_submission()`, `insert_confirmation()`, `get_pending_confirmations()`, `mark_confirmation_processed()`, `increment_retry()`, `insert_run()`, `update_run()`, `get_recent_runs()`, `get_stats()` | 26 | 96% |
| `app/email_templates.py` | `TEMPLATES`, `TEMPLATE_GENERIC`, `TEMPLATE_CCPA`, `TEMPLATE_CONFIRMATION_REQUIRED` | 10 | 100% |
| `app/engine/email_engine.py` | `send_optout_email()`, `send_batch()`, CLI (--dry-run, --broker) | 16 | 66% |
| `app/main.py` | `app` (FastAPI), `lifespan()` (asynccontextmanager), `get_config()` (dependency), `_config`, `_db` | 5 | 67% |
| `app/web/routes.py` | `router` (APIRouter), `GET /health` | 5* | 100% |
| `scripts/import_brokers.py` | `main(yaml_path, db_path)` — parameterized for testing | 4 | — |
| `migrations/` | `8458da365fd4_initial_schema` — `upgrade()` executes all DDL, `downgrade()` drops in reverse dependency order | 3 | — |

*`tests/test_health.py` smoke tests cover all importable stubs (5 tests); stubs have `async def` with `*args, **kwargs` → `None`.

### Broker data (`data/brokers.yaml`)
- 30 brokers: 10 email, 15 form, 5 manual
- 15 form brokers have declarative `actions` (YAML lists of navigate/fill/click/wait/extract)
- PeopleConnect group (7 brokers): BeenVerified is group leader with full actions; 6 others have `actions: []` for dedup
- Brokers requiring email confirmation have `preferred_template: TEMPLATE_CONFIRMATION_REQUIRED`

## Conventions

- All async. No sync I/O in app/. Stub functions use `async` signatures with `*args, **kwargs`.
- DB: raw SQL, parameterized queries. No ORM. aiosqlite. `Row` objects from aiosqlite accessible via indexing.
- DB path: `/app/state.db` in container. Tests use in-memory (`:memory:`) or temp files.
- Config: Pydantic v2 models, loaded at startup, passed as FastAPI dependency `Depends(get_config)`.
- Config path: `/app/config.yaml:ro` in container. Tests use temp YAML files.
- Errors: raise, never swallow. Log at call site before re-raising.
- Logging: `logging.getLogger(__name__)` in every module.
- Ruff: line-length 100, E501 ignored. `ANN` enforced except tests/, scripts/, migrations/versions/.
- Mypy: strict mode. `disallow_untyped_decorators = false` for tests/ and app.web.routes.
- Alembic for DB migrations. Manual migrations only (no autogenerate since raw SQL). `migrations/env.py` reads `DATABASE_URL` env var for SQLite path.
- Two requirements files: `requirements.txt` (runtime) and `requirements-dev.txt` (lint, test, type-check). CI installs both.
- `from __future__ import annotations` required in any module using `X | Y` union syntax (Python 3.9 compat).

## Testing

- pytest-asyncio with `asyncio_mode = "auto"`. No manual `@pytest.mark.asyncio` needed, but it's used in existing tests.
- Fake SMTP/IMAP/Browser doubles in `tests/fixtures/` — use these, do not mock by hand.
- Coverage floor: 80%. Stubs count toward coverage, real implementations must add real tests.
- `tests/test_health.py` is the smoke test — validates all importable stubs.
- `tests/test_db.py` uses `AsyncGenerator[aiosqlite.Connection, None]` fixture with in-memory DB.
- `tests/test_config.py` uses `tempfile.TemporaryDirectory()` for YAML config files.
- `tests/test_main.py` patches `_config`/`_db` module globals before creating TestClient.
- `tests/test_import_brokers.py` calls `main(yaml_path=..., db_path=...)` with temp files.
- `tests/test_migrations.py` uses Alembic command API (`upgrade()`/`downgrade()`) with temp SQLite.
- `tests/test_broker_actions.py` loads `data/brokers.yaml` and validates actions structure.
- `tests/test_email_engine.py` patches `aiosmtplib.SMTP` with `FakeSMTP` for SMTP tests.
- `tests/test_email_templates.py` validates all 3 templates render, substitute, and are plain-text.

## Bead dependency graph

Phase 1: 1.1 → 1.4, 1.2 → 1.3/1.5, 1.6 → 1.8
Phase 2: depends on 1.1, 1.2 ✅ Complete
Phase 3: depends on 1.1, 1.2, 1.8  (blocked until actions defined — 1.8 done)
Phase 4: depends on 1.1, 1.2, 1.4
Phase 5: depends on 1.1, 1.2, 1.4
Phase 6: depends on 1.2, 1.4

## Do not modify

- `data/brokers.yaml` method/email/url fields without verifying the live opt-out URL works
- Non-root appuser setup in Dockerfile (UID 1001, group appuser)
- `pyproject.toml` tool config sections without updating this file
- Docker base image (`mcr.microsoft.com/playwright/python:v1.44.0-jammy`) — includes Playwright + Python 3.12
