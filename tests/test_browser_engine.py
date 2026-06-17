"""Tests for app/engine/browser_engine.py — Playwright form automation."""

from __future__ import annotations

import tempfile
from collections.abc import AsyncGenerator, Generator
from pathlib import Path
from typing import Any
from unittest.mock import patch

import aiosqlite
import pytest
from pydantic import SecretStr

from app.config import Address, CaptchaConfig, Config, EmailConfig, OptionsConfig, ProfileConfig
from app.db import get_latest_submission, init_db, insert_broker
from app.engine.browser_engine import (
    _build_screenshot_path,
    _resolve_template,
    _validate_navigation_url,
    run_broker_form,
    run_form_batch,
)

# ---------------------------------------------------------------------------
# Test data
# ---------------------------------------------------------------------------

PROFILE = ProfileConfig(
    first_name="Jane",
    last_name="Doe",
    email="jane.doe@example.com",
    phone="555-0100",
    addresses=[Address(street="123 Main St", city="SF", state="CA", zip="94102")],
)

CONFIG = Config(
    profile=PROFILE,
    email=EmailConfig(smtp_host="localhost", smtp_port=587),
    options=OptionsConfig(dry_run=False, validate_urls=False),
)

DRY_RUN_CONFIG = Config(
    profile=PROFILE,
    email=EmailConfig(smtp_host="localhost", smtp_port=587),
    options=OptionsConfig(dry_run=True, validate_urls=False),
)

CAPTCHA_CONFIG = Config(
    profile=PROFILE,
    email=EmailConfig(smtp_host="localhost", smtp_port=587),
    captcha=CaptchaConfig(api_key=SecretStr("test-api-key")),
    options=OptionsConfig(validate_urls=False),
)

SCREENSHOT_CONFIG = Config(
    profile=PROFILE,
    email=EmailConfig(smtp_host="localhost", smtp_port=587),
    options=OptionsConfig(dry_run=False, screenshot_on_error=True, validate_urls=False),
)

NO_CAPTCHA_CONFIG = Config(
    profile=PROFILE,
    email=EmailConfig(smtp_host="localhost", smtp_port=587),
    captcha=CaptchaConfig(api_key=SecretStr("")),
    options=OptionsConfig(validate_urls=False),
)


def _form_broker(name: str, **overrides: object) -> dict[str, Any]:
    base: dict[str, Any] = {"name": name, "method": "form", "actions": []}
    base.update(overrides)
    return base


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
async def db() -> AsyncGenerator[aiosqlite.Connection, None]:
    async with aiosqlite.connect(":memory:") as conn:
        conn.row_factory = aiosqlite.Row
        await init_db(conn)
        yield conn


@pytest.fixture()
def tmp_screenshot_dir() -> Generator[str, None, None]:
    with tempfile.TemporaryDirectory() as tmp:
        yield tmp


# ---------------------------------------------------------------------------
# Playwright availability helper
# ---------------------------------------------------------------------------

_has_playwright: bool | None = None


def _playwright_available() -> bool:
    global _has_playwright
    if _has_playwright is None:
        try:
            from playwright.async_api import async_playwright  # noqa: F401

            _has_playwright = True
        except ImportError:
            _has_playwright = False
    return _has_playwright


requires_playwright = pytest.mark.skipif(
    not _playwright_available(),
    reason="Playwright not installed",
)

# ---------------------------------------------------------------------------
# Test HTML fixture
# ---------------------------------------------------------------------------

_OPT_OUT_FORM_HTML = """<!DOCTYPE html>
<html><body>
<h1>Opt-Out Form</h1>
<form>
  <input type="email" name="email" />
  <input name="firstName" />
  <input name="lastName" />
  <input name="state" />
  <input name="profileUrl" />
  <input type="checkbox" />
  <select name="reason">
    <option value="privacy">Privacy concern</option>
    <option value="other">Other</option>
  </select>
  <button type="submit">Submit</button>
</form>
<div class="result-item"><a href="https://example.com/profile/123">Profile Link</a></div>
</body></html>"""


# ---------------------------------------------------------------------------
# run_broker_form — dry-run & skip paths (no Playwright needed)
# ---------------------------------------------------------------------------


class TestRunBrokerFormDryRun:
    async def test_dry_run_logs_actions(self) -> None:
        actions = [
            {"type": "navigate", "value": "https://example.com"},
            {"type": "fill", "selector": "input", "value": "{{email}}"},
            {"type": "click", "selector": "button"},
        ]
        broker = _form_broker("TestForm", actions=actions)
        result = await run_broker_form(broker, PROFILE, DRY_RUN_CONFIG, dry_run=True)
        assert result["status"] == "dry_run"
        assert result["actions"] == ["navigate", "fill", "click"]

    async def test_dry_run_returns_broker_name(self) -> None:
        broker = _form_broker("Spokeo", actions=[])
        result = await run_broker_form(broker, PROFILE, DRY_RUN_CONFIG, dry_run=True)
        assert result["broker_name"] == "Spokeo"

    async def test_peopleconnect_empty_actions_returns_skipped(self) -> None:
        broker = _form_broker("Intelius", ownership_group="PeopleConnect", actions=[])
        result = await run_broker_form(broker, PROFILE, CONFIG, dry_run=True)
        assert result["status"] == "skipped"
        assert "PeopleConnect" in result["error"]

    async def test_peopleconnect_leader_not_skipped(self) -> None:
        actions = [{"type": "navigate", "value": "https://example.com"}]
        broker = _form_broker("BeenVerified", ownership_group="PeopleConnect", actions=actions)
        result = await run_broker_form(broker, PROFILE, DRY_RUN_CONFIG, dry_run=True)
        assert result["status"] == "dry_run"


# ---------------------------------------------------------------------------
# run_broker_form — real execution via page= parameter (Playwright required)
# ---------------------------------------------------------------------------


class TestRunBrokerFormViaPage:
    @requires_playwright
    async def test_fill_action_resolves_template(self, db: aiosqlite.Connection) -> None:
        actions = [{"type": "fill", "selector": "input[name='email']", "value": "{{email}}"}]
        broker = _form_broker(
            "FillTest", opt_out_url="https://test.example/optout", actions=actions
        )
        broker["id"] = await insert_broker(db, broker)

        from playwright.async_api import async_playwright

        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            try:
                page = await browser.new_page()
                await page.route(
                    "https://test.example/optout",
                    lambda route: route.fulfill(
                        status=200, content_type="text/html", body=_OPT_OUT_FORM_HTML
                    ),
                )
                result = await run_broker_form(
                    broker,
                    PROFILE,
                    CONFIG,
                    db=db,
                    page=page,
                    screenshot_dir=tempfile.mkdtemp(),
                )
                assert result["status"] == "submitted"
            finally:
                await browser.close()

    @requires_playwright
    async def test_run_with_route_interception(self, db: aiosqlite.Connection) -> None:
        actions = [
            {"type": "fill", "selector": "input[name='email']", "value": "{{email}}"},
            {"type": "click", "selector": "button[type='submit']"},
        ]
        broker = _form_broker(
            "RouteTest", opt_out_url="https://test.example/optout", actions=actions
        )
        broker["id"] = await insert_broker(db, broker)

        from playwright.async_api import async_playwright

        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            try:
                page = await browser.new_page()
                await page.route(
                    "https://test.example/optout",
                    lambda route: route.fulfill(
                        status=200, content_type="text/html", body=_OPT_OUT_FORM_HTML
                    ),
                )
                result = await run_broker_form(
                    broker,
                    PROFILE,
                    CONFIG,
                    db=db,
                    page=page,
                    screenshot_dir=tempfile.mkdtemp(),
                )
                assert result["status"] == "submitted"
            finally:
                await browser.close()

    @requires_playwright
    async def test_records_submission_in_db(self, db: aiosqlite.Connection) -> None:
        actions = [
            {"type": "fill", "selector": "input[name='email']", "value": "{{email}}"},
            {"type": "click", "selector": "button[type='submit']"},
        ]
        broker = _form_broker("DBTest", opt_out_url="https://test.example/optout", actions=actions)
        broker["id"] = await insert_broker(db, broker)

        from playwright.async_api import async_playwright

        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            try:
                page = await browser.new_page()
                await page.route(
                    "https://test.example/optout",
                    lambda route: route.fulfill(
                        status=200, content_type="text/html", body=_OPT_OUT_FORM_HTML
                    ),
                )
                result = await run_broker_form(
                    broker,
                    PROFILE,
                    CONFIG,
                    db=db,
                    page=page,
                    screenshot_dir=tempfile.mkdtemp(),
                )
                assert result["status"] == "submitted"
                latest = await get_latest_submission(db, broker["id"])
                assert latest is not None
                assert latest["status"] == "submitted"
            finally:
                await browser.close()

    @requires_playwright
    async def test_records_sent_content(self, db: aiosqlite.Connection) -> None:
        actions = [
            {"type": "fill", "selector": "input[name='email']", "value": "{{email}}"},
            {"type": "click", "selector": "button[type='submit']"},
        ]
        broker = _form_broker("SCForm", opt_out_url="https://test.example/optout", actions=actions)
        broker["id"] = await insert_broker(db, broker)

        from playwright.async_api import async_playwright

        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            try:
                page = await browser.new_page()
                await page.route(
                    "https://test.example/optout",
                    lambda route: route.fulfill(
                        status=200, content_type="text/html", body=_OPT_OUT_FORM_HTML
                    ),
                )
                await run_broker_form(
                    broker, PROFILE, CONFIG, db=db, page=page, screenshot_dir=tempfile.mkdtemp()
                )
                latest = await get_latest_submission(db, broker["id"])
                assert latest is not None
                content = latest["sent_content"] or ""
                assert "input[name='email']" in content
                assert PROFILE.email in content  # the resolved value was captured
            finally:
                await browser.close()

    @requires_playwright
    async def test_step_failure_records_failed(self, db: aiosqlite.Connection) -> None:
        actions = [{"type": "fill", "selector": "input[name='nonexistent']", "value": "x"}]
        broker = _form_broker(
            "FailTest", opt_out_url="https://test.example/optout", actions=actions
        )
        broker["id"] = await insert_broker(db, broker)

        from playwright.async_api import async_playwright

        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            try:
                page = await browser.new_page()
                await page.route(
                    "https://test.example/optout",
                    lambda route: route.fulfill(
                        status=200, content_type="text/html", body=_OPT_OUT_FORM_HTML
                    ),
                )
                result = await run_broker_form(
                    broker,
                    PROFILE,
                    CONFIG,
                    db=db,
                    page=page,
                    screenshot_dir=tempfile.mkdtemp(),
                )
                assert result["status"] == "failed"
                assert "Step 0" in result["error"]
                latest = await get_latest_submission(db, broker["id"])
                assert latest is not None
                assert latest["status"] == "failed"
            finally:
                await browser.close()

    @requires_playwright
    async def test_extract_and_resolve_profile_url(self, db: aiosqlite.Connection) -> None:
        actions = [
            {"type": "extract", "selector": ".result-item a", "attribute": "href"},
            {"type": "fill", "selector": "input[name='profileUrl']", "value": "{{profile_url}}"},
        ]
        broker = _form_broker(
            "ExtractTest", opt_out_url="https://test.example/optout", actions=actions
        )
        broker["id"] = await insert_broker(db, broker)

        from playwright.async_api import async_playwright

        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            try:
                page = await browser.new_page()
                await page.route(
                    "https://test.example/optout",
                    lambda route: route.fulfill(
                        status=200, content_type="text/html", body=_OPT_OUT_FORM_HTML
                    ),
                )
                result = await run_broker_form(
                    broker,
                    PROFILE,
                    CONFIG,
                    db=db,
                    page=page,
                    screenshot_dir=tempfile.mkdtemp(),
                )
                assert result["status"] == "submitted"
                # Verify the href was extracted and filled, not the inner text
                filled = await page.input_value("input[name='profileUrl']")
                assert filled == "https://example.com/profile/123"
            finally:
                await browser.close()

    @requires_playwright
    async def test_phone_verification_note(self, db: aiosqlite.Connection) -> None:
        actions = [
            {"type": "fill", "selector": "input[name='email']", "value": "{{email}}"},
            {"type": "click", "selector": "button[type='submit']"},
        ]
        broker = _form_broker(
            "PhoneTest",
            requires_phone_verification=True,
            opt_out_url="https://test.example/optout",
            actions=actions,
        )
        broker["id"] = await insert_broker(db, broker)

        from playwright.async_api import async_playwright

        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            try:
                page = await browser.new_page()
                await page.route(
                    "https://test.example/optout",
                    lambda route: route.fulfill(
                        status=200, content_type="text/html", body=_OPT_OUT_FORM_HTML
                    ),
                )
                result = await run_broker_form(
                    broker,
                    PROFILE,
                    CONFIG,
                    db=db,
                    page=page,
                    screenshot_dir=tempfile.mkdtemp(),
                )
                assert result["status"] == "submitted"
                assert "Phone verification required" in result["error"]
            finally:
                await browser.close()

    @requires_playwright
    async def test_wait_action_timeout(self, db: aiosqlite.Connection) -> None:
        actions = [{"type": "wait", "value": "50"}]
        broker = _form_broker(
            "WaitTest", opt_out_url="https://test.example/optout", actions=actions
        )
        broker["id"] = await insert_broker(db, broker)

        from playwright.async_api import async_playwright

        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            try:
                page = await browser.new_page()
                await page.route(
                    "https://test.example/optout",
                    lambda route: route.fulfill(
                        status=200, content_type="text/html", body=_OPT_OUT_FORM_HTML
                    ),
                )
                result = await run_broker_form(
                    broker,
                    PROFILE,
                    CONFIG,
                    db=db,
                    page=page,
                    screenshot_dir=tempfile.mkdtemp(),
                )
                assert result["status"] == "submitted"
            finally:
                await browser.close()

    @requires_playwright
    async def test_select_option_action(self, db: aiosqlite.Connection) -> None:
        actions = [
            {"type": "select_option", "selector": "select[name='reason']", "value": "privacy"}
        ]
        broker = _form_broker(
            "SelectTest", opt_out_url="https://test.example/optout", actions=actions
        )
        broker["id"] = await insert_broker(db, broker)

        from playwright.async_api import async_playwright

        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            try:
                page = await browser.new_page()
                await page.route(
                    "https://test.example/optout",
                    lambda route: route.fulfill(
                        status=200, content_type="text/html", body=_OPT_OUT_FORM_HTML
                    ),
                )
                result = await run_broker_form(
                    broker,
                    PROFILE,
                    CONFIG,
                    db=db,
                    page=page,
                    screenshot_dir=tempfile.mkdtemp(),
                )
                assert result["status"] == "submitted"
            finally:
                await browser.close()

    @requires_playwright
    async def test_screenshot_on_error(
        self, db: aiosqlite.Connection, tmp_screenshot_dir: str
    ) -> None:
        actions = [{"type": "fill", "selector": "input[name='nonexistent']", "value": "x"}]
        broker = _form_broker("SSError", opt_out_url="https://test.example/optout", actions=actions)
        broker["id"] = await insert_broker(db, broker)

        from playwright.async_api import async_playwright

        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            try:
                page = await browser.new_page()
                await page.route(
                    "https://test.example/optout",
                    lambda route: route.fulfill(
                        status=200, content_type="text/html", body=_OPT_OUT_FORM_HTML
                    ),
                )
                await run_broker_form(
                    broker,
                    PROFILE,
                    SCREENSHOT_CONFIG,
                    db=db,
                    page=page,
                    screenshot_dir=tmp_screenshot_dir,
                )
                screenshots = list(Path(tmp_screenshot_dir).glob("broker_*.png"))
                assert len(screenshots) >= 1
            finally:
                await browser.close()

    @requires_playwright
    async def test_no_url_configured_raises_error(self, db: aiosqlite.Connection) -> None:
        broker = _form_broker("NoURL", actions=[{"type": "fill", "selector": "x", "value": "y"}])
        broker["id"] = await insert_broker(db, broker)

        from playwright.async_api import async_playwright

        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            try:
                page = await browser.new_page()
                result = await run_broker_form(
                    broker,
                    PROFILE,
                    CONFIG,
                    db=db,
                    page=page,
                    screenshot_dir=tempfile.mkdtemp(),
                )
                assert result["status"] == "failed"
                assert "No URL configured" in result["error"]
            finally:
                await browser.close()


# ---------------------------------------------------------------------------
# Full browser path tests (page=None)
# ---------------------------------------------------------------------------


class TestUnknownActionType:
    @requires_playwright
    async def test_unknown_action_type_records_failed(self, db: aiosqlite.Connection) -> None:
        actions = [{"type": "nvaigate", "selector": "input", "value": "x"}]
        broker = _form_broker(
            "TypoTest", opt_out_url="https://test.example/optout", actions=actions
        )
        broker["id"] = await insert_broker(db, broker)

        from playwright.async_api import async_playwright

        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            try:
                page = await browser.new_page()
                await page.route(
                    "https://test.example/optout",
                    lambda route: route.fulfill(
                        status=200, content_type="text/html", body=_OPT_OUT_FORM_HTML
                    ),
                )
                result = await run_broker_form(
                    broker,
                    PROFILE,
                    CONFIG,
                    db=db,
                    page=page,
                    screenshot_dir=tempfile.mkdtemp(),
                )
                assert result["status"] == "failed"
                assert "Unknown action type" in result["error"]
                latest = await get_latest_submission(db, broker["id"])
                assert latest is not None
                assert latest["status"] == "failed"
            finally:
                await browser.close()


class TestRunBrokerFormFullBrowser:
    @requires_playwright
    async def test_full_browser_records_failed_submission(self, db: aiosqlite.Connection) -> None:
        broker = _form_broker(
            "BadURL",
            opt_out_url="https://nonexistent.invalid.test/optout",
            actions=[],
        )
        broker["id"] = await insert_broker(db, broker)
        result = await run_broker_form(
            broker,
            PROFILE,
            CONFIG,
            db=db,
            screenshot_dir=tempfile.mkdtemp(),
        )
        assert result["status"] == "failed"
        latest = await get_latest_submission(db, broker["id"])
        assert latest is not None
        assert latest["status"] == "failed"


# ---------------------------------------------------------------------------
# CAPTCHA handling tests
# ---------------------------------------------------------------------------


class TestRunBrokerFormPageExceptionHandler:
    @requires_playwright
    async def test_page_path_catches_execution_error(self, db: aiosqlite.Connection) -> None:
        broker = _form_broker(
            "ExecFail",
            opt_out_url="https://test.example/optout",
            actions=[],
        )
        broker["id"] = await insert_broker(db, broker)

        async def _raise_err(*args: object, **kwargs: object) -> dict[str, object]:
            raise RuntimeError("forced execution failure")

        with patch(
            "app.engine.browser_engine._execute_actions_on_page",
            side_effect=_raise_err,
        ):
            from playwright.async_api import async_playwright

            async with async_playwright() as p:
                browser = await p.chromium.launch(headless=True)
                try:
                    page = await browser.new_page()
                    result = await run_broker_form(
                        broker,
                        PROFILE,
                        CONFIG,
                        db=db,
                        page=page,
                        screenshot_dir=tempfile.mkdtemp(),
                    )
                    assert result["status"] == "failed"
                    assert "forced execution failure" in result["error"]
                    latest = await get_latest_submission(db, broker["id"])
                    assert latest is not None
                    assert latest["status"] == "failed"
                finally:
                    await browser.close()


class TestCaptchaHandling:
    async def test_captcha_required_no_api_key_returns_failed(
        self, db: aiosqlite.Connection
    ) -> None:
        broker = _form_broker(
            "CaptchaBroker",
            requires_captcha=True,
            actions=[{"type": "navigate", "value": "https://example.com"}],
        )
        broker["id"] = await insert_broker(db, broker)
        result = await run_broker_form(broker, PROFILE, NO_CAPTCHA_CONFIG)
        assert result["status"] == "failed"
        assert "no API key" in result["error"]

    async def test_broker_without_requires_captcha_passes(self) -> None:
        broker = _form_broker(
            "NoCaptchaBroker",
            requires_captcha=False,
            actions=[{"type": "navigate", "value": "https://example.com"}],
        )
        result = await run_broker_form(broker, PROFILE, DRY_RUN_CONFIG, dry_run=True)
        assert result["status"] == "dry_run"

    async def test_dry_run_captcha_broker_returns_dry_run_not_failed(
        self, db: aiosqlite.Connection
    ) -> None:
        broker = _form_broker(
            "DryRunCaptcha",
            requires_captcha=True,
            actions=[{"type": "navigate", "value": "https://example.com"}],
        )
        broker["id"] = await insert_broker(db, broker)
        result = await run_broker_form(broker, PROFILE, NO_CAPTCHA_CONFIG, dry_run=True)
        assert result["status"] == "dry_run"
        # Verify no failed submission was written
        latest = await get_latest_submission(db, broker["id"])
        assert latest is None

    async def test_captcha_preflight_records_submission_in_db(
        self, db: aiosqlite.Connection
    ) -> None:
        broker = _form_broker(
            "CapDB",
            requires_captcha=True,
            actions=[{"type": "navigate", "value": "https://example.com"}],
        )
        broker["id"] = await insert_broker(db, broker)
        result = await run_broker_form(broker, PROFILE, NO_CAPTCHA_CONFIG, db=db)
        assert result["status"] == "failed"
        latest = await get_latest_submission(db, broker["id"])
        assert latest is not None
        assert latest["status"] == "failed"
        assert "no API key" in (latest["error_message"] or "")


# ---------------------------------------------------------------------------
# run_form_batch tests
# ---------------------------------------------------------------------------


class TestRunFormBatch:
    async def _seed_form_db(self, db: aiosqlite.Connection) -> list[dict[str, Any]]:
        brokers: list[dict[str, Any]] = [
            _form_broker(
                "BeenVerified",
                ownership_group="PeopleConnect",
                actions=[
                    {"type": "navigate", "value": "https://suppression.peopleconnect.us/login"}
                ],
                opt_out_url="https://suppression.peopleconnect.us/login",
            ),
            _form_broker("Intelius", ownership_group="PeopleConnect", actions=[]),
            _form_broker("TruthFinder", ownership_group="PeopleConnect", actions=[]),
            _form_broker(
                "Spokeo", actions=[{"type": "navigate", "value": "https://spokeo.com/optout"}]
            ),
            _form_broker(
                "PeekYou", actions=[{"type": "navigate", "value": "https://peekyou.com/optout"}]
            ),
        ]
        for b in brokers:
            b["id"] = await insert_broker(db, b)
        return brokers

    async def test_batch_fetches_only_form_brokers(self, db: aiosqlite.Connection) -> None:
        await self._seed_form_db(db)
        await insert_broker(db, {"name": "EmailBroker", "method": "email", "email": "e@e.com"})
        from app.db import get_eligible_brokers

        eligible = await get_eligible_brokers(db, "form", 30)
        form_names = {b["name"] for b in eligible}
        assert "EmailBroker" not in form_names

    async def test_peopleconnect_dedup_leader_runs_others_skipped(
        self, db: aiosqlite.Connection
    ) -> None:
        brokers = await self._seed_form_db(db)
        from app.config import ScheduleConfig

        config = Config(
            profile=PROFILE,
            email=EmailConfig(smtp_host="localhost", smtp_port=587),
            options=OptionsConfig(dry_run=True),
            schedule=ScheduleConfig(batch_size=10, inter_request_delay_seconds=0),
        )
        results = await run_form_batch(config, db)
        statuses = {r["broker_name"]: r["status"] for r in results}
        assert statuses.get("BeenVerified") == "dry_run"
        assert statuses.get("Intelius") == "skipped"
        assert statuses.get("TruthFinder") == "skipped"
        assert statuses["Spokeo"] == "dry_run"
        assert statuses["PeekYou"] == "dry_run"

        # Verify skipped submissions persisted in DB
        intelius = next(b for b in brokers if b["name"] == "Intelius")
        latest = await get_latest_submission(db, intelius["id"])
        assert latest is not None
        assert latest["status"] == "skipped"

    async def test_batch_handles_individual_failure(self, db: aiosqlite.Connection) -> None:
        await self._seed_form_db(db)
        from app.config import ScheduleConfig

        config = Config(
            profile=PROFILE,
            email=EmailConfig(smtp_host="localhost", smtp_port=587),
            options=OptionsConfig(dry_run=True),
            schedule=ScheduleConfig(batch_size=10, inter_request_delay_seconds=0),
        )
        results = await run_form_batch(config, db)
        assert len(results) >= 5
        seen = {r["broker_name"] for r in results}
        assert "BeenVerified" in seen and "Intelius" in seen and "TruthFinder" in seen
        assert "Spokeo" in seen and "PeekYou" in seen

    async def test_batch_respects_delay(self, db: aiosqlite.Connection) -> None:
        await self._seed_form_db(db)
        from app.config import ScheduleConfig

        config = Config(
            profile=PROFILE,
            email=EmailConfig(smtp_host="localhost", smtp_port=587),
            options=OptionsConfig(dry_run=True),
            schedule=ScheduleConfig(batch_size=10, inter_request_delay_seconds=2),
        )
        with patch("app.engine.browser_engine.asyncio.sleep") as mock_sleep:
            await run_form_batch(config, db)
        assert mock_sleep.call_count >= 1

    async def test_batch_respects_batch_size(self, db: aiosqlite.Connection) -> None:
        await self._seed_form_db(db)
        from app.config import ScheduleConfig

        config = Config(
            profile=PROFILE,
            email=EmailConfig(smtp_host="localhost", smtp_port=587),
            options=OptionsConfig(dry_run=True),
            schedule=ScheduleConfig(batch_size=2, inter_request_delay_seconds=0),
        )
        results = await run_form_batch(config, db)
        run_count = sum(1 for r in results if r["status"] == "dry_run")
        assert run_count <= 2


# ---------------------------------------------------------------------------
# Template resolution tests
# ---------------------------------------------------------------------------


class TestTemplateResolution:
    def test_profile_fields_resolved(self) -> None:
        result = _resolve_template("{{email}}", PROFILE, {})
        assert result == "jane.doe@example.com"

    def test_multiple_variables_resolved(self) -> None:
        result = _resolve_template("{{first_name}} {{last_name}}", PROFILE, {})
        assert result == "Jane Doe"

    def test_extracted_profile_url_used(self) -> None:
        extracted = {"profile_url": "https://example.com/profile/42"}
        result = _resolve_template("{{profile_url}}", PROFILE, extracted)
        assert result == "https://example.com/profile/42"

    def test_unknown_variable_preserved(self) -> None:
        result = _resolve_template("{{unknown}}", PROFILE, {})
        assert result == "{{unknown}}"

    def test_address_city_resolved(self) -> None:
        result = _resolve_template("{{city}}", PROFILE, {})
        assert result == "SF"

    def test_address_state_resolved(self) -> None:
        result = _resolve_template("{{state}}", PROFILE, {})
        assert result == "CA"

    def test_address_street_resolved(self) -> None:
        result = _resolve_template("{{street}}", PROFILE, {})
        assert result == "123 Main St"

    def test_address_zip_resolved(self) -> None:
        result = _resolve_template("{{zip}}", PROFILE, {})
        assert result == "94102"


# ---------------------------------------------------------------------------
# Screenshot path tests
# ---------------------------------------------------------------------------


class TestURLValidation:
    _VALIDATE_CONFIG = Config(
        profile=PROFILE,
        email=EmailConfig(smtp_host="localhost", smtp_port=587),
        options=OptionsConfig(validate_urls=True),
    )

    async def test_http_url_blocked(self) -> None:
        with pytest.raises(ValueError, match="must use https://"):
            await _validate_navigation_url("http://example.com/optout", self._VALIDATE_CONFIG)

    async def test_localhost_blocked(self) -> None:
        with pytest.raises(ValueError, match="SSRF blocked"):
            await _validate_navigation_url("https://localhost/optout", self._VALIDATE_CONFIG)

    async def test_loopback_ip_blocked(self) -> None:
        with pytest.raises(ValueError, match="SSRF blocked"):
            await _validate_navigation_url("https://127.0.0.1/optout", self._VALIDATE_CONFIG)

    async def test_rfc1918_blocked(self) -> None:
        with pytest.raises(ValueError, match="SSRF blocked"):
            await _validate_navigation_url("https://192.168.1.1/optout", self._VALIDATE_CONFIG)

    async def test_link_local_blocked(self) -> None:
        with pytest.raises(ValueError, match="SSRF blocked"):
            await _validate_navigation_url("https://169.254.169.254/optout", self._VALIDATE_CONFIG)

    async def test_https_public_url_allowed(self) -> None:
        await _validate_navigation_url("https://example.com/optout", self._VALIDATE_CONFIG)


class TestScreenshotPath:
    def test_build_path_in_dir(self, tmp_screenshot_dir: str) -> None:
        path = _build_screenshot_path(tmp_screenshot_dir, 42, "2026-01-01T00:00:00")
        assert path.startswith(tmp_screenshot_dir)
        assert "broker_42" in path
        assert path.endswith(".png")

    def test_build_path_default_dir(self) -> None:
        path = _build_screenshot_path("/app/screenshots", 1, "2026-01-01T00:00:00")
        assert path.startswith("/app/screenshots")
        assert path.endswith(".png")
