"""add FK-cascade and retention indexes

Revision ID: x7y8z9a0b1c2
Revises: w6x7y8z9a0b1
Create Date: 2026-12-30 00:00:00.000000

Schema hygiene bundle (#2279). PostgreSQL never auto-indexes the referencing
side of a foreign key, so every parent delete paid a seq scan:

- ``note_tags.tag_id`` — composite PK ``(note_id, tag_id)`` does not serve
  ``tag_id`` lookups; a tag delete scanned the whole link table.
- ``tag_cooccurrences.tag_b_id`` — same composite-PK blind spot.
- ``tags.parent_id`` — ``SET NULL`` path when a parent tag is deleted.
- ``focus_sessions.note_id`` — ``SET NULL`` path when a note is deleted.

``calendar_tasks.note_id`` is *not* created here: ``g1h2i3j4k5l6`` already
added ``ix_calendar_tasks_note_id`` when it introduced the column; the model
now declares it so ``create_all`` schemas match the migrated one.

Two ``created_at`` indexes support the new event-retention pruning
(``services/event_retention.py``): ``DELETE ... WHERE created_at < cutoff``
cannot use the existing ``(status, created_at)`` / ``(user_id, created_at)``
composites efficiently.
"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "x7y8z9a0b1c2"
down_revision: str | None = "w6x7y8z9a0b1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index("ix_note_tags_tag_id", "note_tags", ["tag_id"], unique=False)
    op.create_index("ix_tag_cooccurrences_tag_b_id", "tag_cooccurrences", ["tag_b_id"], unique=False)
    op.create_index("ix_tags_parent_id", "tags", ["parent_id"], unique=False)
    op.create_index("ix_focus_sessions_note_id", "focus_sessions", ["note_id"], unique=False)
    op.create_index("ix_telegram_events_created_at", "telegram_events", ["created_at"], unique=False)
    op.create_index("ix_usage_events_created_at", "usage_events", ["created_at"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_usage_events_created_at", table_name="usage_events")
    op.drop_index("ix_telegram_events_created_at", table_name="telegram_events")
    op.drop_index("ix_focus_sessions_note_id", table_name="focus_sessions")
    op.drop_index("ix_tags_parent_id", table_name="tags")
    op.drop_index("ix_tag_cooccurrences_tag_b_id", table_name="tag_cooccurrences")
    op.drop_index("ix_note_tags_tag_id", table_name="note_tags")
