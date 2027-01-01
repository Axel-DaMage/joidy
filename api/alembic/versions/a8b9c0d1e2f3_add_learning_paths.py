# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later

"""add learning paths tables (#2714)

Revision ID: a8b9c0d1e2f3
Revises: fb1c2d3e4f5a
Create Date: 2026-01-01 00:00:00.000000

Bottom-up mastery DAG for the Learning Paths feature (#2713): a shared
read-only concept catalog (``learning_paths`` → ``concepts`` →
``concept_prerequisites`` edges) plus per-user ``concept_progress`` rows
driving the ``locked → available → mastered`` state machine.

``user_id`` follows the tenancy convention (#2593): plain Integer column,
no FK — catalog rows keep ``user_id NULL`` (shared seeds) while progress
and future user-authored content carry the owner id. ``concepts`` gets a
composite ``(path_id, slug)`` uniqueness so seeds and custom paths can
reuse slugs across paths; ``concept_progress`` is unique per
``(user_id, concept_id)``.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a8b9c0d1e2f3"
down_revision: str | None = "fb1c2d3e4f5a"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "learning_paths",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("slug", sa.String(length=100), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("domain", sa.String(length=100), nullable=True),
        sa.Column("icon", sa.String(length=50), nullable=True),
        sa.Column("sort_order", sa.Integer(), server_default="0", nullable=False),
        sa.Column("is_system", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("slug", name="uq_learning_paths_slug"),
    )
    op.create_index("ix_learning_paths_id", "learning_paths", ["id"])
    op.create_index("ix_learning_paths_slug", "learning_paths", ["slug"])
    op.create_index("ix_learning_paths_domain", "learning_paths", ["domain"])
    op.create_index("ix_learning_paths_user_id", "learning_paths", ["user_id"])

    op.create_table(
        "concepts",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("path_id", sa.Integer(), nullable=False),
        sa.Column("slug", sa.String(length=150), nullable=False),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("study_items", sa.JSON(), nullable=True),
        sa.Column("sort_order", sa.Integer(), server_default="0", nullable=False),
        sa.Column("is_system", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["path_id"], ["learning_paths.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("path_id", "slug", name="uq_concepts_path_slug"),
    )
    op.create_index("ix_concepts_id", "concepts", ["id"])
    op.create_index("ix_concepts_path_id", "concepts", ["path_id"])
    op.create_index("ix_concepts_user_id", "concepts", ["user_id"])

    op.create_table(
        "concept_prerequisites",
        sa.Column("concept_id", sa.Integer(), nullable=False),
        sa.Column("prerequisite_id", sa.Integer(), nullable=False),
        sa.CheckConstraint("concept_id != prerequisite_id", name="ck_concept_prereq_not_self"),
        sa.ForeignKeyConstraint(["concept_id"], ["concepts.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["prerequisite_id"], ["concepts.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("concept_id", "prerequisite_id"),
    )
    op.create_index("ix_concept_prerequisites_prerequisite", "concept_prerequisites", ["prerequisite_id"])

    op.create_table(
        "concept_progress",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("concept_id", sa.Integer(), nullable=False),
        sa.Column("state", sa.String(length=20), server_default="locked", nullable=False),
        sa.Column("note_path", sa.String(length=500), nullable=True),
        sa.Column("done_items", sa.JSON(), nullable=True),
        sa.Column("mastered_at", sa.DateTime(), nullable=True),
        sa.Column("reset_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["concept_id"], ["concepts.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "concept_id", name="uq_concept_progress_user_concept"),
    )
    op.create_index("ix_concept_progress_id", "concept_progress", ["id"])
    op.create_index("ix_concept_progress_user_state", "concept_progress", ["user_id", "state"])


def downgrade() -> None:
    op.drop_index("ix_concept_progress_user_state", table_name="concept_progress")
    op.drop_index("ix_concept_progress_id", table_name="concept_progress")
    op.drop_table("concept_progress")

    op.drop_index("ix_concept_prerequisites_prerequisite", table_name="concept_prerequisites")
    op.drop_table("concept_prerequisites")

    op.drop_index("ix_concepts_user_id", table_name="concepts")
    op.drop_index("ix_concepts_path_id", table_name="concepts")
    op.drop_index("ix_concepts_id", table_name="concepts")
    op.drop_table("concepts")

    op.drop_index("ix_learning_paths_user_id", table_name="learning_paths")
    op.drop_index("ix_learning_paths_domain", table_name="learning_paths")
    op.drop_index("ix_learning_paths_slug", table_name="learning_paths")
    op.drop_index("ix_learning_paths_id", table_name="learning_paths")
    op.drop_table("learning_paths")
