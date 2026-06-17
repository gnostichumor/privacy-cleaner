"""add jobs.run_id

Revision ID: d3e4f5a6b7c8
Revises: c2d3e4f5a6b7
Create Date: 2026-06-17 12:00:00.000000
"""

from typing import Sequence, Union

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d3e4f5a6b7c8"  # pragma: allowlist secret
down_revision: Union[str, Sequence[str], None] = "c2d3e4f5a6b7"  # pragma: allowlist secret
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Link scheduled-run jobs back to their run (NULL for on-demand submits).
    op.execute("ALTER TABLE jobs ADD COLUMN run_id INTEGER REFERENCES runs(id);")


def downgrade() -> None:
    op.execute("ALTER TABLE jobs DROP COLUMN run_id;")
