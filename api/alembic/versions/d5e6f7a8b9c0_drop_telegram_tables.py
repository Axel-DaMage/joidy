# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later

"""drop telegram tables

Revision ID: d5e6f7a8b9c0
Revises: f6e5d4c3b2a1
Create Date: 2026-01-02 00:00:00.000000

The Telegram bot integration was removed wholesale (#2739) — router,
service, models and settings deleted — but the historical migrations that
created ``telegram_events`` (``f5a6b7c8d9e0``) and ``telegram_user_links``
(``b2c3d4e5f6a7``) are immutable history, so every deployed database still
carries both tables. This forward migration drops them; the downgrade
recreates the final schema (post ``s1t2u3v4w5x6``, ``x7y8z9a0b1c2`` and the
``b2c3d4e5f6a7`` tenancy wave) for rollback.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d5e6f7a8b9c0"
down_revision: str | None = "f6e5d4c3b2a1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    # DROP TABLE removes the table's indexes automatically; guard with an
    # existence check so databases that never had the tables don't fail.
    existing = set(inspector.get_table_names())
    if "telegram_events" in existing:
        op.drop_table("telegram_events")
    if "telegram_user_links" in existing:
        op.drop_table("telegram_user_links")


def downgrade() -> None:
    op.create_table(
        "telegram_events",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("update_id", sa.BigInteger(), nullable=True),
        sa.Column("telegram_user_id", sa.BigInteger(), nullable=True),
        sa.Column("user_id", sa.Integer(), nullable=True),
        sa.Column("chat_id", sa.BigInteger(), nullable=True),
        sa.Column("command", sa.String(length=32), nullable=False, server_default=""),
        sa.Column("message_text", sa.Text(), nullable=False, server_default=""),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="received"),
        sa.Column("response", sa.Text(), nullable=False, server_default=""),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_telegram_events_id"), "telegram_events", ["id"], unique=False)
    op.create_index("ix_telegram_events_status_created", "telegram_events", ["status", "created_at"], unique=False)
    op.create_index("ix_telegram_events_command", "telegram_events", ["command"], unique=False)
    op.create_index("ix_telegram_events_created_at", "telegram_events", ["created_at"], unique=False)
    op.create_index("ix_telegram_events_user_id", "telegram_events", ["user_id"], unique=False)
    # Exactly-once claim (#2139): partial unique index — 'ignored' audit
    # rows and NULL update_ids are exempt from de-duplication.
    op.create_index(
        "uq_telegram_events_update_id",
        "telegram_events",
        ["update_id"],
        unique=True,
        postgresql_where=sa.text("status <> 'ignored'"),
        sqlite_where=sa.text("status <> 'ignored'"),
    )

    op.create_table(
        "telegram_user_links",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=True),
        sa.Column("telegram_user_id", sa.BigInteger(), nullable=True),
        sa.Column("chat_id", sa.BigInteger(), nullable=True),
        sa.Column("link_code", sa.String(length=16), nullable=True),
        sa.Column("code_expires_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_telegram_user_links_id"), "telegram_user_links", ["id"], unique=False)
    op.create_index(op.f("ix_telegram_user_links_user_id"), "telegram_user_links", ["user_id"], unique=False)
    # Multiple NULLs stay allowed in unique indexes on PG and SQLite, so
    # pending rows (no telegram_user_id yet) and claimed rows coexist.
    op.create_index(
        "uq_telegram_user_links_telegram_user_id",
        "telegram_user_links",
        ["telegram_user_id"],
        unique=True,
    )
    op.create_index(
        "uq_telegram_user_links_link_code",
        "telegram_user_links",
        ["link_code"],
        unique=True,
    )
