"""add jobs table

Revision ID: c2d3e4f5a6b7
Revises: b1f2c3d4e5f6
Create Date: 2026-06-16 23:00:00.000000
"""

from typing import Sequence, Union

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c2d3e4f5a6b7"  # pragma: allowlist secret
down_revision: Union[str, Sequence[str], None] = "b1f2c3d4e5f6"  # pragma: allowlist secret
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS jobs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            broker_id INTEGER NOT NULL REFERENCES brokers(id),
            method TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'queued'
                CHECK(status IN ('queued','running','done','failed')),
            created_at TEXT DEFAULT (datetime('now')),
            started_at TEXT,
            finished_at TEXT,
            error_detail TEXT,
            submission_id INTEGER REFERENCES submissions(id)
        );
        """
    )
    op.execute("CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status);")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_jobs_status;")
    op.execute("DROP TABLE IF EXISTS jobs;")
