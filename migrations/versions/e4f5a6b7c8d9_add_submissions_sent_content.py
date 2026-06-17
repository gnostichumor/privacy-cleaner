"""add submissions.sent_content

Revision ID: e4f5a6b7c8d9
Revises: d3e4f5a6b7c8
Create Date: 2026-06-17 13:00:00.000000
"""

from typing import Sequence, Union

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e4f5a6b7c8d9"  # pragma: allowlist secret
down_revision: Union[str, Sequence[str], None] = "d3e4f5a6b7c8"  # pragma: allowlist secret
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Capture the literal content sent (rendered email body / form-field summary)
    # for the proof-of-opt-out audit trail.
    op.execute("ALTER TABLE submissions ADD COLUMN sent_content TEXT;")


def downgrade() -> None:
    op.execute("ALTER TABLE submissions DROP COLUMN sent_content;")
