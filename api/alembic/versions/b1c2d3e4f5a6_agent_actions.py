# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later

"""add agent_actions table (#2552)

Revision ID: b1c2d3e4f5a6
Revises: y8z9a0b1c2d3
Create Date: 2026-12-30 00:00:00.000000

Agent write actions: every write tool invoked by the ai-service agent loop
creates a row here — pending confirmation ticket + audit record in one.
Read tools never write rows; the in-loop audit (args digest, status,
duration) already covers them.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b1c2d3e4f5a6"
down_revision: str | None = "y8z9a0b1c2d3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "agent_actions",
        sa.Column("id", sa.Integer(), nullable=False),
        # Owner of the action — backfills to the bootstrap admin (1) like the
        # other single-user tables so existing rows stay valid (#2552).
        sa.Column("user_id", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("tool", sa.String(length=64), nullable=False),
        sa.Column("arguments", sa.JSON(), nullable=True),
        sa.Column("args_digest", sa.String(length=32), nullable=True),
        sa.Column("preview", sa.JSON(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("auto_confirmed", sa.Boolean(), nullable=False),
        sa.Column("result_summary", sa.Text(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("actor", sa.String(length=64), nullable=False),
        sa.Column("request_id", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.Column("resolved_at", sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_agent_actions_user_status_created", "agent_actions", ["user_id", "status", "created_at"])
    op.create_index(
        "ix_agent_actions_user_tool_digest_pending",
        "agent_actions",
        ["user_id", "tool", "args_digest", "status"],
    )
    op.create_index("ix_agent_actions_id", "agent_actions", ["id"])


def downgrade() -> None:
    op.drop_index("ix_agent_actions_id", table_name="agent_actions")
    op.drop_index("ix_agent_actions_user_tool_digest_pending", table_name="agent_actions")
    op.drop_index("ix_agent_actions_user_status_created", table_name="agent_actions")
    op.drop_table("agent_actions")
