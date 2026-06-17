> **Status: historical.** This plan is superseded — see AGENTS.md and docs/architecture-gaps.md for the current state of the application.

# privacy-cleaner — Implementation Plan

## Phase 1 — Foundation
- Repo structure, Dockerfile, docker-compose.yml, requirements.txt
- config.py with Pydantic validation and clear error messages for missing fields
- db.py with full schema creation and all CRUD functions needed by later phases
- import_brokers.py script that seeds brokers.yaml into SQLite
- Populate brokers.yaml with at minimum these 30 high-priority brokers: Spokeo, Whitepages, BeenVerified, Intelius, PeopleFinder, PeopleSmart, TruthFinder, Instant Checkmate, US Search, ZabaSearch, PeekYou, Pipl, Radaris, MyLife, FastPeopleSearch, TruePeopleSearch, Addresses.com, AnyWho, PublicRecordsNow, CheckThem, Acxiom, LexisNexis, Epsilon, Oracle Data Cloud, Equifax (marketing), Experian (marketing), TransUnion (marketing), Nielsen, Axiom, Clearbit. Mark method: manual honestly for any that require ID verification.
- Deliverable: docker compose up starts without errors; import_brokers.py seeds DB

### Architecture

- **Base image:** `mcr.microsoft.com/playwright/python:v1.60.0-noble` (Python 3.12 + Playwright 1.60.0 + Chromium/Firefox/WebKit)
- **Single container** — Playwright runs in-process, headless. No CDP/service split.
- **Non-root user** — the base image's built-in `pwuser` (UID 1001) inside container
- **Volumes:** `config.yaml` (read-only), `state.db` (persist SQLite), `screenshots/` (capture output)
- **No secrets baked into image**

### Files to create (in order)

| # | File | Lines | What it contains |
|---|------|-------|------------------|
| 1 | `.gitignore` | ~10 | Ignore `config.yaml`, `state.db`, `*.env`, `screenshots/`, `__pycache__/` |
| 2 | `Dockerfile` | ~16 | `FROM playwright-noble`, set `WORKDIR /app`, copy `requirements.txt`, `pip install`, `playwright install chromium`, copy source, `mkdir screenshots && chown pwuser`, `USER pwuser`, `CMD uvicorn` |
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

## Phase 2 — Email Engine ✅ Complete

Files modified: `app/engine/email_engine.py`, `app/email_templates.py` (new), `app/db.py`, `tests/fixtures/smtp.py`
Goal: Send opt-out emails via SMTP with Jinja2 templates.
- ✅ email_engine.py: async SMTP sender using aiosmtplib with async context manager
- ✅ All three email templates as Jinja2 strings (GENERIC, CCPA, CONFIRMATION_REQUIRED)
- ✅ Batch sending with configurable delay, respecting batch_size per day
- ✅ Every send writes a submissions row with correct status
- ✅ dry_run: true logs what would be sent without sending
- ✅ CLI: python -m app.engine.email_engine --dry-run [--broker NAME]
- ✅ 26 new tests (10 templates + 16 engine), 95 total, 86% coverage
- ✅ Deliverable: docker compose run app python -m app.engine.email_engine --dry-run prints full list of email brokers with rendered email previews



---

## Phase 3 — Browser Engine ✅ Complete

Files modified: `app/engine/browser_engine.py`, `app/db.py` (action serialization)
Goal: Declarative Playwright form automation.
- ✅ browser_engine.py: async Playwright runner with action dispatcher (7 types)
- ✅ `_serialize_actions()` / `_deserialize_actions()` in app/db.py to normalize actions at the DB boundary
- ✅ Template resolution for `{{variable}}` placeholders from profile fields and extracted values
- ✅ PeopleConnect group dedup: `run_broker_form` skips empty-action members; `run_form_batch` handles group-level dedup
- ✅ screenshot action saves to `/app/screenshots/{broker_id}_{timestamp}.png` (path parameterized for tests)
- ✅ Graceful failure: if a step throws, mark submission failed, save screenshot, continue to next broker
- ✅ CapSolver integration behind feature flag (`requires_captcha` + `config.captcha.api_key`)
- ✅ Phone verification handling: actions execute, result includes verification note
- ✅ `page=` parameter for testing with route interception
- ✅ CLI: `python -m app.engine.browser_engine --dry-run [--broker NAME]`
- ✅ 28 new tests, 130 total, 83% coverage

---

## Phase 4 — IMAP Inbox Monitor (not started)

Files modified: `app/engine/inbox_monitor.py`, `app/main.py`
Goal: Watch inbox for confirmation emails, click links.
- inbox_monitor.py: polls IMAP inbox every 15 minutes
- Looks for emails from known broker domains (derive from opt_out_url hostname)
- Extracts first https:// link from email body using regex (no HTML parser dependency)
- Writes to confirmation_queue, then GETs the link with httpx
- Updates submissions.status to confirmed on success
- Deliverable: monitor runs as a background task inside the FastAPI startup event

---

## Phase 5 — Scheduler + Orchestration (not started)

Files modified: `app/scheduler.py`, `app/db.py` (add `runs` table), `app/main.py`
Goal: Monthly cron orchestration.
- scheduler.py: APScheduler cron job on run_day_of_month
- Orchestration order: (1) email brokers, (2) form brokers, (3) log manual-required list
- Skips brokers submitted within re_lists_after_days (check submissions table)
- Writes a run summary to a runs table (add to schema): total sent, confirmed, failed, manual
- Deliverable: scheduler fires correctly; skips are logged clearly



---

## Phase 6 — Web Dashboard (not started)

Files modified: `app/web/routes.py`, `app/web/static/index.html`
Goal: Single-page dashboard with stats, pipeline table, manual list, run history.
- FastAPI routes in routes.py
- Single-page dashboard at / with four panels:

- Stats bar — total brokers, sent this cycle, confirmed, pending manual
- Pipeline table — broker name, method, last status, last submitted date, action button (Submit Now / Mark Done)
- Manual required — filtered list with direct link to opt-out URL
- Run history — last 12 run summaries


Vanilla JS, no build step, no CDN dependencies (inline the ~50 lines of JS needed)
Deliverable: dashboard loads at http://localhost:8080, shows real data from SQLite

## HARD RULES

- Never use docker-compose (hyphen) — always docker compose (space, v2)
- Never use docker.io packages — always Docker CE from download.docker.com
- No ORMs (no SQLAlchemy, no Tortoise) — raw aiosqlite with parameterized queries only
- No external CSS frameworks — write the minimal CSS needed inline or in a <style> block
- Every function that touches the DB or network must be async
- Config file must never be committed — enforce via .gitignore and a startup check
- After each phase, output a checklist of what was implemented and a single docker compose command to verify it works
- If a broker's opt-out process requires government ID upload, set method: manual and never attempt automation
- All personal data (config.yaml, state.db, screenshots/) must be volume-mounted, never baked into the image
- Playwright must launch via async_playwright() directly in browser_engine.py using chromium.launch(headless=True). Never use connect_over_cdp() or connect()."
