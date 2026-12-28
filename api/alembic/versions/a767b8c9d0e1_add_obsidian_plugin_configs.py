# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later

"""add obsidian_plugin_configs table (#767)

Revision ID: a767b8c9d0e1
Revises: t2u3v4w5x6y7
Create Date: 2026-12-27 00:00:00.000000

Persists installed Obsidian plugin manifests and ``data.json`` configs
discovered by the worker's Obsidian Plugin Bridge. ``plugin_id`` is the
unique upsert key; plugins without ``data.json`` store ``{}`` (never NULL).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a767b8c9d0e1"
down_revision: str | None = "t2u3v4w5x6y7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "obsidian_plugin_configs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("plugin_id", sa.String(length=200), nullable=False),
        sa.Column("plugin_name", sa.String(length=255), nullable=False),
        sa.Column("version", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("author", sa.String(length=255), nullable=True),
        sa.Column("config_json", sa.JSON(), nullable=False),
        sa.Column("discovered_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("plugin_id"),
    )
    op.create_index("ix_obsidian_plugin_configs_id", "obsidian_plugin_configs", ["id"], unique=False)
    op.create_index("ix_obsidian_plugin_configs_plugin_id", "obsidian_plugin_configs", ["plugin_id"], unique=True)


def downgrade() -> None:
    op.drop_index("ix_obsidian_plugin_configs_plugin_id", table_name="obsidian_plugin_configs")
    op.drop_index("ix_obsidian_plugin_configs_id", table_name="obsidian_plugin_configs")
    op.drop_table("obsidian_plugin_configs")
