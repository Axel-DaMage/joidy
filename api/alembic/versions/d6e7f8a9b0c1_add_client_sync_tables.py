# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later

"""add client sync tables (#2793)

Revision ID: d6e7f8a9b0c1
Revises: 30877432d102
Create Date: 2026-12-29 00:00:00.000000

Additive foundation for the offline-first client sync engine (#2792):

- ``sync_tombstones``: per-tenant deletion records (entity_type, entity_id,
  deleted_at) populated by the note/goal delete paths so a client can learn
  about deletions via incremental pull instead of full-ID reconciliation.
- ``client_idempotency``: per (user, endpoint, client_request_id) stored
  responses — a retried POST replays the original result instead of
  duplicating the entity. Backstopped by a unique constraint for racing
  retries (same exactly-once pattern as mood entries / goal day checks).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d6e7f8a9b0c1"
down_revision: str | None = "30877432d102"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "sync_tombstones",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("entity_type", sa.String(length=50), nullable=False),
        sa.Column("entity_id", sa.Integer(), nullable=False),
        sa.Column("deleted_by", sa.String(length=50), nullable=False),
        sa.Column("deleted_at", sa.DateTime(), server_default=sa.func.now(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_sync_tombstones_id"), "sync_tombstones", ["id"], unique=False)
    op.create_index("ix_sync_tombstones_pull", "sync_tombstones", ["user_id", "deleted_at"], unique=False)
    op.create_index("ix_sync_tombstones_entity", "sync_tombstones", ["entity_type", "entity_id"], unique=False)
    op.create_index(op.f("ix_sync_tombstones_user_id"), "sync_tombstones", ["user_id"], unique=False)

    op.create_table(
        "client_idempotency",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("endpoint", sa.String(length=100), nullable=False),
        sa.Column("client_request_id", sa.String(length=64), nullable=False),
        sa.Column("entity_type", sa.String(length=50), nullable=True),
        sa.Column("entity_id", sa.Integer(), nullable=True),
        sa.Column("response_json", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "endpoint", "client_request_id", name="uq_client_idempotency_key"),
    )
    op.create_index(op.f("ix_client_idempotency_id"), "client_idempotency", ["id"], unique=False)
    op.create_index(op.f("ix_client_idempotency_user_id"), "client_idempotency", ["user_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_client_idempotency_user_id"), table_name="client_idempotency")
    op.drop_index(op.f("ix_client_idempotency_id"), table_name="client_idempotency")
    op.drop_table("client_idempotency")
    op.drop_index(op.f("ix_sync_tombstones_user_id"), table_name="sync_tombstones")
    op.drop_index("ix_sync_tombstones_entity", table_name="sync_tombstones")
    op.drop_index("ix_sync_tombstones_pull", table_name="sync_tombstones")
    op.drop_index(op.f("ix_sync_tombstones_id"), table_name="sync_tombstones")
    op.drop_table("sync_tombstones")
