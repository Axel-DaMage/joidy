# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later

"""add goal_day_checks table (#2518)

Revision ID: w6x7y8z9a0b1
Revises: c011ab771a01
Create Date: 2026-12-29 00:00:00.000000

Daily goal check-off — a per-goal, per-day "done for today" marker for the
redesigned /today page, mirroring the streak check-in contract. One row per
(goal_id, check_date) acknowledging the goal was handled that day. It is a
daily-acknowledgment layer only: it does not mutate goal progress or state
and awards no XP in v1 (#1828).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "w6x7y8z9a0b1"
down_revision: str | None = "c011ab771a01"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "goal_day_checks",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("goal_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("check_date", sa.Date(), nullable=False),
        sa.Column("checked_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.Column("source", sa.String(length=20), server_default="manual", nullable=False),
        sa.ForeignKeyConstraint(["goal_id"], ["goals.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("goal_id", "check_date", name="uq_goal_day_check_date"),
    )
    op.create_index("ix_goal_day_checks_user_date", "goal_day_checks", ["user_id", "check_date"], unique=False)
    op.create_index("ix_goal_day_checks_goal_id", "goal_day_checks", ["goal_id"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_goal_day_checks_goal_id", table_name="goal_day_checks")
    op.drop_index("ix_goal_day_checks_user_date", table_name="goal_day_checks")
    op.drop_table("goal_day_checks")
