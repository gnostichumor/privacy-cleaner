# privacy-cleaner — Implementation Plan

## Phase 1 — Foundation

### Architecture

- **Base image:** `mcr.microsoft.com/playwright/python:v1.44.0-jammy` (includes Python 3.12 + Playwright + Chromium/Firefox/WebKit)
- **Single container** — Playwright runs in-process, headless. No CDP/service split.
- **Non-root user** `appuser` inside container
- **Volumes:** `config.yaml` (read-only), `state.db` (persist SQLite), `screenshots/` (capture output)
- **No secrets baked into image**

### Files to create (in order)

| # | File | Lines | What it contains |
|---|------|-------|------------------|
| 1 | `.gitignore` | ~10 | Ignore `config.yaml`, `state.db`, `*.env`, `screenshots/`, `__pycache__/` |
| 2 | `Dockerfile` | ~20 | `FROM playwrigh-jammy`, `groupadd`/`useradd` appuser, set `WORKDIR /app`, copy `requirements.txt`, `pip install`, copy source, `mkdir screenshots && chown`, `USER appuser`, `CMD uvicorn` |
| 3 | `docker-compose.yml` | ~20 | Single `app` service, build `.`, port `8080:8080`, volumes for config/data/screenshots, env `PYTHONUNBUFFERED=1` |
| 4 | `requirements.txt` | ~15 | FastAPI, uvicorn[standard], aiosqlite, aiosmtplib, aioimaplib, PyYAML, pydantic, APScheduler, httpx, jinja2, capsolver |
| 5 | `config.example.yaml` | ~40 | All sections (profile, email, schedule, captcha, options) with empty/default values |
| 6 | `app/__init__.py` | 0 | Empty |
| 7 | `app/config.py` | ~80 | Pydantic models for each config section. `load_config(path)` returns validated `Config`. On load, validates required profile fields and gives clear error messages. |
| 8 | `app/db.py` | ~250 | DDL for 4 tables (`brokers`, `submissions`, `confirmation_queue`, `runs`). CRUD: `init_db()`, `insert_broker()`/`insert_brokers()`, `get_broker()`/`get_brokers_by_method()`, `insert_submission()`/`update_submission_status()`/`get_submissions_by_broker()`, `insert_confirmation()`/`get_pending_confirmations()`, `insert_run()`/`get_recent_runs()`. All async, raw SQL, parameterized queries. |
| 9 | `app/main.py` | ~40 | FastAPI app, lifespan handler calls `init_db()` on startup, mounts `web.routes.router`, `/health` endpoint |
| 10 | `app/scheduler.py` | ~15 | Stub `async def start_scheduler(app)` — log placeholder |
| 11 | `app/engine/__init__.py` | 0 | Empty |
| 12 | `app/engine/email_engine.py` | ~15 | Stub `async def send_optout_email(...)` — log placeholder |
| 13 | `app/engine/browser_engine.py` | ~15 | Stub `async def run_broker_form(...)` — log placeholder |
| 14 | `app/engine/inbox_monitor.py` | ~15 | Stub `async def monitor_inbox(...)` — log placeholder |
| 15 | `app/web/__init__.py` | 0 | Empty |
| 16 | `app/web/routes.py` | ~30 | APIRouter with `/health` and placeholder `/` redirect |
| 17 | `app/web/static/index.html` | ~30 | Minimal HTML: `<h1>privacy-cleaner</h1><p>Dashboard loading...</p>` |
| 18 | `data/brokers.yaml` | ~400 | 30 brokers with real opt-out URLs, methods, actions, all fields populated |
| 19 | `scripts/__init__.py` | 0 | Empty |
| 20 | `scripts/import_brokers.py` | ~50 | Reads `data/brokers.yaml`, calls `db.insert_brokers()`, prints import summary |

### `brokers.yaml` — 30 brokers

**Email method (10):**
| Broker | Email | Notes |
|--------|-------|-------|
| Acxiom | optout@acxiom.com | |
| LexisNexis | optout@lexisnexis.com | |
| Epsilon | privacy@epsilon.com | |
| Oracle Data Cloud | privacy@oracle.com | |
| Equifax (marketing) | optout@equifax.com | |
| Experian (marketing) | optout@experian.com | |
| TransUnion (marketing) | optout@transunion.com | |
| Nielsen | privacy@nielsen.com | |
| Axiom | privacy@axiom.com | Placeholder — verify |
| Clearbit | privacy@clearbit.com | |

**Form method (15):**
| Broker | opt_out_url | Notes |
|--------|-------------|-------|
| Spokeo | https://www.spokeo.com/optout | |
| Whitepages | https://www.whitepages.com/suppression | |
| BeenVerified | https://www.beenverified.com/app/optout | |
| Intelius | https://www.intelius.com/optout | |
| PeopleFinder | https://www.peoplefinder.com/optout | |
| PeopleSmart | https://www.peoplesmart.com/optout | |
| TruthFinder | https://www.truthfinder.com/optout | |
| Instant Checkmate | https://www.instantcheckmate.com/optout | |
| US Search | https://www.ussearch.com/optout | |
| ZabaSearch | https://www.zabasearch.com/optout | |
| PeekYou | https://www.peekyou.com/optout | |
| Pipl | https://pipl.com/optout | |
| Radaris | https://radaris.com/optout | |
| MyLife | https://www.mylife.com/optout | |
| TruePeopleSearch | https://www.truepeoplesearch.com/removal | |

**Manual method (5):**
| Broker | Reason |
|--------|--------|
| FastPeopleSearch | Requires CAPTCHA + ID verification |
| Addresses.com | Requires phone verification |
| AnyWho | Requires captcha + phone verification |
| PublicRecordsNow | Requires ID upload |
| CheckThem | Requires ID verification |

### Verification checklist

After implementation, run these to validate:

```bash
# 1. Repo structure is correct
ls -la Dockerfile docker-compose.yml requirements.txt config.example.yaml .gitignore data/brokers.yaml scripts/import_brokers.py

# 2. Docker build succeeds
docker compose build

# 3. Container starts and health endpoint responds
docker compose up -d
curl http://localhost:8080/health

# 4. Import script seeds the DB
docker compose run app python scripts/import_brokers.py
docker compose down

# 5. Verify DB was created
file state.db
```

Expected output from `import_brokers.py`:
```
Imported 30 brokers: 10 email, 15 form, 5 manual
```

---

## Phase 2 — Email Engine (not started)

Files modified: `app/engine/email_engine.py`, `app/email_templates.py` (new), `app/db.py` (if needed), `app/main.py`
Goal: Send opt-out emails via SMTP with Jinja2 templates.

---

## Phase 3 — Browser Engine (not started)

Files modified: `app/engine/browser_engine.py`, `app/db.py` (if needed)
Goal: Declarative Playwright form automation.

---

## Phase 4 — IMAP Inbox Monitor (not started)

Files modified: `app/engine/inbox_monitor.py`, `app/main.py`
Goal: Watch inbox for confirmation emails, click links.

---

## Phase 5 — Scheduler + Orchestration (not started)

Files modified: `app/scheduler.py`, `app/db.py` (add `runs` table), `app/main.py`
Goal: Monthly cron orchestration.

---

## Phase 6 — Web Dashboard (not started)

Files modified: `app/web/routes.py`, `app/web/static/index.html`
Goal: Single-page dashboard with stats, pipeline table, manual list, run history.
