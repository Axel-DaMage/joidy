# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later

"""user_id on the notes domain: notes, embeddings, links, tags graph, shares (#2591)

Revision ID: z9a1b2c3d4e5
Revises: y8z9a0b1c2d3
Create Date: 2026-12-30 00:00:00.000000

Multi-user tenancy for the notes surface (epic #2554, phase 3). Every table
in the notes domain gains a ``user_id`` owner column; pre-existing rows
belong to the bootstrap admin (``user_id=1``) so single-user installs carry
over with zero data loss — the same convention ``goal_day_checks`` and
``google_calendar_sync`` already use.

``tags.name`` stops being globally unique and becomes composite
``(user_id, name)`` so different accounts can reuse tag names; the join and
graph tables (``note_tags``, ``note_links``, ``tag_cooccurrences``,
``note_embeddings``, ``embedding_failures``, ``note_shares``) denormalize the
owner id so scoped reads and deletes never join back to ``notes``.

The ``user_id`` columns keep ``server_default='1'``: writers outside the ORM
(the ai-service's raw ``INSERT INTO note_embeddings``) then backfill to the
bootstrap owner instead of violating NOT NULL, matching the Python-side
``default=1`` in the models.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "z9a1b2c3d4e5"
down_revision: str | None = "y8z9a0b1c2d3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# (table, indexed). Every owner column is indexed: user-scoped list and
# rebuild queries filter on it, and per-user delete cascades would otherwise
# seq scan the join tables.
_TABLES = (
    "notes",
    "note_embeddings",
    "note_tags",
    "note_links",
    "tag_cooccurrences",
    "embedding_failures",
    "note_shares",
    "tags",
)


def upgrade() -> None:
    for table in _TABLES:
        op.add_column(
            table,
            sa.Column("user_id", sa.Integer(), nullable=False, server_default="1"),
        )
        op.create_index(f"ix_{table}_user_id", table, ["user_id"], unique=False)

    # tags.name was globally unique (tags_name_key); tag names now scope per
    # user so different accounts can reuse the same name (#2591).
    op.drop_constraint("tags_name_key", "tags", type_="unique")
    op.create_unique_constraint("uq_tags_user_name", "tags", ["user_id", "name"])


def downgrade() -> None:
    op.drop_constraint("uq_tags_user_name", "tags", type_="unique")
    op.create_unique_constraint("tags_name_key", "tags", ["name"])

    for table in reversed(_TABLES):
        op.drop_index(f"ix_{table}_user_id", table_name=table)
        op.drop_column(table, "user_id")
