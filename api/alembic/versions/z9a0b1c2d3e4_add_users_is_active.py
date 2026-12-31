# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later

"""add users.is_active (#2587)

Revision ID: z9a0b1c2d3e4
Revises: y8z9a0b1c2d3
Create Date: 2026-12-30 00:00:00.000000

Multi-user epic #2554, phase 1: the admin kill switch. ``PATCH /users/{id}``
and the "cannot deactivate the last admin" guard need a persisted active
flag; existing rows (including the seeded bootstrap admin) default to
active, so the upgrade is a pure additive change with zero data loss.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "z9a0b1c2d3e4"
down_revision: str | None = "y8z9a0b1c2d3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("is_active", sa.Boolean(), server_default=sa.true(), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("users", "is_active")
