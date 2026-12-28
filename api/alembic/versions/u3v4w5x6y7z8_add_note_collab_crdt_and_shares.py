# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later

"""add crdt_state to notes and note_shares table (#771)

Revision ID: u3v4w5x6y7z8
Revises: s1t2u3v4w5x6
Create Date: 2026-12-27 00:00:00.000000

Real-time collaborative editing (#771):
- ``notes.crdt_state`` (BYTEA) persists the binary Yjs CRDT document state so
  documents survive Yjs server restarts.
- ``note_shares`` stores per-note share links and collaborator roles
  (``viewer`` or ``editor``).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "u3v4w5x6y7z8"
down_revision: str | None = "s1t2u3v4w5x6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("notes", sa.Column("crdt_state", sa.LargeBinary(), nullable=True))
    op.create_table(
        "note_shares",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("note_id", sa.Integer(), nullable=False),
        sa.Column("share_token", sa.String(length=64), nullable=False),
        sa.Column("role", sa.String(length=20), nullable=False, server_default="viewer"),
        sa.Column("label", sa.String(length=200), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["note_id"], ["notes.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("share_token"),
    )
    op.create_index(op.f("ix_note_shares_id"), "note_shares", ["id"], unique=False)
    op.create_index(op.f("ix_note_shares_note_id"), "note_shares", ["note_id"], unique=False)
    op.create_index(op.f("ix_note_shares_share_token"), "note_shares", ["share_token"], unique=True)


def downgrade() -> None:
    op.drop_index(op.f("ix_note_shares_share_token"), table_name="note_shares")
    op.drop_index(op.f("ix_note_shares_note_id"), table_name="note_shares")
    op.drop_index(op.f("ix_note_shares_id"), table_name="note_shares")
    op.drop_table("note_shares")
    op.drop_column("notes", "crdt_state")
