"""IMAP inbox monitor: detect confirmation emails, click opt-out links."""

from __future__ import annotations

import logging
from typing import Any
from urllib.parse import urlparse

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Domain extraction utilities
# ---------------------------------------------------------------------------


def _extract_domain_from_email(email_addr: str) -> str | None:
    """Extract the domain from an email address.

    ``"consumeradvo@acxiom.com"`` → ``"acxiom.com"``.
    Returns ``None`` if the string doesn't contain ``@``.
    """
    email_addr = email_addr.strip()
    if "@" not in email_addr:
        return None
    local_part, _, domain = email_addr.rpartition("@")
    if not local_part or not domain:
        return None
    return domain.lower()


def _extract_domain_from_url(url: str) -> str | None:
    """Extract the hostname from a URL.

    ``"https://www.spokeo.com/optout"`` → ``"spokeo.com"``.
    Returns ``None`` if the URL is empty or unparseable.
    """
    url = url.strip()
    if not url:
        return None
    parsed = urlparse(url)
    hostname = parsed.hostname
    if not hostname:
        return None
    return hostname.lower()


def _match_brokers_by_domain(
    sender_domain: str, brokers: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Find brokers whose email or opt-out URL domain matches *sender_domain*.

    Matching logic:
    1. Compare against ``broker["email"]`` domain (e.g. ``acxiom.com``)
    2. Compare against ``broker["opt_out_url"]`` hostname (e.g. ``spokeo.com``)

    Returns all matching brokers. An empty list means no match.
    """
    sender = sender_domain.lower().strip()
    if not sender:
        return []

    matches: list[dict[str, Any]] = []
    for broker in brokers:
        email_addr = broker.get("email", "")
        opt_url = broker.get("opt_out_url", "")

        email_domain = _extract_domain_from_email(email_addr)
        url_domain = _extract_domain_from_url(opt_url)

        if email_domain == sender or url_domain == sender:
            matches.append(broker)

    return matches


# ---------------------------------------------------------------------------
# Core monitor (stub — implemented in Bead 4.1c)
# ---------------------------------------------------------------------------


async def monitor_inbox(*args: object, **kwargs: object) -> None:
    """Placeholder — logs intent only."""
    logging.getLogger(__name__).info("inbox_monitor stub — not yet implemented")
