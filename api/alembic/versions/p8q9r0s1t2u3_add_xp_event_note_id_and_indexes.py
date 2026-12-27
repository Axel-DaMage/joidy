"""add note_id column and hot-path indexes to xp_events (#2016)

Revision ID: p8q9r0s1t2u3
Revises: n4o5p6q7r8s9
Create Date: 2026-12-27 00:00:00.000000

Issue #2016 — ``xp_events`` hot-path scans:
- Adds a nullable, non-FK ``note_id`` column backfilled from ``metadata_json``
  plus a partial index ``ix_xp_events_note_id`` (``WHERE note_id IS NOT NULL``)
  so note deletion XP reversal and freeze revocation avoid ``metadata_json LIKE``
  sequential scans.
- Adds composite index ``ix_xp_events_type_created_at`` on
  ``(event_type, created_at)`` so ``write_daily`` and within-day diminishing
  returns queries use an index range scan instead of scanning all events.
"""

import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "p8q9r0s1t2u3"
down_revision: str | None = "n4o5p6q7r8s9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_BACKFILL_BATCH_SIZE = 1000


def _extract_note_id(metadata_json: str | None) -> int | None:
    if not metadata_json:
        return None
    try:
        parsed = json.loads(metadata_json)
    except (TypeError, ValueError):
        return None
    if not isinstance(parsed, dict):
        return None
    value = parsed.get("note_id")
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return None


def upgrade() -> None:
    op.add_column("xp_events", sa.Column("note_id", sa.Integer(), nullable=True))

    conn = op.get_bind()
    rows = conn.execute(
        sa.text("SELECT id, metadata_json FROM xp_events WHERE metadata_json LIKE '%\"note_id\":%'")
    ).fetchall()
    updates: list[dict[str, int]] = []
    update_stmt = sa.text("UPDATE xp_events SET note_id = :note_id WHERE id = :id")
    for row_id, metadata_json in rows:
        note_id = _extract_note_id(metadata_json)
        if note_id is not None:
            updates.append({"id": row_id, "note_id": note_id})
            if len(updates) >= _BACKFILL_BATCH_SIZE:
                conn.execute(update_stmt, updates)
                updates.clear()
    if updates:
        conn.execute(update_stmt, updates)

    op.create_index(
        "ix_xp_events_note_id",
        "xp_events",
        ["note_id"],
        unique=False,
        postgresql_where=sa.text("note_id IS NOT NULL"),
        sqlite_where=sa.text("note_id IS NOT NULL"),
    )
    op.create_index(
        "ix_xp_events_type_created_at",
        "xp_events",
        ["event_type", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_xp_events_type_created_at", table_name="xp_events")
    op.drop_index("ix_xp_events_note_id", table_name="xp_events")
    op.drop_column("xp_events", "note_id")
