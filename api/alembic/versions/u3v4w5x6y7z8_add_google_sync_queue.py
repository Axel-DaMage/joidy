"""queue for calendar changes Google has not received

Revision ID: u3v4w5x6y7z8
Revises: t2u3v4w5x6y7
Create Date: 2026-12-28 02:00:00.000000

Issue #2091 — the joidy -> Google mirror was fire-and-forget, so anything
changed while Google was unreachable never got there. Tasks now carry a
pending flag and deleted tasks leave their event id behind until synced.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "u3v4w5x6y7z8"
down_revision: str | None = "t2u3v4w5x6y7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "calendar_tasks",
        sa.Column("google_sync_pending", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.create_index("ix_calendar_tasks_google_sync_pending", "calendar_tasks", ["google_sync_pending"])
    op.create_table(
        "google_event_deletions",
        sa.Column("google_event_id", sa.String(length=255), primary_key=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
    )
    # Recover current and upcoming tasks lost before this queue existed. One day
    # of slack because the user may be behind UTC.
    op.execute(
        sa.text(
            "UPDATE calendar_tasks SET google_sync_pending = true "
            "WHERE google_event_id IS NULL AND source = 'JOIDY' AND date >= CURRENT_DATE - 1 "
            "AND EXISTS (SELECT 1 FROM google_calendar_sync_state)"
        )
    )


def downgrade() -> None:
    op.drop_table("google_event_deletions")
    op.drop_index("ix_calendar_tasks_google_sync_pending", table_name="calendar_tasks")
    op.drop_column("calendar_tasks", "google_sync_pending")
