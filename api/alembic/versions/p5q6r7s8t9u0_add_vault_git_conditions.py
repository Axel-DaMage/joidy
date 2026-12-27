"""add conditions column to vault_git_link (#772)

Revision ID: p5q6r7s8t9u0
Revises: p8q9r0s1t2u3
Create Date: 2026-12-30 12:00:00.000000

Stores per-vault automated commit/push/pull trigger conditions as JSON
on ``vault_git_link.conditions`` (nullable: NULL means defaults apply).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "p5q6r7s8t9u0"
down_revision: str | None = "p8q9r0s1t2u3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "vault_git_link",
        sa.Column("conditions", sa.JSON(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("vault_git_link", "conditions")
