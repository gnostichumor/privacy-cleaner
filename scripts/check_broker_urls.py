"""Liveness checker for broker opt-out URLs.

Standalone, network-gated tool. NEVER imported by the app and NEVER run by the
unit test suite — it hits the real internet. Run it manually or via the scheduled
``broker-urls`` CI workflow:

    python -m scripts.check_broker_urls

The decision logic (:func:`classify`) is a pure function so it can be unit-tested
without network access; only the orchestration performs real HTTP requests.
"""

import asyncio
import logging
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
import yaml

logger = logging.getLogger(__name__)

DEFAULT_YAML_PATH = "data/brokers.yaml"
USER_AGENT = "open-delete-broker-url-checker/1.0 (+https://github.com/gnostichumor/open-delete)"
REQUEST_TIMEOUT = 10


def classify(status: int | None, requested_url: str, final_url: str | None) -> tuple[str, str]:
    """Classify a request outcome into ``(state, note)``.

    ``state`` is one of ``"ok"``, ``"drift"``, or ``"unreachable"``.

    Rules:
      - ``status is None`` (request raised / connection error) -> unreachable.
      - ``status >= 400`` -> drift (``HTTP {status}``).
      - redirected to a different host than requested -> drift.
      - otherwise -> ok.
    """
    if status is None:
        return "unreachable", "connection error"

    if status >= 400:
        return "drift", f"HTTP {status}"

    if final_url is not None:
        requested_host = urlparse(requested_url).hostname
        final_host = urlparse(final_url).hostname
        if final_host is not None and final_host != requested_host:
            return "drift", f"redirected to {final_host}"

    return "ok", f"HTTP {status}"


def load_broker_urls(yaml_path: str) -> list[tuple[str, str]]:
    """Return ``(broker_name, opt_out_url)`` for every broker with a non-empty URL.

    The top-level YAML may be a list of broker dicts or a dict with a ``brokers``
    key; both shapes are handled.
    """
    raw: Any = yaml.safe_load(Path(yaml_path).read_text()) or {}
    brokers = raw.get("brokers") or [] if isinstance(raw, dict) else raw

    pairs: list[tuple[str, str]] = []
    for broker in brokers:
        if not isinstance(broker, dict):
            continue
        name = broker.get("name")
        url = broker.get("opt_out_url")
        if name and url:
            pairs.append((str(name), str(url)))
    return pairs


async def check_one(client: httpx.AsyncClient, name: str, url: str) -> dict[str, str]:
    """Fetch ``url`` and classify the result. Connection errors map to ``status=None``."""
    status: int | None
    final_url: str | None
    try:
        response = await client.get(url, follow_redirects=True, timeout=REQUEST_TIMEOUT)
        status = response.status_code
        final_url = str(response.url)
    except httpx.HTTPError as exc:
        logger.warning("Request to %s (%s) failed: %s", name, url, exc)
        status = None
        final_url = None

    state, note = classify(status, url, final_url)
    return {"name": name, "url": url, "state": state, "note": note}


async def check_all(
    items: list[tuple[str, str]], *, client: httpx.AsyncClient | None = None
) -> list[dict[str, str]]:
    """Check every ``(name, url)`` pair, returning a list of result dicts.

    If ``client`` is None a new :class:`httpx.AsyncClient` is created and closed;
    injecting a client is what makes this testable with :class:`httpx.MockTransport`.
    """
    owns_client = client is None
    if client is None:
        client = httpx.AsyncClient(headers={"User-Agent": USER_AGENT})

    try:
        results: list[dict[str, str]] = []
        for name, url in items:
            results.append(await check_one(client, name, url))
        return results
    finally:
        if owns_client:
            await client.aclose()


async def main() -> int:
    """Run the checker against ``data/brokers.yaml`` and return an exit code.

    Returns 1 if any broker is in the ``drift`` state, else 0. Unreachable URLs are
    warnings (transient network blips, bot blocking) and do not fail the run.
    """
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    items = load_broker_urls(DEFAULT_YAML_PATH)
    if not items:
        print(f"No broker opt-out URLs found in {DEFAULT_YAML_PATH}")
        return 0

    results = await check_all(items)

    drift = 0
    unreachable = 0
    for result in sorted(results, key=lambda r: (r["state"], r["name"])):
        state = result["state"]
        print(f"{state.upper():12} {result['name']:24} {result['url']} — {result['note']}")
        if state == "drift":
            drift += 1
        elif state == "unreachable":
            unreachable += 1

    ok = len(results) - drift - unreachable
    print(f"\nSummary: {len(results)} checked — {ok} ok, {drift} drift, {unreachable} unreachable")

    if unreachable:
        logger.warning("%d broker URL(s) unreachable (not a hard failure)", unreachable)

    return 1 if drift else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
