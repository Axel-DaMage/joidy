"""add failed column to streak_checkins (#1901)

Revision ID: k2l3m4n5o6p7
Revises: j1k2l3m4n5o6
Create Date: 2026-12-22 00:00:00.000000

Manual per-day streak fail/skip: ``POST /personal-streaks/{id}/fail-day``
records an explicit missed day in the existing per-day table. A ``failed``
row is not a check-in — it is excluded from streak math and check-in counts —
but it resolves the day's pending check-in so reminders stop nagging for that
streak+day. Reuses ``streak_checkins`` (unique per streak+day) instead of a
new table so check-in/undo/freeze semantics keep working over one storage.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "k2l3m4n5o6p7"
down_revision: str | None = "j1k2l3m4n5o6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # sa.false() renders 'false'/'0' per dialect (sqlite-safe); existing rows
    # are real check-ins, so failed=false.
    op.add_column(
        "streak_checkins",
        sa.Column("failed", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade() -> None:
    op.drop_column("streak_checkins", "failed")
