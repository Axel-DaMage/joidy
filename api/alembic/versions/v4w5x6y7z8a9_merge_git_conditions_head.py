"""merge vault git conditions and google sync queue heads

Revision ID: v4w5x6y7z8a9
Revises: p5q6r7s8t9u0, u3v4w5x6y7z8
Create Date: 2026-12-28 16:10:00.000000

#772 added ``vault_git_link.conditions`` while #2091 added the Google sync
queue; both migrations branched from ``t2u3v4w5x6y7``. This no-op merge
migration unifies the two heads so ``alembic upgrade head`` can run again.
"""

from collections.abc import Sequence

# revision identifiers, used by Alembic.
revision: str = "v4w5x6y7z8a9"
down_revision: str | Sequence[str] | None = (
    "p5q6r7s8t9u0",
    "u3v4w5x6y7z8",
)
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
