"""merge parallel heads from planning/email/calendar branches

Revision ID: h2i3j4k5l6m7
Revises: e4f5a6b7c8d9, f0e1d2c3b4a5, g1h2i3j4k5l6
Create Date: 2026-11-27 00:00:00.000000

Three PRs merged in parallel each created a migration on top of
``e7f8a9b0c1d2``: the gcal event colors chain (``d3e4f5a6b7c8`` →
``e4f5a6b7c8d9``), the multi-account e-mail schema (``f0e1d2c3b4a5``) and
the calendar event-editor fields (``g1h2i3j4k5l6``). The result was three
heads and ``alembic upgrade head`` failing with "Multiple head revisions",
which prevented the API from finishing startup. This merge migration is a
no-op that unifies the heads so ``upgrade head`` resolves again.
"""

from collections.abc import Sequence

# revision identifiers, used by Alembic.
revision: str = "h2i3j4k5l6m7"
down_revision: str | Sequence[str] | None = (
    "e4f5a6b7c8d9",
    "f0e1d2c3b4a5",
    "g1h2i3j4k5l6",
)
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
