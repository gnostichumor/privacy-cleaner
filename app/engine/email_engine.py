"""SMTP opt-out email sender with Jinja2 templates.

Uses aiosmtplib for async SMTP and jinja2 for template rendering.
"""

from __future__ import annotations

import asyncio
import logging
from email.message import EmailMessage
from typing import Any

import aiosmtplib

from app.config import Config, EmailConfig, ProfileConfig
from app.db import insert_submission
from app.email_templates import TEMPLATES
from app.redaction import redact_error

logger = logging.getLogger(__name__)


async def send_optout_email(
    broker: dict[str, Any],
    profile: ProfileConfig,
    smtp_config: EmailConfig,
    *,
    dry_run: bool = False,
    db: Any = None,
) -> dict[str, Any]:
    """Send an opt-out email to a single data broker.

    Args:
        broker: Broker dict with ``name``, ``email``, and optional
            ``preferred_template`` fields.
        profile: User profile for template variable substitution.
        smtp_config: SMTP connection settings (host, port, credentials).
        dry_run: If True, render the email but do not connect to SMTP.
        db: Optional aiosqlite connection for recording submissions.

    Returns:
        dict with ``broker_id``, ``broker_name``, ``status``, and optional ``error``.

    Raises:
        Re-raises SMTP failures after recording them in the DB.
    """
    broker_id: int | None = broker.get("id")
    broker_name: str = broker["name"]
    broker_email: str = broker.get("email", "")

    # Select template
    template_name: str = broker.get("preferred_template") or smtp_config.default_template
    template = TEMPLATES.get(template_name, TEMPLATES["TEMPLATE_GENERIC"])

    # Render email body
    body: str = template.render(
        first_name=profile.first_name,
        last_name=profile.last_name,
        email=profile.email,
        broker_name=broker_name,
    )

    # Build EmailMessage
    subject = f"Data Deletion Request — {broker_name}"
    message = EmailMessage()
    message["From"] = smtp_config.smtp_user or profile.email
    message["To"] = broker_email
    message["Subject"] = subject
    message.set_content(body)

    if dry_run:
        logger.info("DRY RUN — would send to %s:\n%s", broker_name, body[:200])
        return {"broker_id": broker_id, "broker_name": broker_name, "status": "dry_run"}

    # Send via aiosmtplib
    try:
        async with aiosmtplib.SMTP(
            hostname=smtp_config.smtp_host,
            port=smtp_config.smtp_port,
            username=smtp_config.smtp_user or None,
            password=smtp_config.smtp_password.get_secret_value() or None,
        ) as client:
            errors, response = await client.send_message(message)
            logger.info("Sent to %s: %s", broker_name, response)

            if db is not None:
                await insert_submission(
                    db,
                    {
                        "broker_id": broker_id,
                        "status": "sent",
                        # Evidence: the literal message sent (the user's own data —
                        # this IS the proof; stored locally + auth-gated).
                        "sent_content": f"Subject: {subject}\n\n{body}",
                    },
                )

            return {
                "broker_id": broker_id,
                "broker_name": broker_name,
                "status": "sent",
                "error": None,
            }

    except Exception as exc:
        logger.error("Failed to send to %s: %s", broker_name, exc)

        if db is not None:
            try:
                if broker_id is not None:
                    await insert_submission(
                        db,
                        {
                            "broker_id": broker_id,
                            "status": "failed",
                            "error_message": redact_error(str(exc)),
                        },
                    )
            except Exception as db_exc:
                logger.error("Failed to record submission for %s: %s", broker_name, db_exc)

        raise


async def send_batch(
    config: Config,
    db: Any,
    *,
    method_filter: str = "email",
) -> list[dict[str, Any]]:
    """Send opt-out emails to all eligible email-method brokers.

    Args:
        config: Application config (used for schedule, email, profile, options).
        db: aiosqlite database connection.
        method_filter: Broker method to target (default: ``"email"``).

    Returns:
        List of result dicts, one per broker attempted.
    """
    from app.db import get_eligible_brokers

    brokers = await get_eligible_brokers(db, method_filter, config.schedule.re_lists_after_days)
    brokers = brokers[: config.schedule.batch_size]

    logger.info(
        "Batch: %d eligible %s brokers (batch size %d)",
        len(brokers),
        method_filter,
        config.schedule.batch_size,
    )

    results: list[dict[str, Any]] = []
    delay = config.schedule.inter_request_delay_seconds

    for i, broker in enumerate(brokers):
        logger.info("Sending broker %d/%d: %s", i + 1, len(brokers), broker["name"])

        try:
            result = await send_optout_email(
                broker,
                config.profile,
                config.email,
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

        if i < len(brokers) - 1 and delay > 0:
            await asyncio.sleep(delay)

    sent_count = sum(1 for r in results if r["status"] == "sent")
    failed_count = sum(1 for r in results if r["status"] == "failed")
    logger.info(
        "Batch complete: %d sent, %d failed, %d total", sent_count, failed_count, len(results)
    )

    return results


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import argparse
    import asyncio

    import aiosqlite

    async def _cli() -> None:
        parser = argparse.ArgumentParser(description="Send data broker opt-out emails.")
        parser.add_argument(
            "--dry-run", action="store_true", help="Preview emails without sending."
        )
        parser.add_argument(
            "--broker",
            type=str,
            default=None,
            help="Send to a specific broker by name (case-insensitive partial match).",
        )
        args = parser.parse_args()

        from app.config import get_config_path, get_database_path, load_config
        from app.db import get_all_brokers, init_db

        config = load_config(get_config_path())
        if args.dry_run:
            config.options.dry_run = True

        async with aiosqlite.connect(get_database_path()) as db:
            await init_db(db)

            if args.broker:
                brokers = await get_all_brokers(db)
                broker = next(
                    (b for b in brokers if args.broker.lower() in b["name"].lower()),
                    None,
                )
                if not broker:
                    print(f"Broker '{args.broker}' not found")
                    return
                result = await send_optout_email(
                    broker,
                    config.profile,
                    config.email,
                    dry_run=config.options.dry_run,
                    db=db,
                )
                print(result)
            else:
                results = await send_batch(config, db)
                sent = sum(1 for r in results if r["status"] == "sent")
                dry = sum(1 for r in results if r["status"] == "dry_run")
                failed = sum(1 for r in results if r["status"] == "failed")
                print(f"{sent} sent, {dry} dry-run, {failed} failed out of {len(results)} brokers")

    asyncio.run(_cli())
