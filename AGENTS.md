# Agent Context — privacy-cleaner

Automated data broker opt-out tool. FastAPI + aiosqlite, single Docker container.
**Phase 6 complete.** Email engine, browser engine, IMAP inbox monitor, monthly scheduler, and the web dashboard all implemented and tested. Dashboard serves a single-page UI at `/` backed by JSON API routes (stats, pipeline, manual, runs, submit, confirm). All six planned phases are now done.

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
| `make smoke` | build + boot the container and exercise /health, /readyz, and the job queue (dry-run) via `scripts/smoke.sh` |
| `make clean` | remove __pycache__, *.pyc, state.db |

- `make lint` does NOT type-check. Use `make check` for the full gate.
- CI (`.github/workflows/ci.yml`) has three jobs: `check` (lint + format + mypy + pytest), `security` (`pip-audit` on both requirements files, `detect-secrets-hook` enforcing `.secrets.baseline`, and a Trivy filesystem scan failing on CRITICAL/HIGH), and `smoke` (builds the image with buildx layer caching, then runs `scripts/smoke.sh` against the live container). Dependabot (`.github/dependabot.yml`) watches pip + github-actions + docker; CODEOWNERS gates review. A separate scheduled workflow (`.github/workflows/broker-urls.yml`, weekly + `workflow_dispatch`) runs `python -m scripts.check_broker_urls` to flag opt-out URL drift; it hits the real network and is not part of the unit suite.
- Non-root user in Dockerfile: the Noble base image's built-in `pwuser` (UID 1001) — do not change.
- Prod Python 3.12 (Docker, Noble base image); dev venv 3.12. Code targets 3.12 (uses `datetime.UTC`, 3.11+), so the base image MUST ship ≥3.12.
- `scripts/` `tests/` `migrations/versions/` have per-file ruff lint ignores; see `pyproject.toml`.

## Architecture

```
app/main.py           # FastAPI entrypoint, lifespan (load config, init db, shutdown) ✓
app/config.py          # Pydantic v2 models, load_config(), get_config_path()/get_database_path() — Address, Profile, Email, Schedule, Captcha, Options, Config ✓
app/db.py              # DDL + full CRUD + action serialization + job queue CRUD, aiosqlite, raw parameterized SQL, 5 tables + 5 indexes ✓
app/email_templates.py # 3 Jinja2 plain-text templates (GENERIC, CCPA, CONFIRMATION_REQUIRED) ✓
app/logging_config.py  # setup_logging(level, fmt) + JsonFormatter — text or JSON stdout logging; wired in main.py lifespan ✓
app/redaction.py       # redact_error() — shared PII redaction (email/phone/SSN/address/tokens) + truncation; used by both engines + scheduler ✓
app/engine/email_engine.py    # SMTP sender via aiosmtplib — send_optout_email(), send_batch(), CLI ✓
app/engine/browser_engine.py  # Playwright form automation — run_broker_form(), _execute_actions_on_page(), run_form_batch(), CLI ✓
app/engine/inbox_monitor.py   # IMAP watcher via aioimaplib — monitor_inbox(), process_confirmation_queue(), MIME/domain helpers, CLI ✓
app/scheduler.py       # APScheduler monthly cron — start_scheduler(); run_orchestration() enqueues run_id-tagged jobs (drained by job_worker; reconcile_run keeps run counts), logs manual ✓
app/engine/job_worker.py      # process_job_queue() — persistent worker draining the jobs table; dispatches to engines, re-enqueues orphaned running jobs on startup ✓
app/web/routes.py      # APIRouter: GET / (dashboard), /health (shallow), /readyz (deep: DB+scheduler), /metrics (Prometheus, unauth), /api/{stats,pipeline,manual,runs,audit,audit.csv}, POST /api/submit/{id} (enqueues, 202), GET /api/jobs/{id}, POST /api/confirm/{id} ✓
app/web/static/index.html  # Single-page dashboard — inline CSS+vanilla JS, 4 panels, 30s auto-refresh, polls job status on submit, no CDN ✓
migrations/            # Alembic: env.py (DATABASE_URL override) + 8458da365fd4 (initial_schema) → b1f2c3d4e5f6 (runs.error_detail) → c2d3e4f5a6b7 (jobs table) → d3e4f5a6b7c8 (jobs.run_id) → e4f5a6b7c8d9 (submissions.sent_content) ✓
data/brokers.yaml      # 30 brokers: 10 email, 15 form (with declarative actions), 5 manual ✓
scripts/import_brokers.py    # Seed DB from data/brokers.yaml (yaml_path + db_path params) ✓
scripts/check_broker_urls.py # Network-gated liveness check for opt-out URLs; pure classify() is unit-tested ✓
```

### Implemented (Phases 1–6)

| Module | Key exports | Tests | Coverage |
|--------|-------------|-------|----------|
| `app/config.py` | `load_config(path) → Config`, `get_config_path()`, `get_database_path()`, `DEFAULT_CONFIG_PATH`, `DEFAULT_DATABASE_PATH`, `Config`, `ProfileConfig`, `EmailConfig` (incl. `imap_poll_interval_seconds`), `ScheduleConfig`, `CaptchaConfig`, `OptionsConfig`, `Address`, `KNOWN_TEMPLATES` | 21 | 97% |
| `app/db.py` | `init_db(conn)`, `insert_broker()`, `insert_brokers()`, `get_broker()`, `get_all_brokers()`, `get_brokers_by_method()`, `get_brokers_by_ownership_group()`, `get_eligible_brokers()` (skip logic), `insert_submission()`, `update_submission_status()`, `get_submissions_by_broker()`, `get_latest_submission()`, `insert_confirmation()`, `get_pending_confirmations()`, `mark_confirmation_processed()`, `increment_retry()`, `insert_run()`, `update_run()` (incl. `error_detail`), `get_recent_runs()` (incl. `error_detail`), `get_stats()`, `get_metrics()` (brokers_total + submissions/jobs by status), `get_pipeline()` (incl. `last_error` + `active_job_status`), `insert_job()` (incl. `run_id`), `get_job()`, `get_next_queued_job()`, `get_active_job_for_broker()`, `mark_job_running/done/failed()`, `requeue_running_jobs()`, `reconcile_run()` (derives run counts from jobs' submissions), `get_audit_records()` (opt-out evidence join, incl. `sent_content`), `_serialize_actions()`, `_deserialize_actions()`, `_validate_actions()` | 75 | 95% |
| `app/redaction.py` | `redact_error()`, `ERROR_MAX_LENGTH` — shared PII redaction + truncation | 6 | 100% |
| `app/engine/job_worker.py` | `process_job_queue()` (persistent loop), `_run_one_job()` — dispatch to engines, mark done/failed (redacted), startup re-enqueue | 6 | 100% |
| `app/email_templates.py` | `TEMPLATES`, `TEMPLATE_GENERIC`, `TEMPLATE_CCPA`, `TEMPLATE_CONFIRMATION_REQUIRED` | 10 | 100% |
| `app/engine/email_engine.py` | `send_optout_email()` (redacts stored errors), `send_batch()`, CLI (--dry-run, --broker) | 17 | 67% |
| `app/engine/browser_engine.py` | `run_broker_form()`, `_execute_actions_on_page()`, `run_form_batch()`, `_resolve_template()`, `_build_screenshot_path()`, `_solve_captcha_if_needed()`, `_validate_navigation_url()`, `_sanitize_error()`, `_record_failed_submission()`, `_failed_result()`, `_block_private_requests()`, CLI (--dry-run, --broker) | 42 | 76% |
| `app/engine/inbox_monitor.py` | `monitor_inbox()`, `_connect_imap()`, `_process_unseen_batch()`, `_process_unseen_message()`, `_extract_sender_domain()`, `_extract_plain_body()`, `_find_confirmation_link()`, `_extract_domain_from_email()`, `_extract_domain_from_url()`, `_match_brokers_by_domain()`, `process_confirmation_queue()`, `_resolve_submission_id()`, CLI (--dry-run, --interval, --once, --process-queue) | 74 | 85% |
| `app/main.py` | `app` (FastAPI), `lifespan()` (asynccontextmanager w/ background tasks), `get_config()` + `get_db()` (dependencies), `get_scheduler()` (for /readyz), `_config`, `_db`, `_scheduler` | 8 | 100% |
| `app/web/routes.py` | `router` (APIRouter), `GET /` (dashboard), `GET /health` (shallow liveness), `GET /readyz` (deep readiness: DB ping + scheduler.running, 503 when not ready), `GET /metrics` (Prometheus text exposition, unauthenticated like /health), `GET /api/{stats,pipeline,manual,runs}`, `GET /api/audit` + `GET /api/audit.csv` (proof-of-opt-out export), `POST /api/submit/{id}` (enqueues job, 202 + dedup), `GET /api/jobs/{id}`, `POST /api/confirm/{id}`, `_render_metrics()` (pure helper), `get_db_conn()` + `get_app_config()` deps | 24 | 88% |
| `app/web/static/index.html` | Single-page dashboard (4 panels, inline CSS+vanilla JS, 30s auto-refresh, no CDN) | served via `GET /` | — |
| `scripts/import_brokers.py` | `main(yaml_path, db_path)` — parameterized for testing | 4 | — |
| `migrations/` | `8458da365fd4_initial_schema` (all DDL) → `b1f2c3d4e5f6_add_runs_error_detail` → `c2d3e4f5a6b7_add_jobs_table` → `d3e4f5a6b7c8_add_jobs_run_id` → `e4f5a6b7c8d9_add_submissions_sent_content` | 7 | — |

*`tests/test_health.py` smoke tests cover all importable modules (5 tests); stubs have `async def` with `*args, **kwargs` → `None`.

### Broker data (`data/brokers.yaml`)
- 30 brokers: 10 email, 15 form, 5 manual
- 15 form brokers have declarative `actions` (YAML lists of navigate/fill/click/wait/extract)
- PeopleConnect group (7 brokers): BeenVerified is group leader with full actions; 6 others have `actions: []` for dedup
- Brokers requiring email confirmation have `preferred_template: TEMPLATE_CONFIRMATION_REQUIRED`
- CAPTCHA handling is metadata-driven via `requires_captcha` field (no `captcha` action type)

### Browser engine details (`app/engine/browser_engine.py`)
- **Action dispatcher** supports 7 types: navigate, fill, click, wait, select_option, screenshot, extract. Unknown types raise `ValueError`.
- **Template resolution** replaces `{{variable}}` placeholders from profile fields, address fields (`{{city}}`, `{{state}}`, `{{street}}`, `{{zip}}` from `profile.addresses[0]`), and extracted values
- **`{{profile_url}}`** is resolved from prior `extract` actions. `extract` supports `attribute: "href"` for link URLs instead of `inner_text`.
- **PeopleConnect dedup**: `run_broker_form()` skips members with empty actions; `run_form_batch()` handles group-level dedup and persists `skipped` submissions for non-leaders
- **CAPTCHA**: metadata-driven via `requires_captcha` + `config.captcha.api_key`; extracts sitekey from page, passes real `websiteURL`/`websiteKey`, wraps `capsolver.solve()` in `asyncio.to_thread()`
- **SSRF protection**: `_validate_navigation_url()` enforces https-only + DNS-based private IP blocking (loopback, RFC1918, link-local). `_block_private_requests()` adds Playwright route-level blocking for IP-literal destinations. Configurable via `config.options.validate_urls`.
- **PII redaction**: `_sanitize_error()` redacts emails, phones, SSNs, CAPTCHA tokens, API keys, and addresses before DB writes. `_record_failed_submission()` helper deduplicates failure recording with DB exception guards.
- **Screenshots off by default**: `OptionsConfig.screenshot_on_error` defaults to `False` (opt-in). Use `validate_urls=False` for test environments.
- **Phone verification**: actions execute normally, result includes "Phone verification required" note
- **Action serialization**: `_serialize_actions()` / `_deserialize_actions()` / `_validate_actions()` in `app/db.py` normalize, parse, and schema-validate the TEXT column; engine always receives validated `list[dict]`
- **Screenshot paths** parameterized via `screenshot_dir` (default `/app/screenshots`; overridable for tests)
- **Testing**: `page=` parameter allows tests to inject a pre-configured Playwright Page with route interception

## Conventions

- All async. No sync I/O in app/. Stub functions use `async` signatures with `*args, **kwargs`.
- DB: raw SQL, parameterized queries. No ORM. aiosqlite. `Row` objects from aiosqlite accessible via indexing.
- DB path: `DATABASE_PATH` env var, default `/app/state.db` (resolved via `config.get_database_path()`). Tests use in-memory (`:memory:`) or temp files.
- Config: Pydantic v2 models, loaded at startup, passed as FastAPI dependency `Depends(get_config)`.
- Config path: `CONFIG_PATH` env var, default `/app/config.yaml:ro` (resolved via `config.get_config_path()`). Tests use temp YAML files. Both resolvers are read by `app/main.py` lifespan and the three engine `__main__` CLIs.
- Errors: raise, never swallow. Log at call site before re-raising.
- Logging: `logging.getLogger(__name__)` in every module. The lifespan calls `setup_logging(log_level, log_format)`; `log_format: text|json` (config option) selects human-readable vs structured JSON output.
- Ruff: line-length 100, E501 ignored. `ANN` enforced except tests/, scripts/, migrations/versions/.
- Mypy: strict mode. `disallow_untyped_decorators = false` for tests/ and app.web.routes.
- Alembic for DB migrations. Manual migrations only (no autogenerate since raw SQL). `migrations/env.py` reads `DATABASE_URL` env var for SQLite path.
- Two requirements files: `requirements.txt` (runtime) and `requirements-dev.txt` (lint, test, type-check). Both frozen at exact versions.
- Python 3.12 in both dev venv and Docker container.

## Testing

- pytest-asyncio with `asyncio_mode = "auto"`. No manual `@pytest.mark.asyncio` needed.
- Fake SMTP/IMAP/Browser doubles in `tests/fixtures/` — use these, do not mock by hand.
- Coverage floor: 80%. Stubs count toward coverage, real implementations must add real tests.
- `tests/test_health.py` is the smoke test — validates all importable modules with real arguments.
- `tests/test_db.py` uses `AsyncGenerator[aiosqlite.Connection, None]` fixture with in-memory DB. Now includes action serialization round-trip tests.
- `tests/test_config.py` uses `tempfile.TemporaryDirectory()` for YAML config files.
- `tests/test_main.py` patches `_config`/`_db` module globals before creating TestClient.
- `tests/test_import_brokers.py` calls `main(yaml_path=..., db_path=...)` with temp files.
- `tests/test_check_broker_urls.py` tests `classify`/`load_broker_urls` and exercises `check_all` via `httpx.MockTransport` — no real network.
- `tests/test_migrations.py` uses Alembic command API (`upgrade()`/`downgrade()`) with temp SQLite.
- `tests/test_broker_actions.py` loads `data/brokers.yaml` and validates actions structure (12 tests).
- `tests/test_email_engine.py` patches `aiosmtplib.SMTP` with `FakeSMTP` for SMTP tests.
- `tests/test_email_templates.py` validates all 3 templates render, substitute, and are plain-text.
- `tests/test_browser_engine.py` uses real Playwright with route interception via `page=` parameter; 42 tests covering action dispatcher, template resolution, address variables, PeopleConnect dedup, CAPTCHA pre-flight, SSRF URL validation, unknown action types, extract href, dry-run semantics, batch logic, and error paths.

## Bead dependency graph

Phase 1: 1.1 → 1.4, 1.2 → 1.3/1.5, 1.6 → 1.8
Phase 2: depends on 1.1, 1.2 ✅ Complete
Phase 3: depends on 1.1, 1.2, 1.8 ✅ Complete
Phase 4: depends on 1.1, 1.2, 1.4
Phase 5: depends on 1.1, 1.2, 1.4
Phase 6: depends on 1.2, 1.4

## Do not modify

- `data/brokers.yaml` method/email/url fields without verifying the live opt-out URL works
- Non-root user in Dockerfile (the base image's `pwuser`, UID/GID 1001)
- `pyproject.toml` tool config sections without updating this file
- Docker base image (`mcr.microsoft.com/playwright/python:v1.60.0-noble`) — Playwright 1.60.0 (matches the pip pin) + Python 3.12. Must stay ≥3.12; jammy tags ship 3.10 and break `datetime.UTC`.
- `Makefile` `PY` variable — must reference `.venv/bin/python` for self-contained tool resolution
