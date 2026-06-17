# Architecture Gap Analysis

**Status:** Living document — last reviewed after Phase 6 (web dashboard) merge.
**Scope:** Operability, security, supply-chain, and process gaps around an otherwise
solid application core. The engine layer (config → db → engines → scheduler) is well
built; the gaps are at the *edges*.

## How this is prioritized

| Tier | Meaning |
|------|---------|
| **P0** | Must be addressed before any deployment reachable beyond `localhost`. Security / data-leak class. |
| **P1** | Maintainability & operability. Needed before this runs unattended on a real schedule. |
| **P2** | Polish & longevity. Raises the floor; not blocking. |

Each item below maps 1:1 to a GitHub issue ("epic"); the **beads** are the atomic,
dependency-ordered tasks inside that issue. This mirrors the project's existing
bead-by-bead convention in `IMPLEMENTATION_PLAN.md`.

> Note: the `bd` (beads) CLI is not installed in this environment and
> `.beads/issues.jsonl` is empty, so **GitHub Issues are the canonical tracker**.
> If the beads CLI is later installed, these can be imported from the issues.

### Issue index

| Item | Issue | Item | Issue |
|------|-------|------|-------|
| P0-1 API auth | [#5](https://github.com/gnostichumor/privacy-cleaner/issues/5) | P1-3 env paths | [#10](https://github.com/gnostichumor/privacy-cleaner/issues/10) |
| P0-2 secrets | [#6](https://github.com/gnostichumor/privacy-cleaner/issues/6) | P1-4 supply chain | [#11](https://github.com/gnostichumor/privacy-cleaner/issues/11) |
| P0-3 .dockerignore | [#7](https://github.com/gnostichumor/privacy-cleaner/issues/7) | P2-1 governance | [#12](https://github.com/gnostichumor/privacy-cleaner/issues/12) |
| P1-1 job queue | [#8](https://github.com/gnostichumor/privacy-cleaner/issues/8) | P2-2 healthcheck | [#13](https://github.com/gnostichumor/privacy-cleaner/issues/13) |
| P1-2 observability | [#9](https://github.com/gnostichumor/privacy-cleaner/issues/9) | P2-3 broker URL check | [#14](https://github.com/gnostichumor/privacy-cleaner/issues/14) |
| | | P2-4 E2E smoke | [#15](https://github.com/gnostichumor/privacy-cleaner/issues/15) |
| | | P2-5 audit trail | [#16](https://github.com/gnostichumor/privacy-cleaner/issues/16) |

## What's already strong (so we don't regress it)

- Clean all-async layering; raw parameterized SQL with (de)serialization owned in one place (`app/db.py`).
- Declarative, data-driven form automation (`brokers.yaml` actions) with an action allow-list.
- SSRF protection (https-only + private-IP blocking) and PII redaction of errors before DB writes.
- Strict mypy, ruff, 85% coverage gate, pre-commit hooks, and now green CI.
- Sensible safety defaults: ID-verification brokers forced to `method: manual`; CAPTCHA gated behind a feature flag.

---

## 🔴 P0 — Pre-deployment blockers

### P0-1 — Dashboard & API have no authentication
**Observed:** `app/web/routes.py` has zero auth; `POST /api/submit/{id}` and
`POST /api/confirm/{id}` trigger real outbound legal requests. Anyone who can reach
`:8080` can fire them. `docker-compose.yml` publishes `8080:8080` on all interfaces.

**Risk:** Unauthenticated remote trigger of outbound actions; trivially abused if the
port is ever exposed (home network, cloud VM, misconfigured proxy).

**Direction:** A single shared-secret API key enforced via a FastAPI dependency on all
state-changing routes (and ideally all `/api/*`), read from the environment. Bind the
published port to `127.0.0.1` by default in compose. Document a reverse-proxy + real
auth path for multi-user. Consider CSRF posture for the browser-driven POSTs.

**Beads:**
- [ ] Add `dashboard_api_key` (SecretStr) to config/env, loaded at startup.
- [ ] `require_api_key` FastAPI dependency; 401 when missing/mismatched.
- [ ] Apply to all `/api/*` routes (read + write); leave `/health` open for probes.
- [ ] Front-end: send the key (header) from `index.html` fetches; prompt/store locally.
- [ ] Bind compose port to `127.0.0.1:8080` by default.
- [ ] Tests: 401 without/with-wrong key, 200 with key, `/health` stays open.

### P0-2 — Secrets stored as plaintext in `config.yaml`
**Observed:** `EmailConfig.smtp_password` / `imap_password` and `CaptchaConfig.api_key`
are bare `str` fields (`app/config.py`); the mounted `config.yaml` holds live creds, and
`.env` already contains a real Google app password.

**Risk:** Credential sprawl across `config.yaml` + `.env`; easy to leak via logs, image
layers, or backups. No guardrail against committing or world-readable secrets.

**Direction:** Type secret fields as Pydantic `SecretStr`; source them from environment
(pydantic-settings is already a dependency) so `config.yaml` carries only non-secret
config. Add a startup check that refuses to boot if a config file containing secrets is
world-readable. Never log secret values.

**Beads:**
- [ ] Convert password/api_key fields to `SecretStr`.
- [ ] Bind secrets from env via pydantic-settings; keep `config.yaml` secret-free.
- [ ] Startup guard: warn/refuse on world-readable secret files.
- [ ] Audit log/error paths to confirm no secret is ever rendered.
- [ ] Docs: update `config.example.yaml` + README to the env-based secret flow.

### P0-3 — No `.dockerignore`
**Observed:** Dockerfile `COPY . .` with no `.dockerignore`, so the build context ships
`.env`, `.git`, `.venv`, `state.db`, `__pycache__`, `.coverage`, screenshots into the image.

**Risk:** Secret leak into image layers; large, slow, non-reproducible builds.

**Direction:** Add `.dockerignore` mirroring `.gitignore` plus `.git`, `.venv`, `tests/`,
caches, and local DB/state.

**Beads:**
- [ ] Add `.dockerignore`.
- [ ] Verify `docker build` context shrinks and `.env`/`state.db` are absent from the image.

---

## 🟡 P1 — Maintainability & operability

### P1-1 — `POST /api/submit` blocks the request on the engine
**Observed:** the route awaits `run_broker_form()` inline; a real form submit can take
~30s and will time out behind a proxy. Documented trade-off in `docs/phase-6-plan.md`.

**Direction:** Move long-running submits to a background job model — a job/task table
with `pending → running → done/failed` that the submit route enqueues and the dashboard
polls. Unlocks per-run progress and removes the timeout cliff.

**Beads:**
- [x] Dedicated `jobs` table (queued/running/done/failed) + `POST /api/submit` enqueues (202) with active-job dedup.
- [x] Background worker (`process_job_queue`, persistent lifespan task) drains the queue sequentially; re-enqueues orphaned `running` jobs on startup.
- [x] `GET /api/jobs/{id}` for polling; `get_pipeline().active_job_status` surfaces in-flight work after reload.
- [x] Front-end: "Submit Now" → queued → poll → final status; pipeline badge reflects active jobs.
- [x] Tests for enqueue/transition/terminal/dedup/requeue states.

> **Scope:** dashboard on-demand submits *and* the monthly cron now share one execution path — `run_orchestration` enqueues `run_id`-tagged jobs (bead `open-delete-bpi`, done) that the worker drains, with `reconcile_run` keeping run counts current. Design: `docs/superpowers/specs/2026-06-16-job-queue-design.md`.

### P1-2 — Observability is stdout logging only
**Observed:** `logging` to stdout; `/health` returns `{status: ok}` without checking DB,
IMAP, or scheduler; run/submission *failures* are stored but not surfaced with reasons in
the UI.

**Direction:** Structured (JSON) logging; a real readiness endpoint that checks DB +
scheduler liveness; surface `submissions.error_message` and run failure detail in the
dashboard. Optionally expose minimal Prometheus-style metrics.

**Beads:**
- [x] Structured logging formatter (`JsonFormatter`; `log_format: text|json`, default text). `setup_logging()` now wired into the lifespan (previously defined but never called).
- [x] Deep readiness check at `/readyz` (DB `SELECT 1` + `scheduler.running`, 503 when not ready); `/health` stays shallow (liveness). Scheduler exposed via `main.get_scheduler()`. P2-2 compose healthcheck should target `/readyz`.
- [x] Surface failure reasons per broker (`submissions.error_message` via `get_pipeline().last_error`) *and* per run (`runs.error_detail`, added by migration `b1f2c3d4e5f6`); dashboard shows them as a tooltip + inline note. Email-engine error path now redacted via shared `app.redaction.redact_error`.
- [x] `/metrics` counters (brokers/submissions/jobs by status), Prometheus text exposition, unauthenticated like `/health`.

### P1-3 — Config & DB paths are hardcoded
**Observed:** `app/main.py` hardcodes `/app/config.yaml` and `/app/state.db`; tests must
monkeypatch module globals (`main._db`) to inject state.

**Direction:** Read paths from env (`CONFIG_PATH`, `DATABASE_PATH`) with the container
defaults retained. Makes local/CI/container behavior identical and simplifies tests.

**Beads:**
- [x] Env-driven config/db paths with current defaults (`CONFIG_PATH` / `DATABASE_PATH` via `config.get_config_path()` / `get_database_path()`).
- [x] Refactor lifespan + engine CLIs to use them; lifespan test asserts env-driven paths.

### P1-4 — Supply-chain hygiene missing
**Observed:** `.github/` has only `ci.yml`; no Dependabot/Renovate, no `pip-audit`/Trivy,
no CODEOWNERS; `detect-secrets` runs in pre-commit but isn't enforced in CI. Dependencies
are pinned across two `requirements*.txt` files with no hash-locked lockfile.

**Direction:** Add Dependabot (pip + actions), a `pip-audit` (or `uv pip audit`) CI step,
image scanning, CODEOWNERS, and move to a hash-locked lockfile (`uv` preferred — also
collapses the two-file split). For a *security* tool this is table stakes.

**Beads:**
- [x] `.github/dependabot.yml` (pip + github-actions + docker).
- [x] CI: dependency audit (`pip-audit` on runtime + dev) + Trivy filesystem scan. Trivy *image* scan deferred to the P2-4 container job (avoids building the heavy Playwright image twice).
- [x] CI: enforce secret scan (`detect-secrets-hook` against `.secrets.baseline`).
- [x] CODEOWNERS.
- [x] Evaluate `uv` lockfile migration (spike `open-delete-uxq`) — **evaluated, deferred.** High-churn (reworks Dockerfile + CI + Makefile + CONTRIBUTING) for marginal benefit; the pinning/audit need is already met by exact-pinned `requirements*.txt` + Dependabot + `pip-audit` + Trivy. Revisit only if hash-verified installs become a specific requirement.

---

## 🟢 P2 — Polish & longevity

### P2-1 — Governance files ✅
**Observed:** no `LICENSE`, `CONTRIBUTING.md`, `SECURITY.md`, or `CHANGELOG.md`.
**Direction:** Add them. `LICENSE` is legally important before sharing; `SECURITY.md`
sets a disclosure path (apt for this domain).
**Beads:**
- [x] `LICENSE` (MIT), `SECURITY.md`, `CONTRIBUTING.md`, `CHANGELOG.md` (Keep a Changelog).

### P2-2 — Compose healthcheck ✅
**Observed:** `docker-compose.yml` has `restart: unless-stopped` but no `healthcheck`.
**Direction:** Add a `healthcheck` hitting `/health` (or `/livez`) so Docker knows true health.
**Beads:**
- [x] compose `healthcheck` (`curl -fsS /readyz`, 30s interval, 15s start_period); kept `restart: unless-stopped`. Targets the deep `/readyz` probe so Docker only reports healthy when DB + scheduler are up. Live-verified: container reaches `healthy`.

### P2-3 — Broker data as code-with-tests ✅
**Observed:** `brokers.yaml` is the highest-churn, highest-risk asset; opt-out URLs rot,
and the only safeguard is a "verify before changing" note.
**Direction:** A periodic, network-gated job that pings opt-out URLs and flags 404s/redirects;
turn the manual warning into an automated check (separate from the unit suite).
**Beads:**
- [x] URL-liveness checker script — `scripts/check_broker_urls.py` (pure `classify()` + `httpx` orchestration); `tests/test_check_broker_urls.py` covers the logic via `httpx.MockTransport`, no real network.
- [x] Scheduled (cron/CI) run — `.github/workflows/broker-urls.yml` runs weekly + on `workflow_dispatch`, separate from the unit suite.
- [x] Report drift — prints one line per broker + a summary, exits 1 on any `drift` (404/5xx/cross-host redirect); unreachable is a warning, not a hard failure.

### P2-4 — End-to-end / container smoke test in CI ✅
**Observed:** strong unit coverage, but nothing exercises the real container; the Python
3.10, import-path, and CI-browser bugs *only* surfaced when we actually ran Docker.
**Direction:** A lightweight CI job that builds the image, boots it with a throwaway
config, and curls the endpoints. Would have caught all three regressions.
**Beads:**
- [x] `scripts/smoke.sh` — hermetic `docker run` with a throwaway dry-run config + empty DB; asserts /health, /readyz, broker seeding, and a full job submit→poll→done; dumps container logs on failure. `make smoke` runs it locally.
- [x] CI `smoke` job — builds the image with buildx + gha layer cache, then runs the script (`SKIP_BUILD=1`) against the live container.

### P2-5 — Proof-of-opt-out / audit trail ✅
**Observed:** the most valuable output of a privacy tool is *evidence*, which isn't
persisted/exported today.
**Direction:** Persist and allow export of per-broker request artifacts (timestamp, what
was sent, confirmation link) for compliance and user assurance.
**Beads:**
- [x] `get_audit_records()` joins brokers + submissions + confirmation links into per-submission evidence; `GET /api/audit` (JSON) + `GET /api/audit.csv` (download); dashboard "Export audit CSV" button.
- [x] Capture the *literal content sent* — `submissions.sent_content` (migration `e4f5a6b7c8d9`) stores the rendered email body (email engine) and the resolved form-field summary (browser engine); surfaced in `/api/audit` + the CSV. (bead `open-delete-iu7`, done.)

---

## Suggested execution order

```
P0-3 (.dockerignore)      ── trivial, do first
P0-2 (secrets/SecretStr)  ── unblocks safe logging + image
P0-1 (API auth)           ── depends on config plumbing from P0-2
        │
P1-3 (env paths) ── small, eases everything downstream
P1-1 (job queue) · P1-2 (observability) · P1-4 (supply chain)  ── parallelizable
        │
P2-* ── independent, pick up as capacity allows
```

The through-line: the *application* is well-built; the *system around it* (auth, secrets,
supply chain, operability, real-environment testing) is thin — which is exactly the class
of problem the first real Docker run exposed three times over.
