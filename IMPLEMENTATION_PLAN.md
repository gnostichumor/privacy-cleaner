# privacy-cleaner — Implementation Plan

## Dependency graph

Phase ordering is linear (1 → 2 → 3 → 4 → 5 → 6), but specific beads block others:

```
Phase 1 ─┬─ 1.1 Config ─────────→ 1.4 Main ─→ 4.3 Monitor wiring
          │                                └→ 5.4 Scheduler wiring
          │                                └→ 6.x Dashboard routes
          ├─ 1.2 DB schema ──→ 1.3 Migration
          │                 └─→ 1.5 Import script
          │                 └─→ 2.x Batch runners (shared get_eligible_brokers)
          │                 └─→ 3.x Batch runners
          │                 └─→ 4.1-4.2 IMAP + confirmation
          │                 └─→ 5.2-5.3 Orchestration + run summaries
          │                 └─→ 6.x Dashboard API routes
          ├─ 1.6 Move brokers.yaml ─→ 1.8 Define actions
          └─ 1.8 Define actions ──────→ 3.x Browser engine (blocked without actions)
```

**Key block: Bead 1.8 must complete before Phase 3 starts.** The browser engine has nothing to drive without action sequences.

---

## Phase 1 — Foundation

### Bead 1.1 — Implement Pydantic v2 config models (`app/config.py`)

**What to implement:**

Define these Pydantic v2 models, all in `app/config.py`:

```python
class Address(BaseModel):
    street: str
    city: str
    state: str
    zip: str

class ProfileConfig(BaseModel):
    first_name: str
    last_name: str
    email: str
    phone: str = ""
    addresses: list[Address]  # at least one required; add validator

class EmailConfig(BaseModel):
    smtp_host: str
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    imap_host: str = ""
    imap_port: int = 993
    imap_user: str = ""
    imap_password: str = ""
    default_template: str = "TEMPLATE_GENERIC"
    # default_template validated against known template names

class ScheduleConfig(BaseModel):
    cron: str = "0 9 1 * *"       # monthly, 9am on the 1st
    batch_size: int = 10
    inter_request_delay_seconds: int = 5
    re_lists_after_days: int = 30  # skip broker if submitted within this window

class CaptchaConfig(BaseModel):
    provider: str = "capsolver"
    api_key: str = ""

class OptionsConfig(BaseModel):
    screenshot_on_error: bool = True
    dry_run: bool = False
    log_level: str = "INFO"

class Config(BaseModel):
    profile: ProfileConfig
    email: EmailConfig
    schedule: ScheduleConfig
    captcha: CaptchaConfig
    options: OptionsConfig
```

Implement `load_config(path: str) -> Config`:
- Read YAML with PyYAML
- Validate with Pydantic v2
- On missing required fields, raise a clear error message naming the missing field
- Coerce types where safe (int-as-string -> int)

**Files modified:** `app/config.py`

**Tests:** `tests/test_config.py`
- Valid config loads and returns correct types
- Missing profile field raises error with field name in message
- Empty addresses list raises validation error
- `default_template` invalid value raises error
- `batch_size` defaults to 10 when omitted
- `cron` defaults to `"0 9 1 * *"` when omitted
- `re_lists_after_days` accessible via `config.schedule.re_lists_after_days`

**Verify:** `make check` passes; `python -c "from app.config import load_config; c = load_config('config.example.yaml'); print(c.model_dump_json(indent=2))"` prints valid JSON.

---

### Bead 1.2 — Implement DB schema + full CRUD (`app/db.py`)

**What to implement:**

All async, raw SQL with parameterized queries. No ORM. Use `logging.getLogger(__name__)` throughout.

**`init_db()` — create 4 tables with this exact DDL:**

```sql
CREATE TABLE IF NOT EXISTS brokers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    method TEXT NOT NULL CHECK(method IN ('email','form','manual')),
    email TEXT,
    opt_out_url TEXT,
    ownership_group TEXT,
    suppression_url TEXT,
    email_fallback TEXT,
    requires_profile_url INTEGER DEFAULT 0,
    requires_captcha INTEGER DEFAULT 0,
    requires_email_confirmation INTEGER DEFAULT 0,
    requires_id_verification INTEGER DEFAULT 0,
    requires_phone_verification INTEGER DEFAULT 0,
    captcha_solvable INTEGER DEFAULT 0,
    processing_days INTEGER,
    preferred_template TEXT,
    notes TEXT,
    actions TEXT,  -- JSON array of declarative action objects
    created_at TEXT DEFAULT (datetime('now')),
    updated_at TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS submissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    broker_id INTEGER NOT NULL REFERENCES brokers(id),
    status TEXT NOT NULL CHECK(status IN ('pending','sent','submitted','confirmed','failed','skipped')),
    error_message TEXT,
    submitted_at TEXT DEFAULT (datetime('now')),
    confirmed_at TEXT,
    run_id INTEGER REFERENCES runs(id)
);

CREATE TABLE IF NOT EXISTS confirmation_queue (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    submission_id INTEGER NOT NULL REFERENCES submissions(id),
    broker_domain TEXT NOT NULL,
    confirmation_link TEXT,
    email_subject TEXT,
    email_from TEXT,
    received_at TEXT DEFAULT (datetime('now')),
    processed INTEGER DEFAULT 0,
    retry_count INTEGER DEFAULT 0,
    status TEXT DEFAULT 'pending' CHECK(status IN ('pending','confirmed','failed','exhausted'))
);

CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at TEXT DEFAULT (datetime('now')),
    completed_at TEXT,
    total_brokers INTEGER,
    sent_count INTEGER DEFAULT 0,
    confirmed_count INTEGER DEFAULT 0,
    failed_count INTEGER DEFAULT 0,
    skipped_count INTEGER DEFAULT 0,
    manual_count INTEGER DEFAULT 0,
    status TEXT DEFAULT 'running' CHECK(status IN ('running','completed','failed'))
);

CREATE INDEX idx_submissions_broker ON submissions(broker_id);
CREATE INDEX idx_submissions_status ON submissions(status);
CREATE INDEX idx_confirmation_queue_status ON confirmation_queue(status);
CREATE INDEX idx_runs_started ON runs(started_at);
```

**CRUD functions:**

| Function | Signature | Behavior |
|----------|-----------|----------|
| `insert_broker` | `(conn, broker: dict) -> int` | Insert single broker, return row id. Use INSERT OR IGNORE for idempotency. |
| `insert_brokers` | `(conn, brokers: list[dict]) -> int` | Insert batch, return count inserted. |
| `get_broker` | `(conn, broker_id: int) -> dict or None` | Fetch by id. |
| `get_all_brokers` | `(conn) -> list[dict]` | All brokers ordered by name. |
| `get_brokers_by_method` | `(conn, method: str) -> list[dict]` | Filtered by method. |
| `get_brokers_by_ownership_group` | `(conn, group: str) -> list[dict]` | Filtered by PeopleConnect/optoutprescreen. |
| `get_eligible_brokers` | `(conn, method: str, re_list_after_days: int) -> list[dict]` | Returns brokers of given method whose last submission is either null or older than re_list_after_days. **Single source of truth for skip logic.** Uses LEFT JOIN + MAX(submitted_at). |
| `insert_submission` | `(conn, submission: dict) -> int` | Insert submission row, return id. |
| `update_submission_status` | `(conn, submission_id: int, status: str, error_message: str=None)` | Update status and optionally error_message. |
| `get_submissions_by_broker` | `(conn, broker_id: int, limit: int=10) -> list[dict]` | Recent submissions for a broker, newest first. |
| `get_latest_submission` | `(conn, broker_id: int) -> dict or None` | Most recent submission for a single broker. |
| `insert_confirmation` | `(conn, confirmation: dict) -> int` | Insert into confirmation_queue. |
| `get_pending_confirmations` | `(conn) -> list[dict]` | Where status='pending' and retry_count < 3. |
| `mark_confirmation_processed` | `(conn, confirmation_id: int, status: str)` | Update processed=1 and set status (confirmed/failed/exhausted). |
| `increment_retry` | `(conn, confirmation_id: int)` | UPDATE retry_count += 1. If retry_count >= 3, set status='exhausted'. |
| `insert_run` | `(conn, run: dict) -> int` | Insert run row. |
| `update_run` | `(conn, run_id: int, updates: dict)` | Update in-progress run (completed_at, counts, status). |
| `get_recent_runs` | `(conn, limit: int=12) -> list[dict]` | Ordered by started_at DESC. |
| `get_stats` | `(conn) -> dict` | Returns {total_brokers, sent_this_cycle, confirmed, pending_manual, last_run_at}. sent_this_cycle = submissions from most recent run. |

**Files modified:** `app/db.py`

**Tests:** `tests/test_db.py`
- `init_db()` creates all 4 tables and 4 indexes
- `insert_broker` round-trips: insert → get → verify fields match
- `insert_brokers` batch returns correct count
- `get_eligible_brokers` excludes recently submitted, includes never-submitted and expired submissions
- `get_brokers_by_ownership_group` returns only matching brokers
- Submission CRUD: insert, update status, fetch by broker
- Confirmation queue: insert, fetch pending, increment retry, exhaust at 3
- Run CRUD: insert, update counts, recent runs ordered by date
- `get_stats` returns correct shape with empty DB

**Verify:** `make check` passes; a standalone script that calls `init_db()` and then `insert_brokers()` with 30-entries runs without error.

---

### Bead 1.3 — Create initial Alembic migration (manual, no autogenerate)

**What to implement:**

Since `db.py` uses raw SQL (no SQLAlchemy metadata), `--autogenerate` will produce empty migrations. Write the migration manually.

Steps:
1. `alembic revision -m "initial_schema"`
2. Open the generated file in `migrations/versions/`
3. Write `upgrade()` — execute each `CREATE TABLE` and `CREATE INDEX` from the DDL in Bead 1.2
4. Write `downgrade()` — execute each `DROP TABLE` in reverse order
5. Verify `alembic upgrade head` creates the schema in a test DB
6. Verify `alembic downgrade -1` drops all tables cleanly

Use `op.execute()` with raw SQL strings. Example:
```python
def upgrade():
    op.execute("""
        CREATE TABLE IF NOT EXISTS brokers (
            ...
        );
    """)
```

**Files modified:** `migrations/versions/*_initial_schema.py` (new), `migrations/env.py` (update `target_metadata = None` to stay None — no ORM metadata to attach)

**Tests:** `tests/test_migrations.py`
- `alembic upgrade head` succeeds and schema matches `init_db()`
- `alembic downgrade -1` succeeds (all tables dropped)
- Round-trip: upgrade → downgrade → upgrade succeeds

**Verify:** `alembic upgrade head && alembic downgrade -1 && alembic upgrade head` exits 0.

---

### Bead 1.4 — Implement FastAPI entrypoint + lifespan (`app/main.py`)

**What to implement:**

```python
from contextlib import asynccontextmanager
from fastapi import FastAPI, Depends
from app.config import load_config, Config
from app.db import init_db
from app.web.routes import router

config: Config | None = None  # module-level, set by lifespan

@asynccontextmanager
async def lifespan(app: FastAPI):
    global config
    config = load_config("/app/config.yaml")
    async with aiosqlite.connect("/app/state.db") as db:
        await init_db(db)
    yield
    # shutdown — scheduler/monitor tasks cleaned up in later beads

app = FastAPI(lifespan=lifespan)
app.include_router(router)

async def get_config() -> Config:
    return config
```

- Use dependency injection pattern: `Depends(get_config)` on route handlers that need the config
- Error on missing config.yaml at startup with clear FileNotFoundError message
- Pass db connection to routes via dependency or connection-per-request pattern

**Files modified:** `app/main.py`

**Tests:** `tests/test_main.py`
- App starts and lifespan calls `init_db()`
- `get_config()` dependency returns the config object
- Config file missing at startup logs error
- `/health` endpoint returns `{"status": "ok"}`

**Verify:** `make check` passes; `make build && make run && curl localhost:8080/health` returns `{"status":"ok"}`.

---

### Bead 1.5 — Implement broker import script (`scripts/import_brokers.py`)

**What to implement:**

```python
async def main():
    import yaml
    import aiosqlite

    with open("data/brokers.yaml") as f:
        data = yaml.safe_load(f)

    if not data or "brokers" not in data:
        print("No brokers defined in data/brokers.yaml")
        return

    brokers = data["brokers"]
    async with aiosqlite.connect("/app/state.db") as db:
        from app.db import init_db, insert_brokers
        await init_db(db)
        count = await insert_brokers(db, brokers)

    methods = {}
    for b in brokers:
        m = b.get("method", "unknown")
        methods[m] = methods.get(m, 0) + 1

    summary = ", ".join(f"{v} {k}" for k, v in sorted(methods.items()))
    print(f"Imported {count} brokers: {summary}")
```

- Must handle empty brokers.yaml gracefully (print "No brokers defined" exit 0)
- Must handle malformed entries (missing required fields, wrong types) by logging the error and continuing
- Must be callable via `make import-brokers` (i.e., `python scripts/import_brokers.py`)

**Files modified:** `scripts/import_brokers.py`

**Tests:** `tests/test_import_brokers.py`
- Valid brokers.yaml imports correct count
- Empty brokers.yaml prints message and exits 0
- Malformed entry (missing name) logs error, skips entry, continues

**Verify:** `make check` passes; `make import-brokers` prints `"Imported 30 brokers: 10 email, 15 form, 5 manual"`.

---

### Bead 1.6 — Move brokers.yaml to data/ and delete root copy

**What to implement:**

The source of truth per AGENTS.md is `data/brokers.yaml`. Currently it's empty (2 lines) while the fully populated 458-line dataset sits at repo root as `brokers.yaml`.

1. Copy root `brokers.yaml` content to `data/brokers.yaml`
2. Delete root `brokers.yaml`
3. Verify no remaining references to root-level path in any Python code (update if needed — `scripts/import_brokers.py` should read `data/brokers.yaml`)

**Files modified:** copy `brokers.yaml` content into `data/brokers.yaml`, delete `brokers.yaml`

**Verify:** `ls brokers.yaml` returns "No such file"; `python -c "import yaml; d=yaml.safe_load(open('data/brokers.yaml')); print(len(d['brokers']))"` prints 30.

---

### Bead 1.7 — Update startup-checklist.md + config.example.yaml + add dependency graph to AGENTS.md

**What to implement:**

Three tasks in one bead:

1. **Update `startup-checklist.md`** — Mark Phase 1 scaffold as complete, update state awareness section to reflect that data/brokers.yaml is populated, config.py/db.py/main.py/import_brokers.py are implemented.

2. **Update `config.example.yaml`** — Add new fields from Bead 1.1 resolution:
   - Under `email:`: add `default_template: "TEMPLATE_GENERIC"`
   - Under `schedule:`: add `batch_size: 10`, `inter_request_delay_seconds: 5`, `re_lists_after_days: 30`

3. **Add dependency graph to `AGENTS.md`** — Append a new section at the bottom (before "Do not modify"):

```markdown
## Bead dependency graph

Phase 1: 1.1 → 1.4, 1.2 → 1.3/1.5, 1.6 → 1.8
Phase 2: depends on 1.1, 1.2
Phase 3: depends on 1.1, 1.2, 1.8  (blocked until actions defined)
Phase 4: depends on 1.1, 1.2, 1.4
Phase 5: depends on 1.1, 1.2, 1.4
Phase 6: depends on 1.2, 1.4
```

**Files modified:** `startup-checklist.md`, `config.example.yaml`, `AGENTS.md`

**Verify:** `make check` passes (config.example.yaml isn't imported by Python directly, so no test failure; but `python -c "from app.config import load_config; load_config('config.example.yaml')"` should succeed).

---

### Bead 1.8 — **[NEW]** Define declarative actions for all 15 form brokers

**What to implement:**

For each of the 15 form-method brokers in `data/brokers.yaml`, add a `actions` field containing a JSON list of declarative action objects. Each action has:

```yaml
- type: navigate | fill | click | wait | select_option | screenshot | extract
  selector: "css-selector-string"  # optional for navigate, wait, screenshot
  value: "value or {{template}}"   # wait uses ms, fill uses text, click is empty, select_option uses option value
```

Template variables available: `{{profile_url}}`, `{{email}}`, `{{first_name}}`, `{{last_name}}`, `{{street}}`, `{{city}}`, `{{state}}`, `{{zip}}`, `{{phone}}`.

**Flow patterns to encode:**

| Pattern | Brokers | Action structure |
|---------|---------|------------------|
| **PeopleConnect group** (7) | BeenVerified, Intelius, TruthFinder, InstantCheckmate, USSearch, PeopleSmart, ZabaSearch | Navigate to `suppression.peopleconnect.us/login` → fill email → click login → navigate to suppression form → fill email again → confirm checkboxes → submit → wait. Define ONLY on the first broker in the group (e.g., BeenVerified). Add `ownership_group: PeopleConnect` to each. Engine resolves dedup. |
| **optoutprescreen.com** (1) | Equifax Marketing | This is an email-method broker that also has a web form. Actions: navigate to optoutprescreen.com → click "Click to Opt Out" → fill address fields → submit. |
| **Search-then-paste-URL** (3) | Spokeo, PeopleFinders, TruePeopleSearch | Navigate to opt-out URL → search by name → wait for results → click result → extract profile URL → fill URL into opt-out form → fill email → CAPTCHA → submit → wait for confirmation. The `extract` action stores the profile URL for the next fill step. |
| **Direct form** (3) | Whitepages, Pipl, MyLife | Navigate → fill fields → submit. Whitepages: after submit, wait for phone verification step (cannot complete without user interaction — mark as manual with note). Pipl: fill contact form. MyLife: fill privacy request form. |
| **Multi-step click gauntlet** (1) | Radaris | Navigate → fill name/city/state → click Next → click "Start Removing" → repeat Next click ~4 more times → fill email → CAPTCHA → submit → wait for confirmation. |
| **CAPTCHA-only form** (1) | PeekYou | Navigate → find profile → click "Opt Out" → fill name/email → CAPTCHA → submit. |

**Selector expectations:**
- Use class-based or data-attribute selectors where possible (`.class-name`, `[data-testid="..."]`)
- Use text-content selectors only as fallback with a comment warning
- Mark fragile selectors with `# FRAGILE:` comments
- Where the live site's current selectors cannot be verified, add a stub action with a `TODO: verify selector` comment

**Adding `preferred_template` field:**
For brokers that have an email step (submission sends a confirmation email), add `preferred_template: "TEMPLATE_CONFIRMATION_REQUIRED"` — this is used by the email engine when sending follow-up communications. For brokers without email confirmation, leave null (defaults to `default_template` from config).

**Files modified:** `data/brokers.yaml`

**Tests:** `tests/test_broker_actions.py`
- Every form broker has a non-null `actions` field
- Every action has valid `type` (one of the allowed types)
- Every selector references CSS syntax (no XPath — not supported by current engine)
- Template variables in `value` fields resolve against a profile fixture
- PeopleConnect group has exactly one broker with actions (the group leader); others have `actions: []` with `ownership_group: PeopleConnect`
- `preferred_template` is set for brokers that require email confirmation

**Verify:** `python -c "import yaml; d=yaml.safe_load(open('data/brokers.yaml')); fb=[b for b in d['brokers'] if b['method']=='form']; print(f'{len(fb)} form brokers'); print(f'With actions: {sum(1 for b in fb if b.get(\"actions\"))}')"` prints 15 form brokers, 8 with actions (7 PeopleConnect under 1 def + others individually). PeopleConnect: `sum(1 for b in fb if b.get('ownership_group')=='PeopleConnect')` prints 7.

---

## Phase 2 — Email Engine ✅ Complete

### Bead 2.1 ✅ — Create Jinja2 email templates (`app/email_templates.py`)

**What to implement:**

Three Jinja2 template strings as module-level constants. All plain text (no HTML). Each accepts `first_name`, `last_name`, `email`, `broker_name`:

- `TEMPLATE_GENERIC` — Standard opt-out: "I request that you delete all personal information you have collected about me..."
- `TEMPLATE_CCPA` — California-specific: cites CCPA deletion right, demands no sale of data. Includes "I reside in California" statement.
- `TEMPLATE_CONFIRMATION_REQUIRED` — For brokers that send a confirmation email after opt-out: states that the recipient has initiated the opt-out, asks to click confirmation link.

Use `jinja2.Template()` at module level so the template objects are compiled once at import time. Export a dict: `TEMPLATES = {...}` for runtime lookup.

**Files modified:** `app/email_templates.py` (new)

**Tests:** `tests/test_email_templates.py`
- All three templates render without error
- All template variables (`first_name`, `last_name`, `email`, `broker_name`) are substituted correctly
- All templates are plain text (no HTML tags in output)
- `TEMPLATES` dict contains all three templates
- Unknown template name raises KeyError

**Verify:** `make check` passes.

---

### Bead 2.2 ✅ — Implement SMTP sender (`app/engine/email_engine.py`)

**What to implement:**

Replace the stub with a working async SMTP sender.

```python
async def send_optout_email(
    broker: dict,
    profile: ProfileConfig,
    smtp_config: EmailConfig,
    dry_run: bool = False,
    db: aiosqlite.Connection | None = None,
) -> dict:
```

- Select template: use `broker.get("preferred_template")` if set, else `smtp_config.default_template`
- If `dry_run=True`: log the rendered email preview, return `{"status": "dry_run", "preview": rendered_text}`
- If `dry_run=False`: connect to SMTP via aiosmtplib, login, sendmail, quit
- Build email with subject: "Data Deletion Request — {broker_name}"
- On success: write submission row with `status='sent'`
- On failure (connection refused, auth failed, timeout): log error, write submission with `status='failed'` and `error_message`, re-raise
- Always use `with aiosmtplib.SMTP(...)` context manager for clean connection teardown
- STARTTLS on port 587; implicit TLS on port 465

Return dict: `{"broker_id": int, "broker_name": str, "status": str, "error": str | None}`.

**Files modified:** `app/engine/email_engine.py`

**Tests:** `tests/test_email_engine.py` (use `tests/fixtures/smtp.py` FakeSMTP)
- Sends email via FakeSMTP, verifies email content, recipient, subject
- Dry run logs preview, does not connect to SMTP
- SMTP auth failure raises and records failed submission
- Connection timeout raises and records failed submission
- Submission row written to in-memory DB with correct status
- Unknown template falls back to default_template
- Broker with preferred_template uses that template

**Verify:** `make check` passes.

---

### Bead 2.3 ✅ — Implement batch email runner (`app/engine/email_engine.py`)

**What to implement:**

```python
async def send_batch(
    config: Config,
    db: aiosqlite.Connection,
    method_filter: str = "email",
) -> list[dict]:
```

- Fetch eligible brokers via `db.get_eligible_brokers("email", config.schedule.re_lists_after_days)`
- Enforce `config.schedule.batch_size` limit per run
- Enforce `config.schedule.inter_request_delay_seconds` delay between sends
- Track results: `[{"broker_id": int, "broker_name": str, "status": str}]`
- Skip brokers already submitted within window (delegated to `get_eligible_brokers` — no inline duplicate logic)
- Log progress: "Sending broker X/Y: {name}" at INFO level

Return the results list. Callers (orchestration) aggregate counts from this.

**Files modified:** `app/engine/email_engine.py`

**Tests:** `tests/test_email_engine.py`
- Batch fetches only email-method brokers
- Batch respects `inter_request_delay_seconds` (verify via mock timing)
- Batch respects `batch_size` limit
- Eligible brokers exclude recently submitted, include never-submitted
- Individual failures don't abort the batch
- Results list contains one entry per broker

**Verify:** `make check` passes.

---

### Bead 2.4 ✅ — Add CLI entry point for email engine

**What to implement:**

Add `if __name__ == "__main__"` block:

```python
import argparse
import asyncio
import aiosqlite

async def cli():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--broker", type=str, help="Specific broker name to send to")
    args = parser.parse_args()

    from app.config import load_config
    from app.db import init_db

    config = load_config("/app/config.yaml")
    config.options.dry_run = args.dry_run

    async with aiosqlite.connect("/app/state.db") as db:
        await init_db(db)
        if args.broker:
            from app.db import get_all_brokers
            brokers = await get_all_brokers(db)
            broker = next((b for b in brokers if b["name"].lower() == args.broker.lower()), None)
            if not broker:
                print(f"Broker '{args.broker}' not found")
                return
            result = await send_optout_email(broker, config.profile, config.email, args.dry_run, db)
            print(result)
        else:
            results = await send_batch(config, db)
            print(f"Sent {sum(1 for r in results if r['status']=='sent')}/{len(results)} emails")
```

- Must be runnable as `python -m app.engine.email_engine --dry-run`
- Must be runnable as `python -m app.engine.email_engine --broker acxiom --dry-run`

**Files modified:** `app/engine/email_engine.py`

**Verify:** `docker compose run app python -m app.engine.email_engine --dry-run` prints 10 email brokers with rendered email previews.

---

## Phase 3 — Browser Engine

Phase 3 is now unblocked because Bead 1.8 is complete: all 15 form brokers have an `actions` field in `data/brokers.yaml`. The implementation must preserve the current raw-SQL architecture and follow the Phase 2 engine shape: single-broker executor, batch runner, CLI.

Important current-code constraints before implementation:
- `brokers.actions` is a `TEXT` column in SQLite, but YAML loads actions as Python lists. Phase 3 must normalize this boundary so application code always receives `broker["actions"]` as `list[dict]`.
- `tests/test_health.py` currently calls `await run_broker_form()` with no args because the module is a stub. Update that smoke test when replacing the stub signature.
- `tests/fixtures/browser.py` currently only has `make_route_handler()` for real Playwright route interception. Prefer real Playwright tests with route interception for executor behavior; add a small fake only for unit-testing failure paths that are awkward to trigger with route interception.
- Screenshot paths must be test-safe. Do not hard-code `/app/screenshots` throughout the code; use a small helper with a default of `/app/screenshots` and allow tests to monkeypatch or pass a temp directory.
- Current form data has 15 form brokers: 7 PeopleConnect brokers, 1 PeopleConnect leader (`BeenVerified`), 6 PeopleConnect non-leaders with `actions: []`, and 8 non-PeopleConnect form brokers with actions.

### Bead 3.0 — Normalize broker actions at the DB boundary

**What to implement:**

Keep the schema as-is (`brokers.actions TEXT`), but normalize actions when inserting and reading brokers:

```python
def _serialize_actions(actions: object) -> str | None:
    if actions is None:
        return None
    if isinstance(actions, str):
        return actions
    return json.dumps(actions)

def _deserialize_actions(actions: object) -> list[dict[str, Any]]:
    if actions in (None, ""):
        return []
    if isinstance(actions, list):
        return actions
    if isinstance(actions, str):
        return json.loads(actions)
    raise TypeError(f"Unsupported actions value: {type(actions).__name__}")
```

- In `app/db.py`, call `_serialize_actions()` before writing `actions` to SQLite.
- In `_broker_from_row()`, call `_deserialize_actions()` so all engine code can treat `broker["actions"]` as a list.
- Do not change the Alembic schema; this is a serialization fix, not a migration.
- Do not make `browser_engine.py` call `json.loads(broker["actions"])` directly. It should receive a list from DB helpers and tolerate a list in direct unit tests.

**Files modified:** `app/db.py`, `tests/test_db.py`, potentially `tests/test_import_brokers.py`

**Tests:**
- `insert_broker()` stores a broker with list-valued actions without SQLite binding errors.
- `get_broker()` returns `actions` as a `list[dict]`, not a JSON string.
- `get_all_brokers()` and `get_eligible_brokers()` also return list-valued actions.
- Importing `data/brokers.yaml` through `scripts/import_brokers.py` succeeds with form broker actions present.

**Verify:** `make check` passes.

---

### Bead 3.1 — Implement Playwright browser runner (`app/engine/browser_engine.py`)

**What to implement:**

Replace the stub:

```python
async def run_broker_form(
    broker: dict[str, Any],
    profile: ProfileConfig,
    config: Config,
    *,
    dry_run: bool = False,
    db: Any = None,
    screenshot_dir: str = "/app/screenshots",
) -> dict[str, Any]:
```

- Return shape: `{"broker_id": int | None, "broker_name": str, "status": str, "error": str | None}`. Dry runs may also include `"actions"`.
- If `dry_run=True`: log the action sequence and return `{"status": "dry_run", "actions": [action_type, ...]}`.
- If `dry_run=False`: launch Playwright via `async_playwright()` with `chromium.launch(headless=True)`
  - NEVER use `connect_over_cdp()` or `connect()`
- Use the action list as the source of truth for navigation. If no `navigate` action exists, navigate once to `broker["suppression_url"]` if set, otherwise `broker["opt_out_url"]`.
- Iterate through `broker["actions"]` as a list. If the function is called directly with a JSON string in tests, parse it defensively, but DB helpers should already return a list.
  - `navigate`: `page.goto(value)`
  - `fill`: `page.fill(selector, resolve_template(value, profile))`
  - `click`: `page.click(selector)`
  - `wait`: `page.wait_for_timeout(int(value))` or `page.wait_for_selector(selector)`
  - `select_option`: `page.select_option(selector, value)`
  - `screenshot`: `page.screenshot(path=build_screenshot_path(screenshot_dir, broker_id, timestamp))`
  - `extract`: `page.inner_text(selector)` and store result for template resolution in subsequent steps
- Resolve `{{template}}` variables in action values from `profile` fields and extracted values
- `{{profile_url}}` is not a `ProfileConfig` field. It must come from extracted context or remain empty if no earlier `extract` action supplied it.
- Radaris currently has comments noting repeated "Next" clicks. Implement only the actions present in YAML for Phase 3.1; add one bounded retry helper for selector visibility failures, but do not invent hidden broker-specific loops unless tests and YAML are updated.
- On any step failure:
  - Take screenshot to `build_screenshot_path(screenshot_dir, broker_id, timestamp)` if `config.options.screenshot_on_error` is true
  - Log error with step index and action type
  - Write submission with `status='failed'` and error message
  - Close browser, return failure result
  - **Never abort the entire run** — the caller handles the result list
- On success: write submission with `status='submitted'`
- Always close browser in a finally block

PeopleConnect group handling:
- If a single broker has `ownership_group: PeopleConnect` and `actions: []`, return `status='skipped'` with reason "Covered by PeopleConnect group leader submission".
- Run-level PeopleConnect dedup belongs in `run_form_batch()` (Bead 3.3), not in `run_broker_form()`.

Phone verification handling:
- If a broker has `requires_phone_verification: true`, execute the configured actions, then return `status='submitted'` with an `error`/note such as "Phone verification required". Do not mark this as failed unless a Playwright step failed.

**Files modified:** `app/engine/browser_engine.py`, `tests/test_health.py`

**Tests:** `tests/test_browser_engine.py` (prefer real Playwright + `make_route_handler()` for action execution; use a small fake only for hard-to-trigger failures)
- Runs against a test HTML fixture with known selectors via route interception
- Each action type executes correctly (navigate, fill, click, wait, screenshot, extract)
- Template variables resolved against profile fixture
- `{{profile_url}}` can be supplied by a previous `extract` action and used by a later `fill`
- Screenshot saved on error to a temp directory, file exists
- Submission row written with correct status
- PeopleConnect non-leader with empty actions returns skipped
- Dry run logs action list, does not launch browser
- `tests/test_health.py` no longer calls `run_broker_form()` with no arguments; it should create a minimal broker/profile/config and call dry-run mode.

**Verify:** `make check` passes.

---

### Bead 3.2 — Add CapSolver integration (feature-flagged)

**What to implement:**

Current broker YAML uses `requires_captcha: true`; it does **not** currently contain `captcha` actions. Implement CAPTCHA as broker metadata handling first. Do not add `captcha` actions to `data/brokers.yaml` unless `tests/test_broker_actions.py` is updated to allow the new type.

In `run_broker_form()`, before the final submit action for a CAPTCHA-required broker:

```python
if broker.get("requires_captcha") and config.captcha.api_key:
    import capsolver
    capsolver.api_key = config.captcha.api_key
    solution = capsolver.solve({
        "type": "ReCaptchaV2TaskProxyLess",
        "websiteURL": page.url,
        "websiteKey": await find_recaptcha_site_key(page),
    })
    # inject solution into page
    await page.evaluate("""
        token => {
          const element = document.getElementById('g-recaptcha-response');
          if (element) element.innerHTML = token;
        }
    """, solution["gRecaptchaResponse"])
elif broker.get("requires_captcha") and not config.captcha.api_key:
    return await record_failed_result("CAPTCHA required but no API key configured")
```

- Only run CapSolver code when `broker["requires_captcha"]` is true and `config.captcha.api_key` is set. The current form brokers do not set `captcha_solvable`; absence means "try if required and configured" for form brokers.
- `capsolver.solve()` is synchronous. Keep the first implementation simple, but isolate it in a helper so it can be moved to `asyncio.to_thread()` if it blocks tests or runtime.
- If CAPTCHA solving throws: log error, screenshot, mark submission failed (do not crash)
- If `config.captcha.api_key` is empty: log warning at WARN level, mark submission as `failed` with "CAPTCHA required but no API key" message
- If explicit `captcha` actions are added later, update `tests/test_broker_actions.py::VALID_ACTION_TYPES` and the broker action validation tests in the same change.

**Files modified:** `app/engine/browser_engine.py`

**Tests:** `tests/test_browser_engine.py`
- CAPTCHA-required broker fails cleanly when api_key is empty
- CAPTCHA-required broker calls the CapSolver helper when api_key is set and service returns solution
- CAPTCHA service failure gracefully marks submission failed
- Broker without `requires_captcha` is not sent to CapSolver

**Verify:** `docker compose run app python -m app.engine.browser_engine --broker radaris --dry-run` prints action sequence without launching browser. A non-dry-run CAPTCHA broker without an API key records a failed submission with "CAPTCHA required but no API key configured".

---

### Bead 3.3 — Implement batch form runner (`app/engine/browser_engine.py`)

**What to implement:**

```python
async def run_form_batch(
    config: Config,
    db: aiosqlite.Connection,
) -> list[dict]:
```

- Fetch eligible brokers via `db.get_eligible_brokers("form", config.schedule.re_lists_after_days)`
- Deduplicate PeopleConnect: if any PeopleConnect broker is eligible, run only the eligible broker with non-empty actions (`BeenVerified`); mark the 6 non-leaders as `skipped` with reason "Covered by PeopleConnect group submission".
- Do not implement optoutprescreen dedup in Phase 3. Those brokers are currently `method: email`, so `run_form_batch()` will not process them.
- Enforce `config.schedule.batch_size`
- Enforce `config.schedule.inter_request_delay_seconds`
- Run each broker through `run_broker_form()`
- Log progress: "Processing form broker X/Y: {name}"
- Return one result for every eligible form broker considered, including skipped PeopleConnect non-leaders.

**Files modified:** `app/engine/browser_engine.py`

**Tests:** `tests/test_browser_engine.py`
- Batch fetches only form-method brokers
- Batch respects delay and batch size
- PeopleConnect dedup: only group leader runs, all 6 others return skipped
- Individual broker failures don't stop the batch
- Dry run prints action sequences without launching browsers

**Verify:** `docker compose run app python -m app.engine.browser_engine --dry-run` shows action sequences for action-bearing form brokers and skipped results for PeopleConnect non-leaders.

---

### Bead 3.4 — Add CLI entry point for browser engine

**What to implement:**

Add an `if __name__ == "__main__"` block matching the Phase 2 email engine CLI style:

```bash
python -m app.engine.browser_engine --dry-run
python -m app.engine.browser_engine --broker spokeo --dry-run
```

- Load config from `/app/config.yaml`.
- Open `/app/state.db`, call `init_db()`, and run either a single matching broker or `run_form_batch()`.
- `--broker` should match form brokers by case-insensitive partial name.
- `--dry-run` must not launch Playwright and must not write submissions.
- Print a summary with `submitted`, `skipped`, `failed`, and `dry_run` counts.

**Files modified:** `app/engine/browser_engine.py`

**Verify:**
```bash
docker compose run --rm app python -m app.engine.browser_engine --dry-run
docker compose run --rm app python -m app.engine.browser_engine --broker spokeo --dry-run
docker compose run --rm app python -m app.engine.browser_engine --broker intelius --dry-run
```

Expected: Spokeo prints its action plan; Intelius returns skipped as a PeopleConnect non-leader.

---

## Phase 4 — IMAP Inbox Monitor

### Bead 4.1 — Implement IMAP monitor core (`app/engine/inbox_monitor.py`)

**What to implement:**

```python
async def monitor_inbox(
    config: Config,
    db: aiosqlite.Connection,
    stop_event: asyncio.Event = None,
) -> None:
```

- Connect to IMAP server via aioimaplib
- Authenticate with `config.email.imap_user` / `config.email.imap_password`
- Select INBOX
- Poll every `config.email.imap_poll_interval_seconds` (add this field to EmailConfig, default 900)
- On each poll: `SEARCH UNSEEN` messages
- For each unseen message:
  - Use stdlib `email` module to parse MIME — decode multipart/alternative, get plain-text part
  - **Do NOT use raw regex on MIME bytes** — must decode base64/quoted-printable first
  - Extract sender domain from `From` header
  - Match sender domain against known broker domains:
    - From `broker.opt_out_url` hostname (e.g., `spokeo.com` from `https://www.spokeo.com/optout`)
    - From `broker.email` domain (e.g., `acxiom.com` from `consumeradvo@acxiom.com`)
  - Extract first `https://` URL from decoded plain text using regex
  - Write to `confirmation_queue` with `submission_id=null` (resolved in Bead 4.2), broker_domain, confirmation_link, email_subject, email_from
  - Mark message as SEEN
- On IMAP disconnect: log warning, wait 30s, retry (infinite retry with 30s backoff)
- On auth failure: log error and raise (fatal — cannot proceed without correct credentials)
- Listen for `stop_event` to exit the loop cleanly
- No third-party HTML parsing library (no BeautifulSoup, lxml, html5lib)

Add `imap_poll_interval_seconds: int = 900` to `EmailConfig` in `app/config.py`.

**Files modified:** `app/engine/inbox_monitor.py`, `app/config.py` (add poll interval field)

**Tests:** `tests/test_inbox_monitor.py` (use `tests/fixtures/imap.py` FakeIMAP)
- Detects and parses unseen email from known broker domain
- Extracts confirmation link from decoded plaintext
- Skips email from unknown domain
- Handles multipart/alternative and base64-encoded messages
- Handles IMAP disconnect with retry
- Auth failure raises (fatal)
- Stop event causes clean exit
- Poll interval respected

**Verify:** `make check` passes.

---

### Bead 4.2 — Implement confirmation link clicker (`app/engine/inbox_monitor.py`)

**What to implement:**

```python
async def process_confirmation_queue(
    config: Config,
    db: aiosqlite.Connection,
    stop_event: asyncio.Event = None,
) -> None:
```

- Run in parallel with `monitor_inbox()`
- On each cycle:
  - Fetch pending confirmations via `db.get_pending_confirmations()` (where `retry_count < 3`)
  - For each pending item:
    - GET the `confirmation_link` using `httpx.AsyncClient` with 30s timeout, follow redirects
    - On 2xx response:
      - Update `submissions.status = 'confirmed'` via `db.update_submission_status()`
      - Mark confirmation as processed: `status='confirmed'`
    - On non-2xx or timeout:
      - Call `db.increment_retry()` which increments retry_count
      - If `retry_count >= 3`: mark `status='exhausted'`
      - Log error: "Confirmation link for submission {id} failed (attempt {n}/3)"
- Every 60 seconds, poll for new pending confirmations

- For pending items where `submission_id IS NULL`: resolve by matching `broker_domain` against broker table to find the most recent pending submission for that broker. Update `submission_id` before processing.

**Files modified:** `app/engine/inbox_monitor.py`

**Tests:** `tests/test_inbox_monitor.py`
- Pending confirmation GET succeeds → submission status updated to confirmed
- Non-2xx response → retry count incremented
- Confirmation exhausted after 3 failures
- Timeout handled gracefully
- Null submission_id resolved against broker domain match
- Parallel-safe (two monitors don't process same item)

**Verify:** `make check` passes.

---

### Bead 4.3 — Wire monitor as FastAPI background task (`app/main.py`)

**What to implement:**

In the lifespan startup handler (`app/main.py`):

```python
from app.engine.inbox_monitor import monitor_inbox, process_confirmation_queue

@asynccontextmanager
async def lifespan(app: FastAPI):
    # ... existing: load config, init db ...
    stop_event = asyncio.Event()
    tasks = [
        asyncio.create_task(monitor_inbox(config, db, stop_event)),
        asyncio.create_task(process_confirmation_queue(config, db, stop_event)),
    ]
    logger.info("Inbox monitor and confirmation processor started")
    yield
    stop_event.set()
    await asyncio.gather(*tasks, return_exceptions=True)
    logger.info("Inbox monitor and confirmation processor stopped")
```

- Both tasks share the same database connection — ensure connections are not closed until after tasks complete
- On shutdown: set stop_event, await tasks with `return_exceptions=True` to prevent one failure from blocking the other

**Files modified:** `app/main.py`

**Tests:** `tests/test_main.py`
- Background tasks start on app startup
- Tasks are cancelled on shutdown
- Log messages appear for start and stop

**Verify:** `make check` passes; container logs show "Inbox monitor and confirmation processor started" on `make run`.

---

## Phase 5 — Scheduler + Orchestration

### Bead 5.1 — Implement monthly cron scheduler (`app/scheduler.py`)

**What to implement:**

Replace the stub:

```python
from apscheduler.schedulers.asyncio import AsyncIOScheduler

async def start_scheduler(app: FastAPI, config: Config, db: aiosqlite.Connection) -> AsyncIOScheduler:
    scheduler = AsyncIOScheduler()

    # Parse cron expression from config.schedule.cron
    # Format: "minute hour day_of_month month day_of_week"
    # default: "0 9 1 * *" → 9am on the 1st of every month
    minute, hour, day, month, day_of_week = config.schedule.cron.split()

    scheduler.add_job(
        run_orchestration,
        trigger="cron",
        minute=minute,
        hour=hour,
        day=day,
        month=month,
        day_of_week=day_of_week,
        args=[config, db],
        id="monthly_orchestration",
        replace_existing=True,
    )

    scheduler.start()
    logger.info(f"Scheduler started, next run: {scheduler.get_job('monthly_orchestration').next_run_time}")
    return scheduler
```

- Parse cron expression (5-field standard format)
- Add the orchestration job
- Log the scheduled next run time
- Return the scheduler for lifecycle management

**Files modified:** `app/scheduler.py`

**Tests:** `tests/test_scheduler.py`
- Scheduler starts and registers the job
- Job has correct cron trigger for "0 9 1 * *"
- Next run time is correct (next 1st of month at 9am)
- Scheduler.stop() shuts down cleanly

**Verify:** `make check` passes.

---

### Bead 5.2 — Implement orchestration pipeline (`app/scheduler.py`)

**What to implement:**

```python
async def run_orchestration(config: Config, db: aiosqlite.Connection) -> dict:
```

Execution order:
1. **Email brokers** — call `app.engine.email_engine.send_batch(config, db)`
2. **Form brokers** — call `app.engine.browser_engine.run_form_batch(config, db)`
3. **Manual brokers** — query `get_brokers_by_method("manual")`, log each with name + opt_out_url

Between each stage, log a summary line:
```
Email stage complete: 8 sent, 1 failed, 1 skipped
Form stage complete: 5 submitted, 2 failed, 8 skipped
Manual stage: 5 brokers require manual opt-out
```

Skip logic:
- For email and form: delegated to `get_eligible_brokers()` — no inline skip logic
- For PeopleConnect group: delegated to `run_form_batch()` (dedup happens there)
- For manual brokers: always list them, never attempt automation

Return summary dict: `{"email": {...}, "form": {...}, "manual": [...]}`.

**Files modified:** `app/scheduler.py`

**Tests:** `tests/test_scheduler.py`
- Orchestration calls send_batch for email brokers
- Orchestration calls run_form_batch for form brokers
- Orchestration logs manual brokers (does not attempt automation)
- Summary returned with correct structure
- Errors in email stage don't prevent form stage from running
- Recent submissions prevented from re-running (via get_eligible_brokers)

**Verify:** `make check` passes.

---

### Bead 5.3 — Write run summary to runs table (`app/scheduler.py`)

**What to implement:**

Wrap the orchestration logic (Bead 5.2) with run tracking:

```python
async def run_orchestration(config: Config, db: aiosqlite.Connection) -> dict:
    run_id = await insert_run(db, {
        "total_brokers": len(await get_all_brokers(db)),
    })
    try:
        # ... execute email/form/manual stages ...
        await update_run(db, run_id, {
            "completed_at": datetime.utcnow().isoformat(),
            "sent_count": email_stats["sent"],
            "confirmed_count": 0,
            "failed_count": email_stats["failed"] + form_stats["failed"],
            "skipped_count": email_stats["skipped"] + form_stats["skipped"],
            "manual_count": len(manual_brokers),
            "status": "completed",
        })
    except Exception:
        await update_run(db, run_id, {"status": "failed", "completed_at": datetime.utcnow().isoformat()})
        raise
    return summary
```

- Insert run row at start with `status='running'`
- Update on completion with counts and `status='completed'`
- If any unhandled exception escapes, mark run as `status='failed'`

**Files modified:** `app/scheduler.py`

**Tests:** `tests/test_scheduler.py`
- Run row inserted at start with default values
- Run row updated on completion with correct counts
- Exception during orchestration marks run as failed
- Recent runs queryable via `get_recent_runs(12)`

**Verify:** `make check` passes.

---

### Bead 5.4 — Wire scheduler into FastAPI lifespan (`app/main.py`)

**What to implement:**

In the lifespan startup handler:

```python
from app.scheduler import start_scheduler

@asynccontextmanager
async def lifespan(app: FastAPI):
    # ... existing: load config, init db, start monitor tasks ...
    scheduler = await start_scheduler(app, config, db)
    logger.info(f"Monthly scheduler started, next run: ...")
    yield
    scheduler.shutdown()
    logger.info("Scheduler stopped")
```

- Store scheduler reference for shutdown
- Shutdown before stopping database

**Files modified:** `app/main.py`

**Tests:** `tests/test_main.py`
- Scheduler starts on lifespan startup
- Scheduler stops on lifespan shutdown
- No double-start if lifespan is called twice

**Verify:** `make check` passes; container logs show "Monthly scheduler started" with next run time on `make run`.

---

## Phase 6 — Web Dashboard

### Bead 6.1 — Add dashboard API routes (`app/web/routes.py`)

**What to implement:**

All routes are async, query DB directly, return JSON.

| Method | Path | Description | Response shape |
|--------|------|-------------|----------------|
| `GET` | `/api/stats` | Dashboard stats bar | `{"total_brokers": int, "sent_this_cycle": int, "confirmed": int, "pending_manual": int, "last_run_at": str or null}` |
| `GET` | `/api/pipeline` | Full pipeline with status | `[{"broker_id": int, "name": str, "method": str, "last_status": str or null, "last_submitted_at": str or null, "opt_out_url": str}]` sorted by method then name |
| `GET` | `/api/manual` | Manual-required brokers | `[{"broker_id": int, "name": str, "opt_out_url": str, "notes": str}]` |
| `GET` | `/api/runs` | Run history | `[{"run_id": int, "started_at": str, "completed_at": str or null, "total_brokers": int, "sent_count": int, "confirmed_count": int, "failed_count": int, "skipped_count": int, "manual_count": int, "status": str}]` |
| `POST` | `/api/submit/{broker_id}` | Trigger single broker submission | `{"broker_id": int, "status": str}` |
| `GET` | `/health` | Health check | `{"status": "ok"}` (existing, update if needed) |
| `GET` | `/` | Dashboard HTML | FileResponse serving static/index.html |

- `POST /api/submit/{broker_id}`:
  - Fetch broker from DB
  - If `method='email'`: call `send_optout_email()` directly
  - If `method='form'`: call `run_broker_form()` directly
  - If `method='manual'`: return 400 with `{"error": "Manual brokers cannot be automated"}`
  - Return the result status
  - Must be async, non-blocking — if the browser engine takes 30s, the request should not timeout

**Files modified:** `app/web/routes.py`

**Tests:** `tests/test_routes.py` (use httpx AsyncClient with TestClient)
- `GET /api/stats` returns correct shape with empty DB
- `GET /api/pipeline` returns list sorted by method then name
- `GET /api/manual` returns only manual-method brokers
- `GET /api/runs` returns last 12, newest first
- `POST /api/submit/{id}` on email broker calls send_optout_email and returns status
- `POST /api/submit/{id}` on manual broker returns 400
- `POST /api/submit/{id}` on nonexistent broker returns 404
- All endpoints handle DB errors gracefully (500 with error detail)

**Verify:** `make check` passes; `curl localhost:8080/api/stats` returns valid JSON.

---

### Bead 6.2 — Build dashboard HTML (`app/web/static/index.html`)

**What to implement:**

Single HTML file. No CDN dependencies. No build step. No external CSS framework.

**Four panels:**

1. **Stats bar** (top row, 4 cards):
   - Total brokers (from `/api/stats`)
   - Sent this cycle (from `/api/stats`)
   - Confirmed (from `/api/stats`)
   - Pending manual (from `/api/stats`)
   - Hover effect on cards, subtle color coding

2. **Pipeline table** (main panel, ~80% width):
   - Columns: Broker Name, Method, Last Status, Last Submitted, Action
   - Sortable by clicking column headers (Name, Method, Status)
   - Status badges with color: sent=blue, submitted=teal, confirmed=green, failed=red, manual=gray
   - Action button: "Submit Now" on eligible brokers (calls `POST /api/submit/{id}`), "Mark Done" on others
   - "Mark Done" sends a POST to auto-confirm the last submission
   - Data from `/api/pipeline`

3. **Manual required** (right sidebar, ~20% width):
   - Simple list with broker name as clickable link to `opt_out_url`
   - Show `notes` field truncated to 2 lines
   - Data from `/api/manual`

4. **Run history** (bottom section):
   - Compact table: Date, Total, Sent, Failed, Skipped, Manual, Status
   - Status badges: running=yellow, completed=green, failed=red
   - Last 12 runs
   - Data from `/api/runs`

**Technical details:**
- Fetch all data on page load with `fetch()` calls
- Auto-refresh every 30 seconds (setInterval)
- DOM updates with `innerHTML` or `textContent` — no framework
- Sorting is client-side JS, in-memory
- Error states: if a fetch fails, show "Failed to load" with retry link on that panel, don't crash the page
- Loading states: show "Loading..." placeholders on each panel initially
- Inline `<style>` block (~40 lines) with minimal CSS
- Inline `<script>` block (~120-150 lines vanilla JS)
- `<meta charset="utf-8">`, `<meta name="viewport" content="width=device-width, initial-scale=1">`

**Files modified:** `app/web/static/index.html`

**Verify:** `make run && curl localhost:8080` returns complete HTML without any CDN/external resources; open `http://localhost:8080` in browser, all four panels render with live data from SQLite.

---

### Bead 6.3 — Add root redirect route (`app/web/routes.py`)

**What to implement:**

Already partially covered in Bead 6.1 (`GET /` route), but this bead ensures it's wired correctly:

```python
from fastapi.responses import FileResponse

@router.get("/")
async def dashboard():
    return FileResponse("app/web/static/index.html")
```

- Verify `FileResponse` path is correct relative to container working directory (`/app/`)
- If the file doesn't exist, return 404 with clear error message
- Set `Content-Type: text/html` header

**Files modified:** `app/web/routes.py`, potentially `app/main.py` if static serving needs configuration

**Verify:** `curl -I localhost:8080/` returns `200 OK` with `Content-Type: text/html`.
