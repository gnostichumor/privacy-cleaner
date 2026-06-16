"""Playwright browser automation for form-based data broker opt-outs.

Drives declarative action sequences (navigate / fill / click / wait /
select_option / screenshot / extract) loaded from the ``actions`` column in
``brokers``.  PeopleConnect group deduplication, CAPTCHA solving, and phone-
verification handling are all built in.
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import re
import socket
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from app.config import Config, ProfileConfig
from app.db import insert_submission

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Template resolution
# ---------------------------------------------------------------------------

_TEMPLATE_RE = re.compile(r"\{\{(\w+)\}\}")

# ProfileConfig fields that correspond to template variables
_PROFILE_FIELDS = frozenset(ProfileConfig.model_fields.keys())

# Address fields mapped from profile.addresses[0]
_ADDRESS_FIELD_ATTRS = {
    "city": "city",
    "state": "state",
    "street": "street",
    "zip": "zip",
}


def _build_screenshot_path(screenshot_dir: str, broker_id: int | None, ts_iso: str) -> str:
    """Build a deterministic screenshot path rooted at *screenshot_dir*."""
    suffix = ts_iso.replace(":", "").replace("-", "")
    name = f"broker_{broker_id}_{suffix}.png"
    return str(Path(screenshot_dir) / name)


def _resolve_template(value: str, profile: ProfileConfig, extracted: dict[str, str]) -> str:
    """Replace ``{{variable}}`` placeholders in *value* with profile or extracted data."""

    def _replacer(m: re.Match[str]) -> str:
        var = m.group(1)
        if var in extracted:
            return extracted[var]
        if var in _PROFILE_FIELDS:
            return str(getattr(profile, var))
        if var in _ADDRESS_FIELD_ATTRS:
            if profile.addresses:
                return str(getattr(profile.addresses[0], _ADDRESS_FIELD_ATTRS[var]))
            return ""
        if var == "profile_url":
            return extracted.get("profile_url", "")
        return m.group(0)

    return _TEMPLATE_RE.sub(_replacer, value)


# ---------------------------------------------------------------------------
# CAPTCHA support
# ---------------------------------------------------------------------------


async def _solve_captcha_if_needed(
    broker: dict[str, Any],
    config: Config,
    page: Any,
) -> str | None:
    """Try to solve a CAPTCHA on the current page.

    Returns the ``gRecaptchaResponse`` token on success, or ``None``.
    """
    if not broker.get("requires_captcha"):
        return None
    if not config.captcha.api_key.get_secret_value():
        logger.warning(
            "CAPTCHA required for %s but no API key configured",
            broker["name"],
        )
        return None

    try:  # pragma: no cover
        import capsolver

        capsolver.api_key = config.captcha.api_key.get_secret_value()

        website_url = page.url
        sitekey: str | None = await page.evaluate(
            """() => {
                const el = document.querySelector('[data-sitekey]');
                return el ? el.getAttribute('data-sitekey') : null;
            }"""
        )
        if not sitekey:
            sitekey = await page.evaluate(
                """() => {
                    const src = document.querySelector('.g-recaptcha')?.getAttribute('data-sitekey');
                    return src || null;
                }"""
            )
        if not sitekey:
            logger.warning("No sitekey found on page for %s", broker["name"])
            return None

        solution = await asyncio.to_thread(
            capsolver.solve,
            {
                "type": "ReCaptchaV2TaskProxyLess",
                "websiteURL": website_url,
                "websiteKey": sitekey,
            },
        )
        token = solution.get("gRecaptchaResponse", "")
        logger.info("CAPTCHA solved for %s", broker["name"])
        return token  # type: ignore[no-any-return]
    except Exception as exc:
        logger.error("CAPTCHA solving failed for %s: %s", broker["name"], exc)
        return None


# ---------------------------------------------------------------------------
# Internal: failure submission helper
# ---------------------------------------------------------------------------


_ERROR_MAX_LENGTH = 500

_PII_REDACTION_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"[\w.-]+@[\w.-]+\.\w+"), "[EMAIL]"),
    (re.compile(r"\b\d{3}[-.]?\d{3}[-.]?\d{4}\b"), "[PHONE]"),
    (re.compile(r"\d{3}-\d{2}-\d{4}"), "[SSN]"),
    (re.compile(r"gRecaptchaResponse['\"]?\s*:\s*['\"]?[^\s,}'\"]+"), "[CAPTCHA_TOKEN]"),
    (re.compile(r"api[_-]?key=['\"]?[^\s&'\"]+"), "[API_KEY]"),
    (
        re.compile(
            r"\b\d+\s+\w+\s+(?:St|Street|Ave|Avenue|Rd|Road|Dr|Drive|Blvd|Ln|Lane|Ct|Court)\b",
            re.IGNORECASE,
        ),
        "[ADDRESS]",
    ),
]


def _sanitize_error(msg: str) -> str:
    """Redact PII and truncate error messages for safe storage."""
    sanitized = msg
    for pattern, replacement in _PII_REDACTION_PATTERNS:
        sanitized = pattern.sub(replacement, sanitized)
    if len(sanitized) > _ERROR_MAX_LENGTH:
        sanitized = sanitized[:_ERROR_MAX_LENGTH] + "..."
    return sanitized


async def _record_failed_submission(
    db: Any,
    broker_id: int | None,
    broker_name: str,
    error_msg: str,
    submitted_at: str | None = None,
) -> None:
    """Record a failed submission, preserving the original error if DB write fails."""
    if db is None or broker_id is None:
        return
    sanitized = _sanitize_error(error_msg)
    try:
        await insert_submission(
            db,
            {
                "broker_id": broker_id,
                "status": "failed",
                "error_message": sanitized,
                **({"submitted_at": submitted_at} if submitted_at else {}),
            },
        )
    except Exception as db_exc:
        logger.error("Failed to record submission for %s: %s", broker_name, db_exc)


def _failed_result(
    broker_id: int | None,
    broker_name: str,
    error_msg: str,
) -> dict[str, Any]:
    """Build a failed result dict."""
    return {
        "broker_id": broker_id,
        "broker_name": broker_name,
        "status": "failed",
        "error": error_msg,
    }


# ---------------------------------------------------------------------------
# URL validation (SSRF protection)
# ---------------------------------------------------------------------------

_PRIVATE_NETWORKS = [
    ipaddress.ip_network("127.0.0.0/8"),  # loopback
    ipaddress.ip_network("10.0.0.0/8"),  # RFC 1918
    ipaddress.ip_network("172.16.0.0/12"),  # RFC 1918
    ipaddress.ip_network("192.168.0.0/16"),  # RFC 1918
    ipaddress.ip_network("169.254.0.0/16"),  # link-local
    ipaddress.ip_network("::1/128"),  # IPv6 loopback
    ipaddress.ip_network("fc00::/7"),  # IPv6 unique local
    ipaddress.ip_network("fe80::/10"),  # IPv6 link-local
    ipaddress.ip_network("0.0.0.0/8"),  # current network
]


async def _validate_navigation_url(url: str, config: Config) -> None:
    """Validate a navigation URL: https-only, no private/reserved IP destinations.

    Raises ValueError for disallowed URLs. Skips DNS resolution when
    config.options.validate_urls is False (test environments).
    """
    if not url.startswith("https://"):
        raise ValueError(f"URL must use https://, got: {url[:20]}...")

    hostname = urlparse(url).hostname
    if not hostname:
        raise ValueError(f"Could not parse hostname from URL: {url[:50]}...")

    if not config.options.validate_urls:
        return

    # Resolve hostname to IPs (run blocking DNS in thread)
    try:
        addrs = await asyncio.to_thread(
            socket.getaddrinfo, hostname, None, socket.AF_UNSPEC, socket.SOCK_STREAM
        )
    except socket.gaierror as exc:
        raise ValueError(f"Could not resolve hostname: {hostname}") from exc

    for addr in addrs:
        ip_str = addr[4][0]
        try:
            ip = ipaddress.ip_address(ip_str)
        except ValueError:
            continue  # Non-IP address from getaddrinfo, skip
        for net in _PRIVATE_NETWORKS:
            if ip in net:
                raise ValueError(
                    f"URL resolves to private/reserved IP {ip_str} ({hostname}), SSRF blocked"
                )


async def _block_private_requests(page: Any) -> None:
    """Install Playwright route handler to block requests to private IPs."""

    async def _route_handler(route: Any) -> None:
        host = urlparse(route.request.url).hostname or ""
        try:
            ip = ipaddress.ip_address(host)
            for net in _PRIVATE_NETWORKS:
                if ip in net:
                    await route.abort()
                    logger.warning("Blocked request to private IP: %s", host)
                    return
        except ValueError:
            pass
        await route.fallback()

    await page.route("**/*", _route_handler)


# ---------------------------------------------------------------------------
# Single-broker form executor
# ---------------------------------------------------------------------------


async def run_broker_form(
    broker: dict[str, Any],
    profile: ProfileConfig,
    config: Config,
    *,
    dry_run: bool = False,
    db: Any = None,
    screenshot_dir: str = "/app/screenshots",
    page: Any = None,
) -> dict[str, Any]:
    """Execute declarative Playwright actions for a single form-method broker.

    Args:
        broker: Broker dict (must include ``actions`` as ``list[dict]``).
        profile: User profile for template variable substitution.
        config: Full application config (captcha, options, schedule, …).
        dry_run: If ``True``, log planned actions without launching a browser.
        db: Optional aiosqlite connection for recording submissions.
        screenshot_dir: Directory for error screenshots (default
            ``/app/screenshots``).
        page: Optional Playwright Page for testing. When provided the
            caller manages browser lifecycle.

    Returns:
        ``{"broker_id": int | None, "broker_name": str, "status": str,
        "error": str | None}``.  Dry-run results also include ``"actions"``.
    """
    broker_id: int | None = broker.get("id")
    broker_name: str = broker["name"]
    actions: list[dict[str, Any]] = broker.get("actions", [])
    if isinstance(actions, str):
        import json as _json

        actions = _json.loads(actions)

    # --- PeopleConnect empty-actions skip (group member) -------------------
    if broker.get("ownership_group") == "PeopleConnect" and not actions:
        logger.info(
            "Skipping %s — covered by PeopleConnect group leader submission",
            broker_name,
        )
        return {
            "broker_id": broker_id,
            "broker_name": broker_name,
            "status": "skipped",
            "error": "Covered by PeopleConnect group leader submission",
        }

    # --- Dry run -----------------------------------------------------------
    if dry_run:
        action_types = [a["type"] for a in actions]
        logger.info(
            "DRY RUN — %s actions: %s",
            broker_name,
            ", ".join(action_types),
        )
        return {
            "broker_id": broker_id,
            "broker_name": broker_name,
            "status": "dry_run",
            "actions": action_types,
        }

    # --- CAPTCHA pre-flight check (no browser needed) --------------------
    if broker.get("requires_captcha") and not config.captcha.api_key.get_secret_value():
        error_msg = "CAPTCHA required but no API key configured"
        logger.warning("%s: %s", broker_name, error_msg)
        await _record_failed_submission(db, broker_id, broker_name, error_msg)
        return _failed_result(broker_id, broker_name, error_msg)

    # --- Real execution ----------------------------------------------------
    extracted: dict[str, str] = {}

    if page is not None:
        try:
            return await _execute_actions_on_page(
                page,
                broker,
                actions,
                profile,
                config,
                extracted,
                db,
                broker_id,
                broker_name,
                screenshot_dir,
            )
        except Exception as exc:
            error_msg = str(exc)
            logger.error("%s: %s", broker_name, error_msg)
            await _record_failed_submission(db, broker_id, broker_name, error_msg)
            return _failed_result(broker_id, broker_name, error_msg)

    try:
        from playwright.async_api import async_playwright

        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            try:
                _page = await browser.new_page()
                return await _execute_actions_on_page(
                    _page,
                    broker,
                    actions,
                    profile,
                    config,
                    extracted,
                    db,
                    broker_id,
                    broker_name,
                    screenshot_dir,
                )
            finally:
                await browser.close()
    except Exception as exc:
        error_msg = str(exc)
        logger.error("%s: %s", broker_name, error_msg)
        await _record_failed_submission(db, broker_id, broker_name, error_msg)
        return _failed_result(broker_id, broker_name, error_msg)


# ---------------------------------------------------------------------------
# Internal: actions executor (shared by browser path and test page path)
# ---------------------------------------------------------------------------


async def _execute_actions_on_page(
    page: Any,
    broker: dict[str, Any],
    actions: list[dict[str, Any]],
    profile: ProfileConfig,
    config: Config,
    extracted: dict[str, str],
    db: Any,
    broker_id: int | None,
    broker_name: str,
    screenshot_dir: str,
) -> dict[str, Any]:
    # Block private/reserved IP destinations at the network level
    await _block_private_requests(page)

    # Initial navigation — first *navigate* action, or fallback URLs
    nav_actions = [a for a in actions if a["type"] == "navigate"]
    if nav_actions:
        url = _resolve_template(nav_actions[0].get("value", ""), profile, extracted)
        await _validate_navigation_url(url, config)
        await page.goto(url)
        nav_idx = actions.index(nav_actions[0])
        actions = actions[nav_idx + 1 :]
    elif broker.get("suppression_url"):
        url = str(broker["suppression_url"])
        await _validate_navigation_url(url, config)
        await page.goto(url)
    elif broker.get("opt_out_url"):
        url = str(broker["opt_out_url"])
        await _validate_navigation_url(url, config)
        await page.goto(url)
    else:
        raise ValueError(f"No URL configured for {broker_name}")

    # CAPTCHA solving (metadata-driven)
    if broker.get("requires_captcha") and config.captcha.api_key.get_secret_value():
        try:
            captcha_token = await _solve_captcha_if_needed(broker, config, page)
            if captcha_token is None:
                raise RuntimeError("CAPTCHA required but solving returned no token")
            await page.evaluate(
                """token => {
                  const el = document.getElementById('g-recaptcha-response');
                  if (el) el.innerHTML = token;
                }""",
                captcha_token,
            )
        except Exception as captcha_exc:
            error_msg = f"CAPTCHA solving failed: {captcha_exc}"
            logger.error("%s: %s", broker_name, error_msg)
            if config.options.screenshot_on_error:
                path = _build_screenshot_path(
                    screenshot_dir,
                    broker_id,
                    datetime.now(UTC).isoformat(),
                )
                try:
                    await page.screenshot(path=path)
                    logger.info("Error screenshot saved: %s", path)
                except Exception:
                    logger.exception("Failed to save error screenshot")
            await _record_failed_submission(db, broker_id, broker_name, error_msg)
            return _failed_result(broker_id, broker_name, error_msg)

    # Action dispatcher
    for i, action in enumerate(actions):
        action_type = action["type"]
        selector = str(action.get("selector", ""))
        value = str(action.get("value", ""))

        try:
            if action_type == "navigate":
                url = _resolve_template(value, profile, extracted)
                await _validate_navigation_url(url, config)
                await page.goto(url)
            elif action_type == "fill":
                resolved = _resolve_template(value, profile, extracted)
                await page.fill(selector, resolved)
            elif action_type == "click":
                await page.click(selector)
            elif action_type == "wait":
                if selector:
                    await page.wait_for_selector(selector)
                else:
                    await page.wait_for_timeout(int(value))
            elif action_type == "select_option":
                await page.select_option(selector, value)
            elif action_type == "screenshot":
                path = _build_screenshot_path(
                    screenshot_dir,
                    broker_id,
                    datetime.now(UTC).isoformat(),
                )
                await page.screenshot(path=path)
                logger.info("Screenshot saved: %s", path)
            elif action_type == "extract":
                if action.get("attribute") == "href":
                    text = await page.get_attribute(selector, "href") or ""
                else:
                    text = await page.inner_text(selector)
                extracted["profile_url"] = text
                logger.info("Extracted profile_url: %s", text[:100])
            else:
                raise ValueError(f"Unknown action type: {action_type}")
        except Exception as step_exc:
            error_msg = f"Step {i} ({action_type}) failed: {step_exc}"
            logger.error("%s: %s", broker_name, error_msg)
            if config.options.screenshot_on_error:
                path = _build_screenshot_path(
                    screenshot_dir,
                    broker_id,
                    datetime.now(UTC).isoformat(),
                )
                try:
                    await page.screenshot(path=path)
                    logger.info("Error screenshot saved: %s", path)
                except Exception:
                    logger.exception("Failed to save error screenshot")
            await _record_failed_submission(db, broker_id, broker_name, error_msg)
            return _failed_result(broker_id, broker_name, error_msg)

    # Phone verification note
    if broker.get("requires_phone_verification"):
        logger.info(
            "%s: actions complete — phone verification required",
            broker_name,
        )

    # Success
    status = "submitted"
    if db is not None and broker_id is not None:
        await insert_submission(
            db,
            {"broker_id": broker_id, "status": status},
        )
    logger.info("%s: form submitted successfully", broker_name)
    return {
        "broker_id": broker_id,
        "broker_name": broker_name,
        "status": status,
        "error": (
            "Phone verification required" if broker.get("requires_phone_verification") else None
        ),
    }


# ---------------------------------------------------------------------------
# Batch form runner
# ---------------------------------------------------------------------------


async def run_form_batch(
    config: Config,
    db: Any,
) -> list[dict[str, Any]]:
    """Run form opt-outs for all eligible form-method brokers.

    Handles PeopleConnect group deduplication: if any PeopleConnect broker
    is eligible, only the group leader (broker with non-empty actions) runs;
    the other 6 group members are recorded as ``skipped``.

    Args:
        config: Application config.
        db: aiosqlite database connection.

    Returns:
        List of result dicts, one per broker considered (including skipped
        PeopleConnect non-leaders).
    """
    from app.db import get_eligible_brokers

    brokers = await get_eligible_brokers(db, "form", config.schedule.re_lists_after_days)

    # --- PeopleConnect group dedup -----------------------------------------
    pc_brokers = [b for b in brokers if b.get("ownership_group") == "PeopleConnect"]
    pc_leader = next((b for b in pc_brokers if b.get("actions")), None)
    pc_non_leaders = [b for b in pc_brokers if not b.get("actions")]

    # Build the final broker list: non-PC brokers + PC leader (if eligible)
    run_brokers: list[dict[str, Any]] = [
        b for b in brokers if b.get("ownership_group") != "PeopleConnect"
    ]
    if pc_leader is not None:
        run_brokers.append(pc_leader)

    run_brokers = run_brokers[: config.schedule.batch_size]

    logger.info(
        "Batch: %d form brokers to run (batch size %d, %d PC members skipped)",
        len(run_brokers),
        config.schedule.batch_size,
        len(pc_non_leaders),
    )

    results: list[dict[str, Any]] = []

    # Record skipped PC non-leaders
    for b in pc_non_leaders:
        b_id: int | None = b.get("id")
        if b_id is not None:
            await insert_submission(
                db,
                {
                    "broker_id": b_id,
                    "status": "skipped",
                    "error_message": "Covered by PeopleConnect group leader submission",
                },
            )
        results.append(
            {
                "broker_id": b_id,
                "broker_name": b["name"],
                "status": "skipped",
                "error": "Covered by PeopleConnect group leader submission",
            }
        )

    delay = config.schedule.inter_request_delay_seconds

    for i, broker in enumerate(run_brokers):
        logger.info(
            "Processing form broker %d/%d: %s",
            i + 1,
            len(run_brokers),
            broker["name"],
        )

        try:
            result = await run_broker_form(
                broker,
                config.profile,
                config,
                dry_run=config.options.dry_run,
                db=db,
            )
        except Exception as exc:
            result = {
                "broker_id": broker.get("id"),
                "broker_name": broker["name"],
                "status": "failed",
                "error": str(exc),
            }

        results.append(result)

        if i < len(run_brokers) - 1 and delay > 0:
            await asyncio.sleep(delay)

    submitted = sum(1 for r in results if r["status"] == "submitted")
    failed = sum(1 for r in results if r["status"] == "failed")
    skipped = sum(1 for r in results if r["status"] == "skipped")
    dry = sum(1 for r in results if r["status"] == "dry_run")
    logger.info(
        "Form batch complete: %d submitted, %d failed, %d skipped, %d dry-run, %d total",
        submitted,
        failed,
        skipped,
        dry,
        len(results),
    )

    return results


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":  # pragma: no cover
    import argparse
    import asyncio as _asyncio

    import aiosqlite as _aiosqlite

    async def _cli() -> None:
        parser = argparse.ArgumentParser(description="Run browser-based data broker opt-outs.")
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Preview action sequences without launching a browser.",
        )
        parser.add_argument(
            "--broker",
            type=str,
            default=None,
            help="Target a specific form broker by case-insensitive partial name.",
        )
        args = parser.parse_args()

        from app.config import get_config_path, get_database_path, load_config
        from app.db import get_all_brokers, init_db

        config = load_config(get_config_path())
        if args.dry_run:
            config.options.dry_run = True

        async with _aiosqlite.connect(get_database_path()) as db:
            await init_db(db)

            if args.broker:
                brokers = await get_all_brokers(db)
                form_brokers = [b for b in brokers if b["method"] == "form"]
                broker = next(
                    (b for b in form_brokers if args.broker.lower() in b["name"].lower()),
                    None,
                )
                if not broker:
                    print(f"Form broker '{args.broker}' not found")
                    return
                result = await run_broker_form(
                    broker,
                    config.profile,
                    config,
                    dry_run=config.options.dry_run,
                    db=db,
                )
                print(result)
            else:
                results = await run_form_batch(config, db)
                submitted = sum(1 for r in results if r["status"] == "submitted")
                skipped = sum(1 for r in results if r["status"] == "skipped")
                failed = sum(1 for r in results if r["status"] == "failed")
                dry = sum(1 for r in results if r["status"] == "dry_run")
                print(
                    f"{submitted} submitted, {skipped} skipped, "
                    f"{failed} failed, {dry} dry-run out of {len(results)} brokers"
                )

    _asyncio.run(_cli())
