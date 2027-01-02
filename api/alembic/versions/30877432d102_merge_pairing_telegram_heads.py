"""merge device pairings and telegram-removal heads

Revision ID: 30877432d102
Revises: b3c4d5e6f7a8, d5e6f7a8b9c0
Create Date: 2027-01-02 00:20:00.000000

#2741 added ``device_pairings`` (+ ``refresh_tokens.device_name``) while #2739
dropped the Telegram tables; both migrations branched from different parents.
This no-op merge migration unifies the two heads so ``alembic upgrade head``
can run again.
"""

from collections.abc import Sequence

# revision identifiers, used by Alembic.
revision: str = "30877432d102"
down_revision: str | Sequence[str] | None = (
    "b3c4d5e6f7a8",
    "d5e6f7a8b9c0",
)
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
