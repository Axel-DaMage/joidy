"""add is_system + system_key to personal_streaks, seed daily_ritual (#1815)

Revision ID: j1k2l3m4n5o6
Revises: d418080a1b2c
Create Date: 2026-12-16 00:00:00.000000

The Daily Ritual gets one permanent system streak: undeletable, locked
controls, whose counter resets when a ritual day passes without completion.
The streak is identified by ``system_key='daily_ritual'`` so ritual code can
locate it without hardcoding an auto-increment id.

The seed INSERT is idempotent (``WHERE NOT EXISTS``): it runs cleanly on a
fresh database, on an existing one, and survives being executed twice — the
acceptance criterion for the migration is exactly one ``daily_ritual`` row.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "j1k2l3m4n5o6"
down_revision: str | None = "d418080a1b2c"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Exported so tests can replay the seed statement and assert idempotency.
_SEED_SQL = """
INSERT INTO personal_streaks (
    name, emoji, icon, description, color, theme, category,
    start_date, frequency, frequency_days, snowball_mode,
    is_archived, "offset", best_streak, total_checkins,
    freeze_count, freeze_used, is_system, system_key, created_at
)
SELECT
    'Ritual Diario', '🌅', '',
    'Racha permanente del ritual diario. Se reinicia si un día ritual termina sin completarse.',
    '#f59e0b', 'glow', 'habito',
    CURRENT_DATE, 'daily', 1, FALSE,
    FALSE, 0, 0, 0,
    0, 0, TRUE, 'daily_ritual', CURRENT_TIMESTAMP
WHERE NOT EXISTS (
    SELECT 1 FROM personal_streaks WHERE system_key = 'daily_ritual'
)
"""


def upgrade() -> None:
    # sa.false() renders 'false'/'0' per dialect (sqlite-safe, unlike
    # sa.text("false")); existing rows get is_system=false.
    op.add_column(
        "personal_streaks",
        sa.Column("is_system", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column("personal_streaks", sa.Column("system_key", sa.String(), nullable=True))
    # Unique index (not a UNIQUE constraint): PostgreSQL treats NULLs as
    # distinct, so user streaks keep system_key=NULL without conflicts, and
    # CREATE UNIQUE INDEX works identically on SQLite for the test suite.
    op.create_index(
        "uq_personal_streaks_system_key",
        "personal_streaks",
        ["system_key"],
        unique=True,
    )
    op.execute(sa.text(_SEED_SQL))


def downgrade() -> None:
    op.execute(sa.text("DELETE FROM personal_streaks WHERE system_key = 'daily_ritual'"))
    op.drop_index("uq_personal_streaks_system_key", table_name="personal_streaks")
    op.drop_column("personal_streaks", "system_key")
    op.drop_column("personal_streaks", "is_system")
