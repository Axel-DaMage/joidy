"""unique partial index on telegram_events.update_id

Revision ID: s1t2u3v4w5x6
Revises: r0s1t2u3v4w5
Create Date: 2026-12-27 12:00:00.000000

Issue #2139 — check-then-insert unique races. ``handle_update`` used to
read-then-log under a merely-indexed ``update_id``, so parallel webhook
deliveries/retries both passed the dedup check and re-ran commands
(duplicate notes/XP). The service now claims the update by inserting the
'received' row BEFORE doing any work; this partial unique index is the
backstop that makes the claim exactly-once. Rows with status='ignored'
are exempt so a deduplicated delivery can still be logged for auditing;
NULL update_ids are never deduplicated.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "s1t2u3v4w5x6"
down_revision: str | None = "r0s1t2u3v4w5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Dedupe pre-existing rows first: keep the earliest non-'ignored' row
    # per update_id (the original delivery), drop later non-'ignored'
    # duplicates — otherwise CREATE UNIQUE INDEX would fail.
    op.execute(
        sa.text(
            """
            DELETE FROM telegram_events a
            USING telegram_events b
            WHERE a.update_id IS NOT NULL
              AND a.update_id = b.update_id
              AND a.status <> 'ignored'
              AND b.status <> 'ignored'
              AND a.id > b.id
            """
        )
    )
    # The plain index is subsumed by the unique one (same leftmost column).
    op.drop_index("ix_telegram_events_update_id", table_name="telegram_events")
    op.create_index(
        "uq_telegram_events_update_id",
        "telegram_events",
        ["update_id"],
        unique=True,
        postgresql_where=sa.text("status <> 'ignored'"),
    )


def downgrade() -> None:
    op.drop_index("uq_telegram_events_update_id", table_name="telegram_events")
    op.create_index(
        op.f("ix_telegram_events_update_id"),
        "telegram_events",
        ["update_id"],
        unique=False,
    )
