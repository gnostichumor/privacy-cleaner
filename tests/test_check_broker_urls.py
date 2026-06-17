"""Tests for scripts.check_broker_urls — pure logic, no real network."""

from pathlib import Path

import httpx
import pytest

from scripts.check_broker_urls import check_all, classify, load_broker_urls


def test_classify_ok_same_host() -> None:
    state, note = classify(200, "https://example.com/optout", "https://example.com/optout")
    assert state == "ok"
    assert note == "HTTP 200"


def test_classify_drift_http_error() -> None:
    state, note = classify(404, "https://example.com/optout", "https://example.com/optout")
    assert state == "drift"
    assert note == "HTTP 404"


def test_classify_drift_server_error() -> None:
    state, note = classify(503, "https://example.com/optout", "https://example.com/optout")
    assert state == "drift"
    assert note == "HTTP 503"


def test_classify_drift_cross_host_redirect() -> None:
    state, note = classify(200, "https://example.com/optout", "https://other.com/landing")
    assert state == "drift"
    assert note == "redirected to other.com"


def test_classify_ok_same_host_redirect() -> None:
    # Redirect to a different path on the same host is fine.
    state, note = classify(200, "https://example.com/optout", "https://example.com/landing")
    assert state == "ok"


def test_classify_unreachable_status_none() -> None:
    state, note = classify(None, "https://example.com/optout", None)
    assert state == "unreachable"


def test_load_broker_urls_extracts_pairs(tmp_path: Path) -> None:
    yaml_path = tmp_path / "brokers.yaml"
    yaml_path.write_text(
        "brokers:\n"
        "  - name: Acxiom\n"
        "    opt_out_url: https://example.com/acxiom\n"
        "  - name: Epsilon\n"
        "    opt_out_url: null\n"
        "  - name: NoUrlKey\n"
        "  - name: Empty\n"
        "    opt_out_url: ''\n"
        "  - name: LexisNexis\n"
        "    opt_out_url: https://example.com/lexis\n"
    )
    pairs = load_broker_urls(str(yaml_path))
    assert pairs == [
        ("Acxiom", "https://example.com/acxiom"),
        ("LexisNexis", "https://example.com/lexis"),
    ]


@pytest.mark.asyncio
async def test_check_all_with_mock_transport() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/ok":
            return httpx.Response(200, request=request)
        if request.url.path == "/missing":
            return httpx.Response(404, request=request)
        if request.url.path == "/redirect":
            return httpx.Response(
                302, headers={"Location": "https://other.com/landing"}, request=request
            )
        return httpx.Response(200, request=request)

    transport = httpx.MockTransport(handler)
    client = httpx.AsyncClient(transport=transport)
    items = [
        ("OkBroker", "https://example.com/ok"),
        ("MissingBroker", "https://example.com/missing"),
        ("RedirectBroker", "https://example.com/redirect"),
    ]
    try:
        results = await check_all(items, client=client)
    finally:
        await client.aclose()

    by_name = {r["name"]: r for r in results}
    assert by_name["OkBroker"]["state"] == "ok"
    assert by_name["MissingBroker"]["state"] == "drift"
    assert by_name["MissingBroker"]["note"] == "HTTP 404"
    assert by_name["RedirectBroker"]["state"] == "drift"
    assert "other.com" in by_name["RedirectBroker"]["note"]


@pytest.mark.asyncio
async def test_check_all_unreachable_on_http_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("boom", request=request)

    transport = httpx.MockTransport(handler)
    client = httpx.AsyncClient(transport=transport)
    try:
        results = await check_all([("Down", "https://example.com/x")], client=client)
    finally:
        await client.aclose()

    assert results[0]["state"] == "unreachable"
