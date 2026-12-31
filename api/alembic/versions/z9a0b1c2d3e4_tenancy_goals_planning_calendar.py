# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later

"""tenant-scope goals / planning_assignments / calendar_tasks (#2592)

Revision ID: z9a0b1c2d3e4
Revises: y8z9a0b1c2d3
Create Date: 2026-12-30 00:00:00.000000

Multi-user epic #2554, phase 3 — data-plane tenancy. Adds ``user_id`` to the
three planning-domain tables that still lacked an owner column:
``goals`` (``goal_day_checks`` was already scoped by #2518),
``planning_assignments`` and ``calendar_tasks``. Existing rows backfill to
the bootstrap admin ``id=1`` seeded by ``y8z9a0b1c2d3`` — the same
convention ``goal_day_checks``/``google_calendar_sync_state`` follow — so
single-user installs keep behaving identically.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "z9a0b1c2d3e4"
down_revision: str | None = "y8z9a0b1c2d3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLES = ("goals", "calendar_tasks", "planning_assignments")


def upgrade() -> None:
    for table in _TABLES:
        op.add_column(
            table,
            sa.Column("user_id", sa.Integer(), nullable=False, server_default=sa.text("1")),
        )
        op.create_index(f"ix_{table}_user_id", table, ["user_id"], unique=False)
        # Explicit backfill: ``server_default`` already stamps existing rows
        # on PostgreSQL ALTER, but the UPDATE keeps the data pass explicit and
        # dialect-portable — every pre-existing row belongs to the bootstrap
        # admin (id=1, seeded by ``y8z9a0b1c2d3``).
        op.execute(sa.text(f"UPDATE {table} SET user_id = 1"))  # noqa: S608 — fixed table names


def downgrade() -> None:
    for table in reversed(_TABLES):
        op.drop_index(f"ix_{table}_user_id", table_name=table)
        op.drop_column(table, "user_id")
