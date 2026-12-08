"""add daily_sessions table for the once-per-day ritual

Revision ID: d418080a1b2c
Revises: i3j4k5l6m7n8
Create Date: 2026-12-01 12:00:00.000000

Daily Startup ("Arranque") foundation (#1808, epic #1807): one row per
user-local ritual day, unique on (user_id, day) so two devices racing the
lazy creation can never produce two sessions for the same day. ``day`` is
the ritual day — it rolls over at the configurable local hour
``ritual_day_cutoff_hour`` (default 04:00), not at midnight, so work past
midnight stays inside the session it started in.

Columns follow the issue contract: ``startup_status``
(pending|in_progress|completed|skipped), ``startup_step`` resume pointer,
the three lifecycle timestamps, ``closed_at``/``close_mode`` (manual|auto)
for the on-demand/lazy close (#1813), ``plan_json`` (primary/secondary
goal ids + light tasks, plus carry-over/drop recorded at close) and
``retro_line`` for the one-line retrospective.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d418080a1b2c"
down_revision: str | None = "i3j4k5l6m7n8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "daily_sessions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("startup_status", sa.String(length=16), nullable=False),
        sa.Column("startup_step", sa.String(length=64), nullable=True),
        sa.Column("startup_started_at", sa.DateTime(), nullable=True),
        sa.Column("startup_completed_at", sa.DateTime(), nullable=True),
        sa.Column("skipped_at", sa.DateTime(), nullable=True),
        sa.Column("closed_at", sa.DateTime(), nullable=True),
        sa.Column("close_mode", sa.String(length=8), nullable=True),
        sa.Column("plan_json", sa.JSON(), nullable=True),
        sa.Column("retro_line", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "day", name="uq_daily_session_user_day"),
    )
    op.create_index(op.f("ix_daily_sessions_id"), "daily_sessions", ["id"], unique=False)
    op.create_index(op.f("ix_daily_sessions_user_id"), "daily_sessions", ["user_id"], unique=False)
    op.create_index("ix_daily_sessions_day", "daily_sessions", ["day"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_daily_sessions_day", table_name="daily_sessions")
    op.drop_index(op.f("ix_daily_sessions_user_id"), table_name="daily_sessions")
    op.drop_index(op.f("ix_daily_sessions_id"), table_name="daily_sessions")
    op.drop_table("daily_sessions")
