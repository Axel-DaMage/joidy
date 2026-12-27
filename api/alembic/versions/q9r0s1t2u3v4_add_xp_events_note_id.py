"""add indexed note_id column to xp_events for note-XP reversal

Revision ID: q9r0s1t2u3v4
Revises: p8q9r0s1t2u3
Create Date: 2026-12-31 00:00:00.000000

Issue #2016 — note deletion reconciled XP awards and freeze grants via a
``metadata_json LIKE '%"note_id":%'`` scan that cannot use an index (a
sequential scan per delete, worse on bulk_delete of up to 500 notes). The
indexed ``note_id`` column is populated on insert by a model-level
``before_insert`` hook (``models/gamification.py``) and backfilled here from
``metadata_json`` so historical ledger rows keep reconciling identically.
"""

import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "q9r0s1t2u3v4"
down_revision: str | None = "p8q9r0s1t2u3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("xp_events", sa.Column("note_id", sa.Integer(), nullable=True))
    op.create_index("ix_xp_events_note_id", "xp_events", ["note_id"], unique=False)

    # Backfill: rows written before the column existed carry the attribution
    # only inside ``metadata_json``. Parse them in Python with the same
    # semantics the old LIKE-scan used so deletion reversal keeps reconciling
    # every historical award.
    bind = op.get_bind()
    rows = bind.execute(
        sa.text("SELECT id, metadata_json FROM xp_events WHERE metadata_json LIKE :pattern"),
        {"pattern": '%"note_id":%'},
    ).fetchall()
    for row in rows:
        try:
            metadata = json.loads(row.metadata_json or "{}")
        except (TypeError, ValueError):
            continue
        note_id = metadata.get("note_id") if isinstance(metadata, dict) else None
        if isinstance(note_id, int) and not isinstance(note_id, bool):
            bind.execute(
                sa.text("UPDATE xp_events SET note_id = :note_id WHERE id = :row_id"),
                {"note_id": note_id, "row_id": row.id},
            )


def downgrade() -> None:
    op.drop_index("ix_xp_events_note_id", table_name="xp_events")
    op.drop_column("xp_events", "note_id")
