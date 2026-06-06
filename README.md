# privacy-cleaner

Automated data broker opt-out tool. Scrapes 30+ data broker websites and sends opt-out emails to remove personal information from people-search databases.

**Status:** Phase 1 complete (foundation). Engines not yet implemented.

## Quick Start

```bash
# Install dependencies
pip install -r requirements.txt -r requirements-dev.txt

# Copy and edit config
cp config.example.yaml config.yaml
# Fill in your name, email, addresses, SMTP credentials

# Run checks
make check

# Docker workflow
make build
make run
make import-brokers
curl http://localhost:8080/health
```

## Architecture

Single Docker container (FastAPI + aiosqlite + Playwright). Async throughout, raw SQL, no ORM.

```
app/
├── config.py          # Pydantic v2 models, load_config()
├── db.py              # DDL + 20 CRUD functions (aiosqlite)
├── main.py            # FastAPI lifespan, get_config() dependency
├── logging_config.py  # Structured stdout logging
├── scheduler.py       # APScheduler monthly cron (stub)
├── engine/
│   ├── email_engine.py     # SMTP sender (stub)
│   ├── browser_engine.py   # Playwright forms (stub)
│   └── inbox_monitor.py    # IMAP watcher (stub)
└── web/
    ├── routes.py      # APIRouter (/health live)
    └── static/        # (Phase 6 dashboard)

data/
└── brokers.yaml       # 30 brokers: 10 email, 15 form, 5 manual

scripts/
└── import_brokers.py  # Seed DB from brokers.yaml

tests/
├── test_config.py          # 14 tests
├── test_db.py              # 26 tests
├── test_main.py            # 5 tests
├── test_migrations.py      # 3 tests
├── test_import_brokers.py  # 4 tests
├── test_broker_actions.py  # 12 tests
├── test_health.py          # 5 smoke tests
└── fixtures/               # FakeSMTP, FakeIMAP, browser helpers
```

## Test Suite

```bash
make check     # lint → type-check → test (69 tests, 92% coverage)
make test      # pytest only
make lint      # ruff only
make type-check # mypy only
```

## Configuration

See `config.example.yaml` for the full schema. Required sections:
- `profile` — your name, email, phone, and addresses (at least one)
- `email` — SMTP/IMAP credentials

Optional sections have sensible defaults (schedule, captcha, options).

## Broker Coverage

| Method | Count | Status |
|--------|-------|--------|
| Email   | 10   | Ready (Phase 2) |
| Form    | 15   | Ready (Phase 3, actions defined) |
| Manual  | 5    | Requires human intervention |

## Implementation Phases

| Phase | Description | Status |
|-------|-------------|--------|
| 1 | Foundation (config, DB, migrations, main, import, broker data) | ✅ Complete |
| 2 | Email Engine (SMTP sender with Jinja2 templates) | 🔜 Next |
| 3 | Browser Engine (Playwright form automation) | Blocked on 1.8? No, 1.8 done |
| 4 | IMAP Inbox Monitor (confirmation email detection) | — |
| 5 | Scheduler + Orchestration (monthly cron pipeline) | — |
| 6 | Web Dashboard (stats, pipeline, manual list) | — |
