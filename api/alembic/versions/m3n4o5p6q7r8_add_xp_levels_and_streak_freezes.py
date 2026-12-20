"""add level + streak freeze counters to user_stats (#1828)

Revision ID: m3n4o5p6q7r8
Revises: k2l3m4n5o6p7
Create Date: 2026-12-28 00:00:00.000000

XP economy rework: ``user_stats`` gains ``level`` (geometric 1–100 level
derived from ``total_xp``, backfilled below) and the global streak-freeze
counters ``streak_freezes`` / ``streak_freezes_earned`` /
``streak_freezes_used``. The curve constants are duplicated inline on
purpose — a migration must stay correct even if the application module
(``services.xp_curve``) changes later.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "m3n4o5p6q7r8"
down_revision: str | None = "k2l3m4n5o6p7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Mirror of services.xp_curve defaults at migration time (#1828). Keep in
# sync on purpose: the backfill must reproduce the *deployed* curve, not
# whatever the module happens to say in a later version.
_CURVE_BASE_XP = 2.5
_CURVE_GROWTH = 2**0.1
_MAX_LEVEL = 100


def _level_for_xp(total_xp: int) -> int:
    """Largest level whose cumulative geometric cost is <= total_xp."""
    level = 1
    while level < _MAX_LEVEL:
        cost = _CURVE_BASE_XP * (_CURVE_GROWTH**level - 1.0) / (_CURVE_GROWTH - 1.0)
        if cost > total_xp:
            break
        level += 1
    return level


def upgrade() -> None:
    op.add_column("user_stats", sa.Column("level", sa.Integer(), nullable=False, server_default="1"))
    op.add_column("user_stats", sa.Column("streak_freezes", sa.Integer(), nullable=False, server_default="0"))
    op.add_column(
        "user_stats",
        sa.Column("streak_freezes_earned", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "user_stats",
        sa.Column("streak_freezes_used", sa.Integer(), nullable=False, server_default="0"),
    )

    # Backfill the level from the XP the user already earned (the table is a
    # singleton, but iterate defensively).
    conn = op.get_bind()
    for row_id, total_xp in conn.execute(sa.text("SELECT id, total_xp FROM user_stats")):
        conn.execute(
            sa.text("UPDATE user_stats SET level = :level WHERE id = :id"),
            {"level": _level_for_xp(total_xp or 0), "id": row_id},
        )


def downgrade() -> None:
    op.drop_column("user_stats", "streak_freezes_used")
    op.drop_column("user_stats", "streak_freezes_earned")
    op.drop_column("user_stats", "streak_freezes")
    op.drop_column("user_stats", "level")
