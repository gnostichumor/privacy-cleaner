# Agent Context — privacy-cleaner

## Project purpose
Automated data broker opt-out tool. Sends email opt-outs, fills web forms via
Playwright, monitors inbox for confirmation links. FastAPI + SQLite backend,
single Docker container.

## Phase status
- [x] Phase 1 — Foundation (scaffold only, TODOs remain in all modules)
- [ ] Phase 2 — Email Engine
- [ ] Phase 3 — Browser Engine
- [ ] Phase 4 — IMAP Inbox Monitor
- [ ] Phase 5 — Scheduler + Orchestration
- [ ] Phase 6 — Web Dashboard

## File map
| File | Phase | Purpose |
|------|-------|---------|
| app/config.py | 1 | Pydantic config models, load_config() |
| app/db.py | 1 | All DB — DDL + CRUD, aiosqlite |
| app/main.py | 1 | FastAPI entrypoint, lifespan |
| app/engine/email_engine.py | 2 | SMTP opt-out sender |
| app/engine/browser_engine.py | 3 | Playwright form automation |
| app/engine/inbox_monitor.py | 4 | IMAP watcher |
| app/scheduler.py | 5 | APScheduler monthly cron |
| app/web/routes.py | 6 | Dashboard API routes |
| data/brokers.yaml | 1 | Broker definitions (source of truth) |
| scripts/import_brokers.py | 1 | Seed DB from brokers.yaml |

## Conventions
- All async. No sync I/O in app/.
- DB: raw SQL, parameterized queries only. No ORM. aiosqlite.
- Config: Pydantic v2 models. Load once at startup, pass as dependency.
- Errors: raise, never swallow. Log at call site before re-raising.
- Logging: use `logging.getLogger(__name__)` in every module.
- Line length: 100. Ruff enforces this (E501 ignored — long SQL is fine).
- Tests: pytest-asyncio, asyncio_mode=auto. Mock all external I/O.

## Commands
- `make lint` — ruff + mypy
- `make test` — pytest with coverage
- `make check` — lint + test (run before committing)
- `make build` — docker compose build
- `make run` — docker compose up -d
- `make import-brokers` — seed DB

## Do not modify
- data/brokers.yaml method/email/url fields without verifying the live opt-out URL works
- The non-root appuser setup in Dockerfile
- pyproject.toml tool config sections without updating this file

## Testing approach
- External I/O (SMTP, IMAP, Playwright, HTTP) must be mocked in tests
- See tests/fixtures/ for shared mocks
- Coverage floor is 80% — stubs count, but implementations must add real tests

## DB migrations
Schema changes require an Alembic migration:
alembic revision --autogenerate -m "describe the change"
alembic upgrade head
Never modify init_db() DDL for schema changes after Phase 1 ships. Use migrations.
