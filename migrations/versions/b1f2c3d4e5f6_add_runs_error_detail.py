"""add runs.error_detail

Revision ID: b1f2c3d4e5f6
Revises: 8458da365fd4
Create Date: 2026-06-16 22:00:00.000000
"""

from typing import Sequence, Union

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b1f2c3d4e5f6"  # pragma: allowlist secret
down_revision: Union[str, Sequence[str], None] = "8458da365fd4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Store a redacted reason on failed runs so the dashboard can surface "why".
    op.execute("ALTER TABLE runs ADD COLUMN error_detail TEXT;")


def downgrade() -> None:
    # SQLite >= 3.35 supports DROP COLUMN (container ships a newer build).
    op.execute("ALTER TABLE runs DROP COLUMN error_detail;")
