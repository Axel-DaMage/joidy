"""add composite index on xp_events(event_type, created_at) and index on notes(source) (#2019)

Revision ID: p5q6r7s8t9u0
Revises: n4o5p6q7r8s9
Create Date: 2026-12-27 20:15:00.000000

``xp_events`` had only ``created_at`` and a partial ``(event_type, dedup_key)``
unique index, leaving queries filtering by ``event_type`` (or ``event_type`` +
``created_at``) without an index. ``notes.source`` is filtered on every sync
status poll (``source == "obsidian"``).
"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "p5q6r7s8t9u0"
down_revision: str | None = "n4o5p6q7r8s9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index(
        "ix_xp_events_event_type_created_at",
        "xp_events",
        ["event_type", "created_at"],
        unique=False,
    )
    op.create_index("ix_notes_source", "notes", ["source"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_notes_source", table_name="notes")
    op.drop_index("ix_xp_events_event_type_created_at", table_name="xp_events")
