# privacy-cleaner

Automated data broker opt-out tool. Sends opt-out emails and submits web forms to remove personal information from 30+ data broker / people-search databases.

**Status:** Phases 1-6 complete. Web dashboard live at `/`.

> **New here?** See **[human-readme.md](human-readme.md)** for a step-by-step walkthrough — Part 1 spins the service up (junior-engineer guide), Part 2 covers using the dashboard / email / manual steps (non-technical guide).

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
curl http://localhost:8080/health   # shallow liveness: {"status":"ok"}
curl http://localhost:8080/readyz   # deep readiness: DB + scheduler (503 if not ready)
open http://localhost:8080          # dashboard: stats, pipeline, manual list, run history

# Test email engine (dry run — no emails sent)
docker compose run --rm app python -m app.engine.email_engine --dry-run

# Send to a specific broker (dry run)
docker compose run --rm app python -m app.engine.email_engine --broker acxiom --dry-run

# Test browser engine (dry run — no browser launched)
docker compose run --rm app python -m app.engine.browser_engine --dry-run

# Preview actions for a specific form broker
docker compose run --rm app python -m app.engine.browser_engine --broker spokeo --dry-run
```

## Architecture

Single Docker container (FastAPI + aiosqlite + Playwright). Async throughout, raw SQL, no ORM.

```
app/
├── config.py          # Pydantic v2 models, load_config()
├── db.py              # DDL + full CRUD over 5 tables + jobs queue, metrics/audit/reconcile + action serialization & schema validation (aiosqlite)
├── email_templates.py # Jinja2 plain-text templates (3)
├── main.py            # FastAPI lifespan, get_config() dependency
├── logging_config.py  # Text or JSON stdout logging (log_format: text|json)
├── redaction.py       # Shared PII redaction for stored/surfaced errors
├── scheduler.py       # APScheduler monthly cron ✅
├── engine/
│   ├── email_engine.py     # SMTP sender via aiosmtplib ✅
│   ├── browser_engine.py   # Playwright form automation ✅
│   ├── inbox_monitor.py    # IMAP watcher via aioimaplib; MIME parsing, domain helpers, CLI ✅
│   └── job_worker.py       # Background worker draining the jobs queue ✅
└── web/
    ├── routes.py      # APIRouter: dashboard + JSON API (stats/pipeline/manual/runs/submit/confirm/jobs/audit) + /health, /readyz, /metrics ✅
    │                  #   "Submit Now" enqueues a background job (202); the dashboard polls /api/jobs/{id}
    └── static/
        └── index.html # Single-page dashboard (inline CSS+JS, no CDN) ✅

data/
└── brokers.yaml       # 30 brokers: 10 email, 15 form, 5 manual

scripts/
├── import_brokers.py    # Seed DB from brokers.yaml
└── check_broker_urls.py # Network-gated opt-out URL liveness check (pure classify() is unit-tested)

migrations/             # Alembic chain: 8458da365fd4 → b1f2c3d4e5f6 (runs.error_detail)
                        #   → c2d3e4f5a6b7 (jobs table) → d3e4f5a6b7c8 (jobs.run_id) → e4f5a6b7c8d9 (submissions.sent_content)

tests/                  # 335 tests, ~88% coverage
├── test_config.py          # 28 tests
├── test_db.py              # 67 tests (including jobs queue + action serialization & schema validation)
├── test_main.py            # 15 tests
├── test_migrations.py      # 6 tests
├── test_import_brokers.py  # 4 tests
├── test_broker_actions.py  # 12 tests
├── test_email_engine.py    # 17 tests
├── test_email_templates.py # 10 tests
├── test_browser_engine.py  # 42 tests
├── test_inbox_monitor.py   # 70 tests
├── test_job_worker.py      # 7 tests
├── test_scheduler.py       # 8 tests
├── test_routes.py          # 24 tests
├── test_redaction.py       # 6 tests
├── test_logging_config.py  # 5 tests
├── test_check_broker_urls.py # 9 tests
├── test_health.py          # 5 smoke tests
└── fixtures/               # FakeSMTP, FakeIMAP, browser helpers
```

## Test Suite

```bash
make check     # lint → type-check → test
make test      # pytest only
make lint      # ruff only
make type-check # mypy only
make smoke     # build + boot the container; exercise /health, /readyz, job queue (dry-run)
```

## Configuration

See `config.example.yaml` for the full schema. Required sections:
- `profile` — your name, email, phone, and addresses (at least one)
- `email` — SMTP/IMAP host/user (+ credentials, see below)

Optional sections have sensible defaults (schedule, captcha, options).

### Secrets

Credentials are typed as `SecretStr` (masked in logs) and are best supplied via
environment variables, which override the YAML so `config.yaml` can stay
secret-free:

| Env var | Overrides |
|---------|-----------|
| `SMTP_PASSWORD` | `email.smtp_password` |
| `IMAP_PASSWORD` | `email.imap_password` |
| `CAPSOLVER_API_KEY` | `captcha.api_key` |
| `DASHBOARD_API_KEY` | `options.dashboard_api_key` |

If you keep secrets in `config.yaml` instead, restrict it (`chmod 600 config.yaml`) —
`load_config` warns when the file is group/other-readable.

### File paths

The config file and SQLite DB locations default to the container layout
(`/app/config.yaml`, `/app/state.db`) and can be overridden via environment so
local, CI, and container runs behave identically:

| Env var | Default | Selects |
|---------|---------|---------|
| `CONFIG_PATH` | `/app/config.yaml` | config YAML loaded at startup and by the engine CLIs |
| `DATABASE_PATH` | `/app/state.db` | SQLite database file |

## Broker Coverage

| Method | Count | Status |
|--------|-------|--------|
| Email   | 10   | ✅ Automated (Phase 2) |
| Form    | 15   | ✅ Automated (Phase 3) |
| Manual  | 5    | Requires human intervention |

## Implementation Phases

| Phase | Description | Status |
|-------|-------------|--------|
| 1 | Foundation (config, DB, migrations, main, import, broker data) | ✅ Complete |
| 2 | Email Engine (SMTP sender with Jinja2 templates) | ✅ Complete |
| 3 | Browser Engine (Playwright form automation, CapSolver, batch) | ✅ Complete |
| 4 | IMAP Inbox Monitor (confirmation email detection) | ✅ Complete |
| 5 | Scheduler + Orchestration (monthly cron pipeline) | ✅ Complete |
| 6 | Web Dashboard (stats, pipeline, manual list, run history, submit/confirm actions) | ✅ Complete |
