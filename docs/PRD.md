# Open-Delete (Privacy Cleaner)

*Automated data-broker opt-out tool — self-hosted, multi-profile, free forever.*

**Team:** Open source
**Contributors:** [PM], [Designer], [Engineer]
**Status:** Draft
**Last Updated:** 2026-07-31

---

## Problem

Data brokers collect and sell personal information — addresses, phone numbers, email addresses, family connections — without meaningful consent. Opting out manually means visiting 30+ individual websites, filling out repetitive forms, watching an email inbox for confirmation links, and repeating the process monthly as brokers re-add profiles. Existing solutions are paid SaaS subscriptions (e.g., DeleteMe, Optery), which puts privacy out of reach for families and individuals in a tight economy. Managing your data privacy should be free.

**User goal:** An individual or family wants to remove their personal data from broker databases without paying a recurring subscription. They're willing to do some initial setup (providing their profile details, creating an email account, running a Docker container) in exchange for a fully automated, ongoing opt-out process they control.

**Business goal:** Provide a free, self-hosted privacy tool that makes automated data-broker opt-out accessible to individual users and families with some technical acumen. The project is open-source (MIT), containerized for one-command deployment, and keeps all personal data on the user's own infrastructure — never on a third-party server.

**Evidence:** Personal frustration with the manual opt-out process and the cost of SaaS alternatives. The project exists because managing data privacy should not require paying a subscription or trusting another company with your personal data.

## High-Level Approach

A single Docker container that runs a monthly opt-out pipeline: email automated opt-out requests to brokers that accept them, fill and submit web forms via headless browser for brokers that require it, monitor an IMAP inbox for confirmation links and click them, and record everything in a local SQLite database. A built-in web dashboard lets the user see status across multiple household profiles, trigger on-demand submissions, and export an audit trail. Broker definitions and automation logic are declarative (YAML), shipped in versioned container images so users can pin to known-good vendor lists.

## Goals & Non-Goals

**Goals** (priority order):

1. Fully automated monthly opt-out pipeline — email, web form, and confirmation-link clicks run without manual intervention each month
2. Broad broker coverage — 30+ data brokers supported across email, web form, and manual-ID methods
3. Self-hosted, data-local — single Docker container, all personal data stays on the user's hardware
4. Multi-user / family support — one deployment covers multiple household members with separate profiles, tracked independently through the pipeline
5. Operator visibility and control — web dashboard showing pipeline status per-profile, on-demand submissions, and exportable audit trail
6. CAPTCHA handling without external paid service — automated solving that requires zero provisioning or payment from the operator
7. Versioned releases with pinned images — users reference a specific version tag for a stable broker/vendor list, or track a rolling release
8. Graceful manual fallback — brokers requiring ID verification or phone calls are surfaced clearly, not silently skipped

**Non-Goals** (explicitly out of scope):

- **SaaS / managed hosting** — the operator provisions and runs their own container; no hosted version exists
- **Mobile or desktop app** — interaction is via web dashboard on localhost only
- **Phone verification automation** — brokers requiring a phone call for verification are flagged as manual; telephony infrastructure is disproportionate to scope
- **Broker config editing from the UI** — brokers are defined declaratively in a YAML file baked into the container image
- **Real-time push notifications (WebSockets/SSE)** — dashboard uses polling; adequate for a single-operator, localhost-deployed tool
- **Per-profile API-key isolation (v1)** — v1 uses a single API key for the deployment; per-user credentials are deferred via data-model design
- **International brokers (v1)** — initial scope is US-based data brokers only

## Requirements

| # | Requirement | Priority |
|---|---|---|
| 1 | System must send automated opt-out emails to brokers that accept email requests, using the operator's SMTP credentials | P0 |
| 2 | System must automate web-form submissions via headless browser for brokers that require form-based opt-out, navigating multi-step forms and filling fields from the user's profile | P0 |
| 3 | System must monitor an IMAP inbox for opt-out confirmation emails, extract confirmation links, and click them to complete the opt-out process | P0 |
| 4 | System must run the full opt-out pipeline automatically on a monthly schedule | P0 |
| 5 | All PII must remain on the operator's local infrastructure — no data sent to third-party services except to the brokers themselves | P0 |
| 6 | System must prevent SSRF by validating navigation URLs (HTTPS-only, block private/internal IP ranges) | P0 |
| 7 | PII must be redacted from error messages and log output before persistence or display | P0 |
| 8 | Secrets (SMTP password, IMAP password, dashboard API key) must be configurable via environment variables and stored as SecretStr types, never in plaintext config files | P0 |
| 9 | Dashboard and all `/api/*` routes must be protected by an API-key authentication mechanism | P0 |
| 10 | System must handle CAPTCHA-protected forms without requiring the operator to provision or pay for an external service — solution must be free and zero-configuration | P0 |
| 11 | Operator must be able to see current pipeline status for every broker, per profile, via a web dashboard | P1 |
| 12 | Operator must be able to trigger an on-demand opt-out submission for a specific broker and profile from the dashboard | P1 |
| 13 | Operator must be able to export a complete audit trail (timestamps, broker, profile, method, status, evidence) as CSV | P1 |
| 14 | System must support multiple user profiles within a single deployment, each with separate PII fields, tracked independently through the pipeline | P1 |
| 15 | Data model must be designed to support future per-user account authentication without migration pain, even though v1 uses a single shared dashboard | P1 |
| 16 | All broker automation logic must be declarative (YAML-defined action sequences) so new brokers can be added without code changes | P1 |
| 17 | System must clearly surface brokers that require manual intervention (ID upload, phone call) so the operator knows what needs human action | P1 |
| 18 | Submission requests from the dashboard must be processed asynchronously via a background job queue — the API returns immediately with a job ID the dashboard can poll | P1 |
| 19 | System must provide structured health endpoints (/health for liveness, /readyz for readiness including DB connectivity) | P1 |
| 20 | System must ship versioned, pinned container images (e.g., `open-delete:v1.2.0`) with the broker list baked into the image, so operators can pin to a known-good vendor list | P1 |
| 21 | System must expose a Prometheus-compatible /metrics endpoint for monitoring | P2 |
| 22 | System must support dry-run mode — engines exercise all logic without sending real emails or submitting real forms | P2 |
| 23 | System must support a rolling release channel (e.g., `open-delete:latest`) for operators who want continuous broker-list and feature updates | P2 |

**Non-Requirements** (explicitly excluded):

- Real-time push notifications (WebSockets/SSE) — polling is adequate for localhost single-operator use
- Broker editing from dashboard UI — brokers are declarative YAML, updated via the release process
- Phone call automation — requires telephony infrastructure disproportionate to scope; flagged as manual
- Mobile or desktop app — web dashboard on localhost is the only UI surface
- SaaS or managed hosting — the operator provisions and runs their own container
- Per-profile API-key isolation (v1) — single deployment-wide API key; per-user credentials deferred
- International brokers (v1) — US-focused initial scope; GDPR/right-to-erasure brokers are future work

## Compatibility

| Surface | Supported? | Notes / dependencies |
|---|---|---|
| Docker (Linux amd64) | Yes | Primary target; single container, `docker compose up` |
| Docker (Linux arm64) | Yes | Raspberry Pi / Apple Silicon servers; requires Playwright base image with arm64 browsers |
| Docker (macOS) | Yes | Docker Desktop; loopback-only port binding |
| Localhost browser (dashboard) | Yes | Any modern browser (Chrome, Firefox, Safari, Edge) — vanilla JS, no CDN dependencies |
| Reverse proxy (nginx, Caddy, etc.) | Partial | Supported for TLS termination and external access; config is operator-provided. Dashboard binds `127.0.0.1` by default for safety. To expose externally, set `DASHBOARD_API_KEY`. |

## Key Flows

### 1. Initial setup

1. Operator installs Docker and clones/downloads the repo.
2. Operator creates `config.yaml` with SMTP/IMAP credentials, profile data, schedule, and options.
3. Operator sets secrets via `.env` file (or environment variables).
4. Operator runs `docker compose up -d`.
5. Container starts, runs Alembic migrations on `state.db`, seeds the broker list from `data/brokers.yaml`, and begins background services (scheduler, inbox monitor, job worker).
6. Operator opens `http://localhost:8080` in a browser, enters the dashboard API key.
7. Dashboard shows 30 brokers with pipeline status "not started."

### 2. Monthly automated run

1. On the configured cron schedule (default: 9 AM, 1st of the month), the scheduler enqueues a run.
2. Run orchestration processes brokers in order: email-method first, then form-method, then manual-method. A failure in one stage does not abort later stages.
3. For each eligible broker and profile, the appropriate engine sends the opt-out or submits the form.
4. The inbox monitor polls the IMAP inbox for UNSEEN messages, parses MIME, matches sender/link domains to known brokers, and clicks confirmation links.
5. Results are recorded in `submissions` and `runs` tables.
6. Manual-method brokers are logged to the run summary — the operator must handle them offline and mark them done via the dashboard.

### 3. On-demand submission (dashboard)

1. Operator opens the dashboard, sees the pipeline panel with per-broker status.
2. Operator clicks "Submit Now" on a specific broker for a specific profile.
3. Dashboard sends `POST /api/submit/{broker_id}` with the profile ID.
4. API enqueues a job and returns 202 with a `job_id`.
5. Dashboard polls `GET /api/jobs/{job_id}` every ~2 seconds.
6. Background worker picks up the job, dispatches to the appropriate engine.
7. On completion, the job status updates to `done` or `failed`, and the dashboard refreshes the pipeline panel.

### 4. Manual broker handling

1. Dashboard pipeline panel shows brokers with method "manual" and status "Manual required."
2. Operator follows the broker's documented opt-out process offline (e.g., uploads ID, makes a phone call).
3. Once complete, operator clicks "Mark Done" on that broker, which sends `POST /api/confirm/{broker_id}`.
4. The submission record is updated to `confirmed` status and included in the audit trail.

### 5. Version upgrade

1. Operator reads the release changelog to see what changed (brokers added/removed, schema changes, breaking changes).
2. Operator updates the image tag in `docker-compose.yml` (e.g., `open-delete:v1.2.0` → `open-delete:v1.3.0`).
3. Operator runs `docker compose pull && docker compose up -d`.
4. Container starts, runs any new Alembic migrations against the existing `state.db`.
5. Operator opens the dashboard to confirm everything is healthy.

## Key Logic

### Pipeline ordering
Opt-outs run sequentially by method: email first, then form, then manual. Within each method group, brokers are processed one at a time, with a configurable inter-request delay to avoid rate-limiting.

### PeopleConnect group deduplication
Seven brokers share the same ownership group (PeopleConnect). They all use the same underlying suppression URL. Only the group leader (BeenVerified) runs the full form submission; the other six members are skipped to avoid duplicate submissions. The group leader's result is recorded for all members.

### Skip and re-list logic
Each broker has a `processing_days` field. After a successful submission, that broker is skipped on subsequent runs until the configured number of days has elapsed (prevents re-submitting too frequently). Brokers can also specify `re_list_after_days` to control how long to wait before a previously-completed broker becomes eligible again.

### Job queue lifecycle
On-demand submissions go through a `jobs` table with a strict FSM: `queued` → `running` → `done` | `failed`. A single persistent background worker drains jobs sequentially. On container restart, any orphaned `running` jobs are re-enqueued. If a broker already has an active (queued or running) job, a new submission request returns the existing job ID (dedup).

### Template resolution (email)
Email templates are selected by priority: the broker's `preferred_template` field → the config `default_template` → `TEMPLATE_GENERIC` as fallback. Templates are Jinja2 plain-text with `{{variable}}` substitution from the profile fields.

### Action dispatch (browser)
Form automation is driven by declarative action lists in YAML. Seven action types are supported: `navigate`, `fill`, `click`, `wait`, `select_option`, `screenshot`, `extract`. Unknown action types raise an error. Template variables in action values (e.g., `{{first_name}}`, `{{email}}`) are resolved from the profile at runtime.

### CAPTCHA
Brokers that require CAPTCHA have a `requires_captcha: true` metadata flag. The solving approach is triggered by this flag, not by an explicit action type. The solver must work without the operator provisioning an external API key.

### Dry-run mode
When `options.dry_run: true` is set in config, engines execute all logic (template resolution, form navigation, action dispatch) but do not actually send emails or submit forms. Job queue, health endpoints, and dashboard operate normally — dry-run is purely an engine-level override.

### SSRF protection
All navigation URLs in browser automation are validated before use: HTTPS is enforced, and the resolved IP address is checked against private/internal ranges (RFC 1918, loopback, link-local). Invalid URLs are rejected before the browser navigates.

### PII redaction
All error messages are passed through `app.redaction.redact_error()` before being persisted to the database or displayed in the dashboard. This strips email addresses, names, street addresses, phone numbers, and other PII patterns from error text.

---

## 🟢 Sign-off

| Reviewer | Team/Role | Status |
|---|---|---|
| | PM | |
| | Engineering | |
| | Design | |

---

## Appendix

### Launch Plan

**Key Milestones**

| Target Date | Milestone | Description | Exit Criteria |
|---|---|---|---|
| | v1.0 — Single-user release | Current feature set (single profile, all six phases, P0 hardening) | `make check` green, smoke test passes, 30 brokers covered |
| | v1.1 — Multi-profile | Multiple profiles per deployment, data model ready for future auth | All existing tests pass, new profile-aware tests, DB migration tested |
| | v1.2 — CAPTCHA zero-config | CAPTCHA solving without user-provided API key | All CAPTCHA-gated brokers pass in dry-run mode |
| | v1.3 — Versioned releases | Tagged images, release changelog, upgrade docs, CI publishes images | `docker pull open-delete:v1.3.0` works, smoke test passes on fresh pull |
| | v2.0 — Multi-account | Per-user login, isolated dashboards | Existing profile data migrates cleanly, auth gate tested |

**Operational Checklist**

| Team | Needed? | Action |
|---|---|---|
| Release engineering | Yes | CI/CD pipeline for versioned container images, changelog automation |
| Docs | Yes | Setup guide, upgrade guide, recommended email provider guide |
| Community | Yes | CONTRIBUTING.md, issue templates, broker YAML contribution guide |
| Security | Yes | SSRF review, secret-handling audit, dependency scanning in CI |

### Changelog

| Date | Description |
|---|---|
| 2026-07-31 | Initial PRD drafted (reverse-engineered from existing product) |

### Open Questions

- **Geographic scope.** The 30 brokers are all US-based. Is US-only the intended scope for v1? GDPR/right-to-erasure brokers would require a separate dataset, different legal templates, and different CAPTCHA challenges. *(If international is ever on the table, that's a distinct broker YAML file and likely a separate epic.)*

- **Profile data model impact on existing code.** The current codebase has a single profile (name, email, address, phone) in `config.yaml`. Multi-profile means either multiple config sections, a separate profiles table in the DB, or both. This touches every engine — what's the migration path from single-profile to multi-profile for existing operators? *(Key architectural decision — needs a design doc before v1.1 work starts.)*

- **Broker list maintenance model.** If the broker YAML is baked into the container image, someone has to verify URLs still work and update selectors when broker websites change. Is this a maintainer responsibility, community PRs, an automated CI job, or a combination? Broken selectors are a different problem from dead URLs — the existing `broker-urls` CI workflow only checks URL liveness, not whether the form automation still works.

- **Opt-out effectiveness verification.** Some brokers "accept" a submission but never actually remove the profile. The system records "submitted" — is that sufficient, or should there be periodic re-checking (search for your profile on broker sites to verify removal)? This is a fundamentally different capability from submitting opt-outs.

- **Schema migration between versions.** What is the user-facing upgrade story when schema changes between versions? Running Alembic migrations in the container handles this technically, but the user needs documentation: what happens to their data, whether downgrades are supported, and how to back up `state.db` before upgrading.

- **Email deliverability and provider guidance.** Sending 30 opt-out emails from a personal Gmail SMTP may hit rate limits or land in spam. Some providers require app passwords (Gmail) or bridges (ProtonMail). Is there a recommended email provider or setup guide? Should the engine include retry/backoff for SMTP failures?

- **Broker Terms of Service.** Automated form submission may violate some brokers' ToS. Is this a documented risk the operator accepts? SaaS competitors operate in this space, but they have legal teams. This may need a disclaimer in the README or setup guide.

- **CAPTCHA solution research.** Free and zero-config CAPTCHA solving is a P0 requirement. Options to research: open-source solvers, audio CAPTCHA fallback, project-provided bundled API key, human-in-the-loop approaches. The feasibility and maintenance burden of each needs evaluation before committing to an approach.

- **Per-profile method eligibility.** Does every profile run against every broker, or are there cases where a broker only applies to some profiles (e.g., if one family member already opted out and was re-added, but others never were)? Is it always "all profiles × all eligible brokers"?

- **Release versioning contract.** What does a major version bump mean? "We dropped 3 brokers and changed the DB schema"? Operators pinning to versions need to know the contract: what's safe within a minor release, what requires a major, and whether the operator is expected to read a changelog before every upgrade.

### FAQs

*[To be populated as questions arise from early users and contributors.]*

### Narrative

Sam and Jordan live together with their two kids. They've been privacy-conscious for years, but after a friend showed them how much of their personal data was visible on a people-search site, they wanted out. Sam looked into DeleteMe and Optery — but $100-300/year per person, times four family members, was out of reach. Jordan is comfortable with Docker and had an old Raspberry Pi sitting unused. They set up open-delete one Saturday afternoon: created a Gmail account for opt-outs, configured four profiles, started the container. Within the first week, all 30 automated brokers had been submitted. The dashboard showed 4 brokers that required manual ID upload — they handled those over the next few evenings. Every month, the scheduler runs automatically. When a broker redesigns their form and breaks a selector, Sam upgrades to the latest pinned image. The audit CSV is their peace of mind — dated proof of every opt-out, stored on their own hardware, no subscription, no third party involved.

### Mistake Checklist

*Run through with the PM before marking the PRD complete. Each item must be addressed explicitly, even if the answer is "not applicable."*

- **Compatibility**: Docker on Linux amd64/arm64, macOS. Localhost browser. Reverse proxy partial. Single-surface for v1; no platform-split complexity. ✓ Addressed in Compatibility section.
- **Localization/globalization**: US-only for v1. International brokers are a deferred item with open question in appendix. Date formats, legal templates would change for non-US scope. ✓ Deferred.
- **Permissions & access**: v1 uses a single deployment-wide API key for the dashboard. Multi-profile shares one dashboard. Per-user authentication is deferred to v2.0, with the data model designed to support it. ✓ Addressed.
- **Reporting/analytics**: No analytics in the SaaS sense. The `/metrics` endpoint exposes Prometheus counters for monitoring. The audit CSV is the operator's reporting tool. No separate instrumentation plan needed. ✓ Addressed.
- **Pricing/packaging**: Free, open-source, MIT licensed. No pricing tiers, no paywall. ✓ Not applicable.
- **Migration/backward compatibility**: Alembic migrations handle schema changes. The user-facing upgrade story (backup before upgrade, support for downgrades) is an open question. Single-profile → multi-profile migration path is an open question. ✓ Tracked in open questions.
- **Failure and edge states**: Error handling is designed in — PII redaction, per-job failure recording, manual broker surfacing, dry-run mode. SSRF protection covers malicious URLs. The job queue re-enqueues orphaned jobs on restart. ✓ Addressed in Key Logic.
- **Support/CS readiness**: Open-source project — CONTRIBUTING.md, issue templates, and setup documentation serve as support infrastructure. No dedicated support team. A recommended email provider guide is an open question. ✓ Addressed.
- **Legal/risk/privacy**: PII stays on operator infrastructure. Secrets are never in config files. SSRF protection prevents PII exfiltration via malicious navigation. Broker ToS risk is an open question — may need a disclaimer. ✓ Partially addressed; ToS question tracked.
- **Rollback plan**: Operators pin to versioned images. Rolling back means changing the image tag and restarting. Schema downgrades via Alembic are technically possible but not yet documented. ✓ Partially addressed.
- **Dependencies**: Requirements are Docker, a container runtime, an email account with SMTP+IMAP, and a browser for dashboard access. No external service dependencies (CAPTCHA being the open research item — current implementation uses CapSolver with a user-provided API key). ✓ Tracked.
- **Definition of done for each launch phase**: v1.0 through v2.0 milestones defined in Launch Plan with exit criteria. Each should be measurable by `make check` + smoke test. ✓ Addressed.
