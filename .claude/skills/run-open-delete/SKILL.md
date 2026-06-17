---
name: run-open-delete
description: Build, launch, drive, and screenshot the privacy-cleaner (open-delete) app — a Dockerized FastAPI + SQLite + Playwright data-broker opt-out service with a web dashboard. Use when asked to run, start, build, boot, smoke-test, screenshot, or exercise the app / dashboard / API (not just the unit tests).
---

# Run open-delete (privacy-cleaner)

A single Docker container: FastAPI + aiosqlite + a headless-Playwright browser engine, with a
web dashboard at `http://localhost:8080` and a JSON/CSV API. It emails + web-form opt-out
requests to data brokers and runs a monthly cron.

**How it's driven here:** the committed **`scripts/smoke.sh`** (`make smoke`) builds the image,
boots a throwaway container, and exercises the real HTTP surface end-to-end (`/health`,
`/readyz`, broker seeding, a full job `submit → poll → done`, dashboard HTML). That script is
the harness — start there. For the GUI, screenshot the dashboard with the bundled Playwright
driver. For ad-hoc poking, `curl` a `make run` container.

All paths below are relative to the repo root (the unit). The bundled driver is at
`.claude/skills/run-open-delete/screenshot.py`.

## Prerequisites

- **Docker** — the only requirement for the agent path (`make smoke`) and `make run`.
- **For the screenshot driver + local dev** (Python tooling, not needed for `make smoke`):
  ```bash
  python3.12 -m venv .venv
  .venv/bin/pip install -r requirements.txt -r requirements-dev.txt
  .venv/bin/playwright install --with-deps chromium
  ```

## Run (agent path) — `make smoke`

Self-contained and safe (dry-run: no real outbound requests). Builds, boots a throwaway
container with a temp config + DB, drives it, asserts, and tears down. This is the fastest way
to prove the whole app works:

```bash
make smoke
```

Ends with `==> SMOKE PASSED`. It runs `scripts/smoke.sh`, which you can also call directly;
`SKIP_BUILD=1 bash scripts/smoke.sh` reuses an already-built `open-delete-app:latest` image.

## Run (interactive) — `make run` + curl

To poke a live container (and to screenshot the dashboard) you need a real `config.yaml` and an
existing `state.db` **file** — the compose bind-mounts both, and Docker turns a *missing* mount
source into a directory, which crashes the app (see Gotchas). Create a safe dry-run config:

```bash
cat > config.yaml <<'YAML'
profile:
  first_name: "Smoke"
  last_name: "Test"
  email: "smoke@example.test"
  addresses:
    - street: "123 Test St"
      city: "Testville"
      state: "TS"
      zip: "00000"
email:
  smtp_host: "localhost"
  default_template: "TEMPLATE_GENERIC"
options:
  dry_run: true        # never fire real opt-out requests while poking
  log_level: "INFO"
YAML
: > state.db            # the mount source MUST exist as a file (not a dir)

make build              # first time only; builds open-delete-app:latest
make run                # docker compose up -d  (binds 127.0.0.1:8080)
until curl -fsS http://127.0.0.1:8080/readyz >/dev/null 2>&1; do sleep 2; done
make import-brokers     # seed the 30 brokers into the DB
```

Then drive the API (verified end-to-end this session):

```bash
B=http://127.0.0.1:8080
curl -fsS $B/health     # {"status":"ok"}
curl -fsS $B/readyz     # {"status":"ready","checks":{"database":"ok","scheduler":"ok"}}
curl -fsS $B/metrics | grep brokers_total   # privacy_cleaner_brokers_total 30

# enqueue an opt-out job for the first email broker, then poll it to a terminal state
BID=$(curl -fsS $B/api/pipeline | python3 -c "import sys,json;print(next(r['broker_id'] for r in json.load(sys.stdin) if r['method']=='email'))")
JOB=$(curl -fsS -X POST $B/api/submit/$BID | python3 -c "import sys,json;print(json.load(sys.stdin)['job_id'])")
curl -fsS $B/api/jobs/$JOB     # {"id":...,"status":"queued|running|done|failed",...}

curl -fsS $B/api/audit.csv | head -1   # proof-of-opt-out CSV header
```

`POST /api/submit/{id}` returns **202** with a `job_id`; a background worker drains the job
(`queued → running → done`). Manual-method brokers are rejected (400). When `DASHBOARD_API_KEY`
is set on the server, all `/api/*` routes need an `X-API-Key` header (`/health`, `/readyz`,
`/metrics` stay open).

Stop with `make down`.

## Screenshot the dashboard (GUI surface)

`chromium-cli` isn't available here, so the bundled Playwright driver does it (against a live
`make run` container). Verified this session — produces a full-page PNG of the 4-panel
dashboard:

```bash
.venv/bin/python .claude/skills/run-open-delete/screenshot.py http://127.0.0.1:8080 /tmp/dashboard.png
```

Writes `/tmp/dashboard.png`. If the server has `DASHBOARD_API_KEY` set, pass it so the panels
authenticate: `API_KEY=<key> .venv/bin/python .claude/skills/run-open-delete/screenshot.py`.

## Run (human path)

`make run` then open `http://localhost:8080` in a browser (the dashboard has Submit/Mark-Done
buttons, a manual-required list, run history, and an Export-audit-CSV button). Headless, there's
no browser — use the screenshot driver above instead.

## Test

```bash
make check     # ruff lint+format + mypy (strict) + pytest (≥80% coverage gate)
```

`make check` needs the `.venv` from Prerequisites. The real-Playwright browser tests need the
chromium binary (`playwright install`).

## Gotchas (battle scars from this container)

- **Missing `./state.db` (or `./config.yaml`) → crash loop.** `docker-compose.yml` bind-mounts
  `./state.db` and `./config.yaml`. If a source file is *absent*, Docker creates an empty
  **directory** there; the app then fails with `sqlite3.OperationalError: unable to open
  database file` and the container restarts forever. Always `: > state.db` and
  `cp config.example.yaml config.yaml` (or the heredoc above) before `make run`. `make smoke`
  sidesteps this — it mounts temp files it creates itself.
- **`make run` reuses an old `state.db` after a schema change.** Startup runs `init_db`, which
  only does `CREATE TABLE IF NOT EXISTS` — it never `ALTER`s an existing table. A `state.db`
  created before a migration (e.g. missing `jobs.run_id` or `submissions.sent_content`) makes
  `POST /api/submit` and `/api/audit.csv` return **500** (`no such column`). Fix: run the
  Alembic migrations against it (`DATABASE_URL=sqlite:///$PWD/state.db .venv/bin/alembic upgrade
  head`) or just delete `state.db` and let `init_db` recreate the current schema. A clean
  checkout has no `state.db`, so this only bites after iterative schema work.
- **`config.yaml` and `state.db` are git-ignored** — a clean checkout has neither; create them
  (above) before `make run`.
- **The published port binds to `127.0.0.1:8080` only** (by design — the API triggers real
  outbound legal requests). It's not reachable from other hosts without a reverse proxy.
- **`make smoke` builds the full Playwright image** (~minutes cold; cached after). In CI the
  `smoke` job uses buildx layer caching.

## Troubleshooting

| Symptom | Fix |
|---|---|
| Container `Restarting`, log `unable to open database file` | `./state.db` got mounted as a dir. `make down && rm -rf state.db && : > state.db && make run`. |
| `POST /api/submit` or `/api/audit.csv` → 500 | Stale `state.db` schema. Run Alembic `upgrade head` against it, or delete it and restart. |
| `/readyz` → 503 | DB unreachable or scheduler not running — `docker compose logs app`. |
| `make run` then `curl localhost:8080` connection refused | Still booting; wait for `/readyz` (the `until` loop above). |
