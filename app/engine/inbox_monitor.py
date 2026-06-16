"""IMAP inbox monitor: detect confirmation emails, click opt-out links."""

from __future__ import annotations

import asyncio
import logging
import re
from email import message_from_bytes
from email.message import Message
from email.utils import parseaddr
from typing import TYPE_CHECKING, Any
from urllib.parse import urlparse

if TYPE_CHECKING:
    from app.config import Config

HttpsUrlPattern = re.compile(r"https://[^\s<>\"']+")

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
# MIME parsing utilities (4.1c)
# ---------------------------------------------------------------------------


def _extract_sender_domain(message: Message) -> str | None:
    """Extract the domain from the ``From`` header of an email ``Message``.

    Handles raw addresses (``privacy@spokeo.com``) and display-name
    formats (``"Spokeo Privacy" <privacy@spokeo.com>``).
    """
    from_header = message["From"]
    if not from_header:
        return None
    _name, addr = parseaddr(from_header)
    if not addr:
        return None
    return _extract_domain_from_email(addr)


def _extract_plain_body(message: Message) -> str:
    """Extract the plain-text body from a parsed MIME message.

    Handles:
    - ``multipart/alternative``: walks parts, prefers ``text/plain``
    - ``text/plain`` with base64 or quoted-printable encoding: uses
      ``get_payload(decode=True)`` which the stdlib handles automatically.
    - Fallback charset: ``utf-8`` when no charset declared.
    """
    if message.is_multipart():
        for part in message.walk():
            if part.get_content_type() == "text/plain":
                payload = part.get_payload(decode=True)
                if not payload:
                    continue
                if isinstance(payload, bytes):
                    charset = part.get_content_charset() or "utf-8"
                    return payload.decode(charset, errors="replace")
        return ""
    else:
        payload = message.get_payload(decode=True)
        if not payload:
            return ""
        if isinstance(payload, bytes):
            charset = message.get_content_charset() or "utf-8"
            return payload.decode(charset, errors="replace")
        return ""


def _find_confirmation_link(body: str) -> str | None:
    """Return the first ``https://`` URL found in *body*, or ``None``."""
    match = HttpsUrlPattern.search(body)
    return match.group(0) if match else None


# ---------------------------------------------------------------------------
# Core monitor (4.1c)
# ---------------------------------------------------------------------------


class _IMAPFatalError(Exception):
    """Raised when IMAP connection cannot be established (auth/config failure)."""


async def _connect_imap(host: str, port: int, user: str, password: str) -> Any:
    """Connect to IMAP server via aioimaplib.

    Returns the authenticated ``IMAP4_SSL`` client.

    Raises:
        ValueError: If *host* or *user* is empty.
        _IMAPFatalError: On authentication failure (fatal).
    """
    import aioimaplib

    if not host:
        raise ValueError("IMAP host is required")
    if not user:
        raise ValueError("IMAP user is required")

    imap = aioimaplib.IMAP4_SSL(host, port)
    await imap.wait_hello_from_server()
    response = await imap.login(user, password)
    if response.result != "OK":
        raise _IMAPFatalError(f"IMAP login failed: {response.result} {response.lines}")
    logger.info("Connected to IMAP %s:%d as %s", host, port, user)
    return imap


async def _process_unseen_message(
    imap: Any,
    msg_id: str,
    message: Message,
    brokers: list[dict[str, Any]],
    db: Any,
    *,
    dry_run: bool = False,
) -> bool:
    """Parse one unseen message, match broker, queue confirmation link.

    Returns ``True`` if the message was matched and queued (or would be in
    dry-run mode), ``False`` if skipped.
    Inserts into ``confirmation_queue`` with ``submission_id=None``
    (resolved in Bead 4.2). Marks message as SEEN in all cases.
    """
    sender_domain = _extract_sender_domain(message)
    if not sender_domain:
        logger.debug("Skipping message %s: no sender domain", msg_id)
        await imap.store(msg_id, "+FLAGS", "\\Seen")
        return False

    matched = _match_brokers_by_domain(sender_domain, brokers)
    if not matched:
        logger.debug("Skipping message %s: domain %s not matched", msg_id, sender_domain)
        await imap.store(msg_id, "+FLAGS", "\\Seen")
        return False

    body = _extract_plain_body(message)
    if not body:
        logger.debug("Skipping message %s: no plain-text body", msg_id)
        await imap.store(msg_id, "+FLAGS", "\\Seen")
        return False

    link = _find_confirmation_link(body)
    if not link:
        logger.debug("Skipping message %s: no https:// link in body", msg_id)
        await imap.store(msg_id, "+FLAGS", "\\Seen")
        return False

    subject = message["Subject"] or ""
    from_addr = message["From"] or ""

    if dry_run:
        logger.info(
            "DRY RUN — would queue confirmation: broker_domain=%s link=%s subject=%s from=%s",
            sender_domain,
            link,
            subject,
            from_addr,
        )
        await imap.store(msg_id, "+FLAGS", "\\Seen")
        return True

    from app.db import insert_confirmation  # late import avoids circular deps

    await insert_confirmation(
        db,
        {
            "submission_id": None,  # resolved in Bead 4.2
            "broker_domain": sender_domain,
            "confirmation_link": link,
            "email_subject": subject,
            "email_from": from_addr,
        },
    )
    logger.info(
        "Queued confirmation: broker_domain=%s link=%s",
        sender_domain,
        link,
    )

    await imap.store(msg_id, "+FLAGS", "\\Seen")
    return True


async def _process_unseen_batch(
    imap: Any,
    brokers: list[dict[str, Any]],
    db: Any,
    *,
    dry_run: bool = False,
) -> int:
    """SEARCH UNSEEN, fetch and process each message. Returns count processed."""
    search_resp = await imap.search("UNSEEN")
    if search_resp.result != "OK":
        logger.warning("IMAP SEARCH UNSEEN failed: %s", search_resp.lines)
        return 0

    raw_ids = search_resp.lines[0]
    if not raw_ids:
        return 0

    msg_ids = [mid.decode() for mid in raw_ids.split()]
    logger.info("Found %d unseen message(s)", len(msg_ids))

    count = 0
    for msg_id in msg_ids:
        try:
            fetch_resp = await imap.fetch(msg_id, "(RFC822)")
            if fetch_resp.result != "OK":
                logger.warning("FETCH %s failed: %s", msg_id, fetch_resp.lines)
                continue

            # Reassemble raw RFC822 bytes from IMAP response lines
            # Lines: [prefix, raw_body, b")"]
            raw_parts: list[bytes] = []
            for line in fetch_resp.lines:
                if isinstance(line, bytes) and line.startswith(b"*"):
                    # Skip the prefix line (FETCH metadata)
                    after_brace = line.find(b"}")
                    if after_brace != -1:
                        raw_parts.append(line[after_brace + 1 :])
                    continue
                if isinstance(line, bytes):
                    raw_parts.append(line)

            raw = b"".join(raw_parts)
            # Strip trailing ")" from IMAP protocol framing
            raw = raw.rstrip(b")").rstrip(b"\r\n")

            message = message_from_bytes(raw)
            processed = await _process_unseen_message(
                imap, msg_id, message, brokers, db, dry_run=dry_run
            )
            if processed:
                count += 1

        except Exception:
            logger.exception("Failed to process message %s", msg_id)
            # Mark as SEEN even on failure to avoid reprocessing
            try:
                await imap.store(msg_id, "+FLAGS", "\\Seen")
            except Exception:
                logger.exception("Failed to mark message %s as SEEN", msg_id)

    return count


async def monitor_inbox(
    config: Config,
    db: Any,
    *,
    stop_event: asyncio.Event | None = None,
    dry_run: bool = False,
) -> None:
    """Monitor the IMAP inbox for opt-out confirmation emails.

    Connects to IMAP using credentials from ``config.email``, polls
    for unseen messages at ``imap_poll_interval_seconds``, parses
    MIME, matches sender domains against known brokers, extracts
    confirmation links, and writes to ``confirmation_queue``.

    Args:
        config: Application config (used for email profile + options).
        db: aiosqlite database connection.
        stop_event: Optional event to signal graceful shutdown.
        dry_run: If True, log matches but don't write to DB.

    Behaviour:
        - On IMAP disconnect: log warning, wait 30s, reconnect.
        - On auth failure: log error, raise (fatal).
        - Poll interval: ``config.email.imap_poll_interval_seconds``.
    """
    from app.db import get_all_brokers  # late import avoids circular deps

    email_cfg = config.email

    imap = None
    while not (stop_event and stop_event.is_set()):
        try:
            # Connect
            imap = await _connect_imap(
                email_cfg.imap_host,
                email_cfg.imap_port,
                email_cfg.imap_user,
                email_cfg.imap_password.get_secret_value(),
            )

            # Select INBOX
            select_resp = await imap.select("INBOX")
            if select_resp.result != "OK":
                logger.error("IMAP SELECT INBOX failed: %s", select_resp.lines)
                raise _IMAPFatalError(f"SELECT INBOX failed: {select_resp.result}")

            # Load broker list once per connection
            brokers = await get_all_brokers(db)

            # Poll loop
            while not (stop_event and stop_event.is_set()):
                try:
                    await _process_unseen_batch(imap, brokers, db, dry_run=dry_run)
                except Exception:
                    logger.exception("Error during poll cycle")
                    # Continue polling — transient errors should not kill the loop

                # Wait for next poll interval, checking stop_event
                interval = email_cfg.imap_poll_interval_seconds
                if stop_event:
                    try:
                        await asyncio.wait_for(stop_event.wait(), timeout=interval)
                        # stop_event was set
                        break
                    except TimeoutError:
                        pass  # timeout = poll interval elapsed, continue
                else:
                    await asyncio.sleep(interval)

        except (ValueError, _IMAPFatalError) as exc:
            logger.error("IMAP connection fatal (auth/config): %s", exc)
            raise

        except Exception:
            logger.exception("IMAP connection lost — retrying in 30s")
            if stop_event:
                try:
                    await asyncio.wait_for(stop_event.wait(), timeout=30)
                    break  # stop_event set during backoff
                except TimeoutError:
                    pass  # backoff elapsed, reconnect
            else:
                await asyncio.sleep(30)

        finally:
            if imap is not None:
                try:
                    await imap.logout()
                except Exception:
                    logger.exception("Error during IMAP logout")
                imap = None

    logger.info("monitor_inbox stopped")


# ---------------------------------------------------------------------------
# Confirmation queue processor (4.2)
# ---------------------------------------------------------------------------


async def _resolve_submission_id(db: Any, broker_domain: str) -> int | None:
    """Match *broker_domain* against the broker table and find the most recent
    pending/sent submission for any matching broker.

    Returns the ``submission_id`` or ``None`` if no match is found.
    """
    from app.db import get_all_brokers  # late import avoids circular deps

    brokers = await get_all_brokers(db)
    matched = _match_brokers_by_domain(broker_domain, brokers)
    if not matched:
        logger.warning("Cannot resolve broker_domain=%s: no matching broker", broker_domain)
        return None

    broker_ids = [b["id"] for b in matched]
    placeholders = ",".join("?" for _ in broker_ids)
    cursor = await db.execute(
        f"SELECT id FROM submissions WHERE broker_id IN ({placeholders}) "
        "AND status IN ('pending','sent') ORDER BY submitted_at DESC LIMIT 1",
        broker_ids,
    )
    row = await cursor.fetchone()
    if row:
        submission_id: int = row[0]
        logger.debug("Resolved broker_domain=%s → submission_id=%d", broker_domain, submission_id)
        return submission_id

    logger.warning(
        "Cannot resolve broker_domain=%s: no pending/sent submission for brokers %s",
        broker_domain,
        broker_ids,
    )
    return None


async def process_confirmation_queue(
    config: Config,
    db: Any,
    *,
    stop_event: asyncio.Event | None = None,
) -> None:
    """Process the confirmation queue: click confirmation links, update submissions.

    Polls every 60 seconds for new pending confirmations.  For each pending item:

    1. Resolves ``None`` submission_id by matching ``broker_domain`` against
       the broker table (skips items that cannot be resolved).
    2. GETs the confirmation link via ``httpx.AsyncClient``
       (30 s timeout, follow redirects).
    3. On 2xx: marks the submission as ``confirmed`` and the confirmation
       as ``processed``.
    4. On non-2xx / timeout / error: increments the retry counter
       (``increment_retry`` auto-sets ``status='exhausted'`` after 3 retries).

    Args:
        config: Application config (unused currently; reserved for future options).
        db: aiosqlite database connection.
        stop_event: Optional event to signal graceful shutdown.
    """
    import httpx

    from app.db import (  # late import avoids circular deps
        get_pending_confirmations,
        increment_retry,
        mark_confirmation_processed,
        update_submission_status,
    )

    while not (stop_event and stop_event.is_set()):
        try:
            pendings = await get_pending_confirmations(db)
            if pendings:
                logger.info("Processing %d pending confirmation(s)", len(pendings))

            async with httpx.AsyncClient(timeout=30, follow_redirects=True) as client:
                for conf in pendings:
                    conf_id: int = conf["id"]
                    submission_id: int | None = conf.get("submission_id")

                    # Resolve null submission_id
                    if submission_id is None:
                        submission_id = await _resolve_submission_id(db, conf["broker_domain"])
                        if submission_id is not None:
                            await db.execute(
                                "UPDATE confirmation_queue SET submission_id = ? WHERE id = ?",
                                (submission_id, conf_id),
                            )
                            await db.commit()
                        else:
                            logger.warning(
                                "Confirmation %d: cannot resolve broker_domain=%s, skipping",
                                conf_id,
                                conf["broker_domain"],
                            )
                            continue

                    # Click the confirmation link
                    link = conf["confirmation_link"]
                    try:
                        response = await client.get(link)
                        if 200 <= response.status_code < 300:
                            await update_submission_status(db, submission_id, "confirmed")
                            await mark_confirmation_processed(db, conf_id, "confirmed")
                            logger.info(
                                "Confirmation %d: link clicked OK (status=%d), "
                                "submission %d confirmed",
                                conf_id,
                                response.status_code,
                                submission_id,
                            )
                        else:
                            await increment_retry(db, conf_id)
                            logger.warning(
                                "Confirmation %d: non-2xx response (status=%d), retried",
                                conf_id,
                                response.status_code,
                            )
                    except httpx.TimeoutException:
                        await increment_retry(db, conf_id)
                        logger.warning("Confirmation %d: request timed out, retried", conf_id)
                    except Exception:
                        await increment_retry(db, conf_id)
                        logger.exception("Confirmation %d: unexpected error, retried", conf_id)

        except Exception:
            logger.exception("Error in confirmation queue processing cycle")

        # Wait 60 s for next poll, checking stop_event
        if stop_event:
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=60)
                break
            except TimeoutError:
                pass
        else:
            await asyncio.sleep(60)

    logger.info("process_confirmation_queue stopped")


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":  # pragma: no cover
    import argparse

    import aiosqlite

    async def _cli() -> None:
        parser = argparse.ArgumentParser(
            description="IMAP inbox monitor and confirmation queue processor."
        )
        parser.add_argument(
            "--dry-run", action="store_true", help="Preview matches without writing to DB."
        )
        parser.add_argument(
            "--interval",
            type=int,
            default=None,
            help="Override poll interval in seconds.",
        )
        parser.add_argument(
            "--once",
            action="store_true",
            help="Run one poll cycle and exit (do not loop).",
        )
        parser.add_argument(
            "--process-queue",
            action="store_true",
            help="Process the confirmation queue instead of monitoring the inbox.",
        )
        args = parser.parse_args()

        from app.config import get_config_path, get_database_path, load_config
        from app.db import init_db

        config = load_config(get_config_path())
        if args.dry_run:
            config.options.dry_run = True
        if args.interval is not None:
            config.email.imap_poll_interval_seconds = args.interval

        async with aiosqlite.connect(get_database_path()) as db:
            await init_db(db)

            if args.process_queue:
                if args.once:
                    await process_confirmation_queue(config, db)
                    # Runs one cycle — but process_confirmation_queue loops internally.
                    # For --once we need a single cycle, so we use a stop_event:
                    stop = asyncio.Event()
                    task = asyncio.create_task(
                        process_confirmation_queue(config, db, stop_event=stop)
                    )
                    await asyncio.sleep(0.5)
                    stop.set()
                    await task
                else:
                    await process_confirmation_queue(config, db)
            elif args.once:
                # Single poll — connect, process, exit
                email_cfg = config.email
                from app.db import get_all_brokers

                imap = await _connect_imap(
                    email_cfg.imap_host,
                    email_cfg.imap_port,
                    email_cfg.imap_user,
                    email_cfg.imap_password.get_secret_value(),
                )
                try:
                    await imap.select("INBOX")
                    brokers = await get_all_brokers(db)
                    count = await _process_unseen_batch(
                        imap, brokers, db, dry_run=config.options.dry_run
                    )
                    print(f"Processed {count} unseen message(s)")
                finally:
                    await imap.logout()
            else:
                await monitor_inbox(config, db, dry_run=config.options.dry_run)

    asyncio.run(_cli())
