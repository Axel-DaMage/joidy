"""add xp_events(event_type, created_at) composite and notes.source indexes

Revision ID: q9r0s1t2u3v4
Revises: p8q9r0s1t2u3
Create Date: 2026-12-31 00:00:00.000000

Issue #2019 — two hot query patterns run unindexed:

* XP-ledger reads filter on ``event_type`` and order/range on ``created_at``
  (dashboards, recaps, dedup checks). The standalone ``created_at`` index
  cannot serve the ``event_type`` filter, so Postgres scans every ledger row
  of a type before it can sort. The composite
  ``(event_type, created_at)`` index covers both.
* ``notes.source`` is filtered by sync/stats queries (``Note.source ==
  "obsidian"`` in ``routers/sync.py``) but had no index, forcing a
  sequential scan over the notes table.
"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "q9r0s1t2u3v4"
down_revision: str | None = "p8q9r0s1t2u3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index(
        "ix_xp_events_type_created",
        "xp_events",
        ["event_type", "created_at"],
        unique=False,
    )
    op.create_index("ix_notes_source", "notes", ["source"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_notes_source", table_name="notes")
    op.drop_index("ix_xp_events_type_created", table_name="xp_events")
