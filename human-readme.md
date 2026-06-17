# privacy-cleaner — Human Walkthrough

A plain-language guide to **what this service is**, **how to run it**, and **how to use it** — written for two different readers:

- **[Part 1 — Junior engineer](#part-1--junior-engineer)**: set it up, run it, and understand how the pieces fit.
- **[Part 2 — Non-technical user](#part-2--non-technical-user)**: use the dashboard, handle the steps a human has to do, and understand what runs by itself.

> For the authoritative technical reference (module map, conventions, testing), see **`AGENTS.md`**. This file is the friendly walkthrough.

---

## What this service does (everyone read this)

**privacy-cleaner** automatically asks data brokers — the companies that collect and sell your personal info — to delete you from their databases. It is modeled on services like DeleteMe.

For each broker it knows about (30 today: 10 by email, 15 by web form, 5 manual), it will:

1. **Send the opt-out** — either an email or by filling out the broker's web form in a headless browser.
2. **Watch your inbox** — many brokers email back a "click here to confirm" link; the service detects those and clicks them for you.
3. **Repeat on a schedule** — once a month it re-checks and re-submits for any broker whose last request has aged out (data tends to reappear).
4. **Keep evidence** — every request and confirmation is recorded so you can prove the opt-out happened.

Some brokers (about 5) require a human to upload an ID or do a verification the service legally/technically can't automate — those are surfaced as **"Manual required."**

It all runs as **one Docker container** (a small web app + a SQLite database + a headless browser), with a **dashboard** at `http://localhost:8080`.

---

# Part 1 — Junior engineer

You'll get the container running locally, understand the moving parts, and know how to debug it.

## 1.1 Prerequisites

- **Docker** (Desktop or Engine) — this is all you need to *run* it.
- **Python 3.12** — only if you want to run tests / develop locally.
- An **email account** the service can use to send opt-outs and receive confirmations (SMTP + IMAP). A Gmail account with an *app password* works well.

## 1.2 The 5-minute spin-up (Docker)

```bash
# 1. Configure
cp config.example.yaml config.yaml
#   Edit config.yaml: your name, email, postal address(es), and your
#   SMTP/IMAP host + username. Leave passwords OUT of this file (see next step).
chmod 600 config.yaml          # the app warns if this file is world-readable

# 2. Provide secrets via environment (never commit these)
cp .env.example .env           # then edit .env:
#   SMTP_PASSWORD=...           # your email/app password (sending)
#   IMAP_PASSWORD=...           # usually the same app password (reading confirmations)
#   CAPSOLVER_API_KEY=...       # optional — only if you enable CAPTCHA solving
#   DASHBOARD_API_KEY=...       # set this to require an API key on the dashboard/API

# 3. Build, start, seed the broker list
make build
make run
make import-brokers            # loads the 30 brokers from data/brokers.yaml into the DB

# 4. Open it
open http://localhost:8080     # dashboard
curl http://localhost:8080/health    # {"status":"ok"}  (process is up)
curl http://localhost:8080/readyz    # deep check: DB + scheduler ("ready" or 503)
```

The container binds to **`127.0.0.1:8080` only** (loopback). It is *not* exposed to your network by default — that's deliberate, because the API can trigger real outbound legal requests. To expose it, put a reverse proxy in front and set `DASHBOARD_API_KEY`.

Stop it with `make down`.

## 1.3 Configuration, in plain terms

`config.yaml` (mounted read-only into the container at `/app/config.yaml`) holds **non-secret** config:

- `profile` — who the opt-out is for (name, email, phone, addresses). Brokers need at least one address.
- `email` — SMTP/IMAP host, port, username, poll interval, default template.
- `schedule` — `cron` (default `0 9 1 * *` = 9am on the 1st of each month), `batch_size`, delays, `re_lists_after_days` (how long before re-submitting a broker).
- `captcha` — provider + (optional) key for CapSolver.
- `options` — `dry_run`, `log_level`, `log_format` (`text`|`json`), `screenshot_on_error`, `dashboard_api_key`.

**Secrets** (`SMTP_PASSWORD`, `IMAP_PASSWORD`, `CAPSOLVER_API_KEY`, `DASHBOARD_API_KEY`) come from **environment variables** so `config.yaml` stays credential-free. Paths can be overridden too: `CONFIG_PATH` and `DATABASE_PATH` (default to the `/app/...` container locations).

> Tip: set `options.dry_run: true` to exercise the whole flow **without sending anything real**. The email engine renders but doesn't send; the browser engine logs the planned steps without launching a browser.

## 1.4 How the pieces fit

One FastAPI app (`app/main.py`) starts a few **background tasks** on boot (its "lifespan"):

| Piece | File | What it does |
|-------|------|--------------|
| **Email engine** | `app/engine/email_engine.py` | Sends opt-out emails (SMTP via aiosmtplib), rendering one of 3 templates. |
| **Browser engine** | `app/engine/browser_engine.py` | Fills broker web forms with Playwright, driven by declarative `actions` in `data/brokers.yaml`. |
| **Inbox monitor** | `app/engine/inbox_monitor.py` | Polls IMAP for confirmation emails, extracts the confirm link, and resolves it. |
| **Scheduler** | `app/scheduler.py` | Monthly cron → `run_orchestration()` which **enqueues a job per eligible broker**. |
| **Job worker** | `app/engine/job_worker.py` | A single background loop that drains the **jobs queue** one at a time and calls the right engine. |
| **Dashboard + API** | `app/web/` | The web UI and JSON endpoints. |
| **Data layer** | `app/db.py` | Raw SQL over SQLite (`state.db`), 5 tables: `brokers`, `submissions`, `confirmation_queue`, `runs`, `jobs`. |

**The flow of one opt-out:**

```
"Submit Now" (dashboard)  ──┐
                            ├─►  jobs table (queued)  ─►  job worker  ─►  email/browser engine
monthly cron (run_orch.)  ──┘                                                    │
                                                                                 ▼
                                          submission recorded ; broker emails a confirm link
                                                                                 │
                                                          inbox monitor clicks the link ─► confirmed
```

Both the on-demand "Submit Now" button **and** the monthly cron use the *same* job queue and worker — one execution path. A submit returns immediately (HTTP 202 with a `job_id`); the dashboard polls `GET /api/jobs/{id}` until it's `done`/`failed`.

## 1.5 Running things by hand (dry-run friendly)

Each engine is runnable on its own (great for debugging a single broker):

```bash
docker compose run --rm app python -m app.engine.email_engine --dry-run
docker compose run --rm app python -m app.engine.email_engine --broker acxiom --dry-run
docker compose run --rm app python -m app.engine.browser_engine --broker spokeo --dry-run
docker compose run --rm app python -m app.engine.inbox_monitor --once --dry-run
```

## 1.6 Local development

```bash
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt -r requirements-dev.txt
.venv/bin/playwright install --with-deps chromium

make check     # lint (ruff) → type-check (mypy strict) → tests (pytest, 80% floor) — the pre-commit gate
make smoke     # build + boot the container and exercise /health, /readyz, and a job end-to-end (dry-run)
```

CI mirrors this: `check`, `security` (pip-audit + secret scan + Trivy), and `smoke` (builds the image and runs `scripts/smoke.sh` against the live container).

## 1.7 Observability & health

- `GET /health` — shallow liveness (the process is up). Used by simple probes.
- `GET /readyz` — deep readiness: returns 503 unless the **DB answers and the scheduler is running**. The Docker healthcheck uses this.
- `GET /metrics` — Prometheus-style counters (brokers, submissions by status, jobs by status).
- Logs go to **stdout** (`docker compose logs -f app`); set `options.log_format: json` for structured logs.
- Failures are stored and surfaced in the dashboard (hover a failed row) with PII redacted.

## 1.8 Troubleshooting

| Symptom | Likely cause / fix |
|---------|--------------------|
| `/readyz` returns 503 | DB not reachable or scheduler not running — check `docker compose logs app`. |
| A broker job is `failed` | Hover the failed badge in the dashboard for the (redacted) reason; check logs. |
| Form broker never succeeds | It may need a CAPTCHA (set `CAPSOLVER_API_KEY` + enable) or its opt-out URL changed (the weekly `broker-urls` workflow flags URL drift). |
| Confirmation never arrives | Check the IMAP credentials and that the inbox monitor is polling (logs). |
| Dashboard says "401" | `DASHBOARD_API_KEY` is set — the UI will prompt you for it (see Part 2). |

---

# Part 2 — Non-technical user

This part assumes someone else (an engineer) already got the service running for you. Here's how to **use it** day to day and what *you* occasionally need to do by hand.

## 2.1 Opening the dashboard

Go to **`http://localhost:8080`** (or whatever address your engineer gave you) in a web browser.

If a password box (API key) appears, paste the key your engineer gave you — the dashboard remembers it on your device.

## 2.2 What you're looking at

The dashboard has four areas:

- **Stats bar** (top) — totals: how many brokers, how many opt-outs sent this cycle, how many confirmed, and how many still need manual action.
- **Pipeline** — the full list of brokers and each one's current status (e.g. *pending*, *sent*, *submitted*, *confirmed*, *failed*, or *queued/running* while it's working).
- **Manual required** — the short list of brokers that **need a human** (you). Each has a link and a note.
- **Run history** — the monthly automated runs and their results, plus an **"Export audit CSV"** button to download your proof of opt-out.

## 2.3 What happens automatically (you do nothing)

- **Once a month**, the service automatically sends/re-sends opt-out requests to every broker that's due.
- For brokers that reply with a **"confirm your request" email**, the service **reads the inbox and clicks the link for you** — you usually don't have to touch your email at all.
- Everything is recorded so there's a paper trail.

So for the large majority of brokers, **there is nothing for you to do** — just check the dashboard occasionally.

## 2.4 The steps a human has to do

**1. Manual-required brokers.** A handful of brokers legally require *you* to prove who you are (upload a photo ID, answer a verification call, etc.). The service cannot do this for you.

- Look at the **"Manual required"** panel.
- Click each broker's link, follow their opt-out process (they'll tell you what they need).
- When you've finished one, click **"Mark Done"** on that broker so the dashboard reflects it.

**2. (Optional) Opt out of one broker right now.** In the **Pipeline**, find a broker and click **"Submit Now."** The button shows progress (*queued… → running… → done*). This is handy if you don't want to wait for the monthly run.

**3. (Rarely) Check your email.** The system handles confirmation links automatically, but if a broker is stuck in the dashboard for a long time, it's worth logging into the email account to see if something needs a manual click. Tell your engineer if that happens.

## 2.5 Getting your proof of opt-out

Click **"Export audit CSV"** in the Run history panel. You'll get a spreadsheet listing each broker, what was done, when, the status, any confirmation link captured, and the **exact content that was sent** (the email body or the form fields submitted) — useful for your records or a compliance request.

## 2.6 Reading the statuses (quick glossary)

| You see… | It means… |
|----------|-----------|
| **queued / running** | The request is in progress right now. |
| **sent / submitted** | The opt-out was delivered (by email or web form). |
| **confirmed** | The broker confirmed the removal (or you clicked "Mark Done"). |
| **failed** | Something went wrong — hover it for the reason, or ask your engineer. |
| **pending** | Not yet attempted (will be picked up on the next run). |
| **Manual required** | You need to do this one by hand (see 2.4). |

## 2.7 When to call your engineer

- A broker keeps showing **failed**.
- You need to change the email account or your profile details.
- You want to expose the dashboard beyond this computer (it's local-only by default for safety).
- Anything in the dashboard looks stuck for more than a day or two.
