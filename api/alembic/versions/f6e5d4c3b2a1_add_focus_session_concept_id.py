# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later

"""add concept link to focus_sessions (#2720)

Revision ID: f6e5d4c3b2a1
Revises: a8b9c0d1e2f3
Create Date: 2026-01-02 00:00:00.000000

Learning Paths gamification (epic #2713): a focus session may be bound to a
learning-path concept by the study-flow UI. The nullable ``concept_id``
column is the server-verifiable link that lets mastery awards scale with
real study evidence — completed sessions linked to the concept count toward
its evidence tier, and completing a linked session pays the
``concept_study_session`` XP event. ``SET NULL`` mirrors ``note_id``: a
deleted custom concept unlinks sessions instead of blocking the delete.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "f6e5d4c3b2a1"
down_revision: str | None = "a8b9c0d1e2f3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("focus_sessions", sa.Column("concept_id", sa.Integer(), nullable=True))
    op.create_foreign_key(
        "fk_focus_sessions_concept_id",
        "focus_sessions",
        "concepts",
        ["concept_id"],
        ["id"],
        ondelete="SET NULL",
    )
    # Evidence lookups filter (user_id, concept_id) and the SET NULL path
    # scans this column on concept deletes — same index discipline as
    # ix_focus_sessions_note_id (#2279).
    op.create_index("ix_focus_sessions_concept_id", "focus_sessions", ["concept_id"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_focus_sessions_concept_id", table_name="focus_sessions")
    op.drop_constraint("fk_focus_sessions_concept_id", "focus_sessions", type_="foreignkey")
    op.drop_column("focus_sessions", "concept_id")
