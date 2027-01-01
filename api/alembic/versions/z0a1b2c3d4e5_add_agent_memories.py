# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later

"""add agent_memories table (#2551)

Revision ID: z0a1b2c3d4e5
Revises: b2c3d4e5f6a7
Create Date: 2026-01-02 00:00:00.000000

Typed, expirable, user-scoped long-term memory for the AI agent. Distilled
facts/preferences/commitments/people live here — distinct from
``note_embeddings``, which is a semantic retrieval index over raw note
content. ``user_id`` keeps the tenancy convention (#2591): Integer column
with ``server_default='1'`` so pre-existing rows belong to the bootstrap
admin.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "z0a1b2c3d4e5"
down_revision: str | None = "b1c2d3e4f5a6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Literal values mirroring models.agent_memory.AgentMemoryKind/Source — kept
# as constants so the migration stays self-contained and immune to future
# model changes.
_MEMORY_KIND_VALUES = ("fact", "preference", "commitment", "person")
_MEMORY_SOURCE_VALUES = ("conversation", "note", "manual")


def upgrade() -> None:
    op.create_table(
        "agent_memories",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), server_default="1", nullable=False),
        sa.Column(
            "kind",
            sa.Enum(*_MEMORY_KIND_VALUES, name="agentmemorykind"),
            nullable=False,
        ),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column(
            "source",
            sa.Enum(*_MEMORY_SOURCE_VALUES, name="agentmemorysource"),
            nullable=False,
        ),
        sa.Column("source_ref", sa.String(length=120), nullable=True),
        sa.Column("source_label", sa.String(length=200), nullable=True),
        sa.Column("expires_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    # No ix_agent_memories_id: a standalone index on the PK duplicates the
    # primary-key index every backend already maintains.
    op.create_index("ix_agent_memories_user_id", "agent_memories", ["user_id"])
    op.create_index("ix_agent_memories_kind", "agent_memories", ["kind"])
    op.create_index("ix_agent_memories_user_kind", "agent_memories", ["user_id", "kind"])
    op.create_index("ix_agent_memories_user_expires", "agent_memories", ["user_id", "expires_at"])
    op.create_index("ix_agent_memories_user_updated", "agent_memories", ["user_id", "updated_at"])


def downgrade() -> None:
    op.drop_index("ix_agent_memories_user_updated", table_name="agent_memories")
    op.drop_index("ix_agent_memories_user_expires", table_name="agent_memories")
    op.drop_index("ix_agent_memories_user_kind", table_name="agent_memories")
    op.drop_index("ix_agent_memories_kind", table_name="agent_memories")
    op.drop_index("ix_agent_memories_user_id", table_name="agent_memories")
    op.drop_table("agent_memories")
    sa.Enum(name="agentmemorykind").drop(op.get_bind(), checkfirst=True)
    sa.Enum(name="agentmemorysource").drop(op.get_bind(), checkfirst=True)
