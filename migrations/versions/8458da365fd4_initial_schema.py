"""initial_schema

Revision ID: 8458da365fd4
Revises:
Create Date: 2026-06-06 16:41:21.975806
"""

from typing import Sequence, Union

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "8458da365fd4"
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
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
            actions TEXT,
            created_at TEXT DEFAULT (datetime('now')),
            updated_at TEXT DEFAULT (datetime('now'))
        );
        """
    )
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS submissions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            broker_id INTEGER NOT NULL REFERENCES brokers(id),
            status TEXT NOT NULL CHECK(status IN ('pending','sent','submitted','confirmed','failed','skipped')),
            error_message TEXT,
            submitted_at TEXT DEFAULT (datetime('now')),
            confirmed_at TEXT,
            run_id INTEGER REFERENCES runs(id)
        );
        """
    )
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS confirmation_queue (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            submission_id INTEGER REFERENCES submissions(id),
            broker_domain TEXT NOT NULL,
            confirmation_link TEXT,
            email_subject TEXT,
            email_from TEXT,
            received_at TEXT DEFAULT (datetime('now')),
            processed INTEGER DEFAULT 0,
            retry_count INTEGER DEFAULT 0,
            status TEXT DEFAULT 'pending' CHECK(status IN ('pending','confirmed','failed','exhausted'))
        );
        """
    )
    op.execute(
        """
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
        """
    )
    op.execute("CREATE INDEX IF NOT EXISTS idx_submissions_broker ON submissions(broker_id);")
    op.execute("CREATE INDEX IF NOT EXISTS idx_submissions_status ON submissions(status);")
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_confirmation_queue_status ON confirmation_queue(status);"
    )
    op.execute("CREATE INDEX IF NOT EXISTS idx_runs_started ON runs(started_at);")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS confirmation_queue;")
    op.execute("DROP TABLE IF EXISTS submissions;")
    op.execute("DROP TABLE IF EXISTS runs;")
    op.execute("DROP TABLE IF EXISTS brokers;")
