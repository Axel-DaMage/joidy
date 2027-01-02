# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later

"""add device_pairings table + refresh_tokens.device_name (#2741)

Revision ID: b3c4d5e6f7a8
Revises: a8b9c0d1e2f3
Create Date: 2026-01-01 00:00:00.000000

Device pairing for mobile-app onboarding: ``device_pairings`` records every
minted one-time code (pending → redeemed/expired) as the audit trail —
``device_name``/``redeemed_at``/``refresh_family_id`` fill in on redeem and
rows are kept afterwards since the telegram_events audit channel was removed
with #2739. ``refresh_tokens.device_name`` labels the redeemed session's
family so ``GET /auth/sessions`` can show which device it belongs to;
nullable so existing families stay valid. ``user_id`` follows the tenancy
convention (#2593): plain Integer column, no FK.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b3c4d5e6f7a8"
down_revision: str | None = "a8b9c0d1e2f3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "device_pairings",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("code", sa.String(length=16), nullable=False),
        sa.Column("device_name", sa.String(length=200), nullable=True),
        sa.Column("refresh_family_id", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("redeemed_at", sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_device_pairings_id", "device_pairings", ["id"])
    op.create_index("ix_device_pairings_user_id", "device_pairings", ["user_id"])
    # Unique index matches the model's ``unique=True, index=True`` column.
    op.create_index("ix_device_pairings_code", "device_pairings", ["code"], unique=True)
    op.create_index("ix_device_pairings_expires_at", "device_pairings", ["expires_at"])

    op.add_column("refresh_tokens", sa.Column("device_name", sa.String(length=200), nullable=True))


def downgrade() -> None:
    op.drop_column("refresh_tokens", "device_name")

    op.drop_index("ix_device_pairings_expires_at", table_name="device_pairings")
    op.drop_index("ix_device_pairings_code", table_name="device_pairings")
    op.drop_index("ix_device_pairings_user_id", table_name="device_pairings")
    op.drop_index("ix_device_pairings_id", table_name="device_pairings")
    op.drop_table("device_pairings")
