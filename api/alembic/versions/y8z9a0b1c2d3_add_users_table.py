# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later

"""add users table + seed bootstrap admin (#2586)

Revision ID: y8z9a0b1c2d3
Revises: x7y8z9a0b1c2
Create Date: 2026-12-30 00:00:00.000000

Multi-user identity foundation (epic #2554, phase 1). Creates the ``users``
table with the Notion-style role enum (``admin`` / ``editor`` / ``commenter``
/ ``viewer``; ``commenter`` is reserved for #2575 and already part of the
type so phase 2 needs no ``ALTER TYPE``) and seeds the bootstrap admin
``id=1`` bound to the deployment's existing ``AUTH_PASSWORD`` credential —
existing single-user installs migrate with zero data loss and keep logging
in unchanged: clients already default to ``username="user"``, and login
keeps accepting any password while no real password exists (dev mode).
"""

import os
from collections.abc import Sequence
from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "y8z9a0b1c2d3"
down_revision: str | None = "x7y8z9a0b1c2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Role values, mirroring models.user.UserRole — kept as a literal constant so
# the migration stays self-contained and immune to future model changes.
_USER_ROLE_VALUES = ("admin", "editor", "commenter", "viewer")

# The seeded admin's username matches the default the login form and the CLI
# already send (``LoginRequest.username`` / ``joidy auth login -u``), so
# existing single-user installs authenticate exactly as before.
_SEED_USERNAME = "user"


def _unescape_bcrypt(stored: str) -> str:
    """Unescape a docker-compose ``$$``-escaped bcrypt hash (#1456).

    Mirrors ``auth_service._normalize_stored_password`` so the seeded hash
    lands in the DB in its canonical ``$2b$`` form.
    """
    if stored.startswith("$$2b$$"):
        return stored.replace("$$", "$")
    return stored


def _load_auth_password() -> str:
    """Resolve AUTH_PASSWORD the same way runtime code does.

    Mirrors ``auth_service._effective_auth_password``: ``get_persisted`` reads
    the deployment's .env under its lock (authoritative across uvicorn
    workers) and ``config.settings`` covers bare ``alembic upgrade head``
    invocations; the raw env var is the last fallback. Kept as local code so
    the migration stays self-contained.
    """
    resolved = ""
    try:
        from config import settings
        from services.env_file import get_persisted

        resolved = get_persisted("AUTH_PASSWORD") or settings.auth_password or ""
    except Exception:
        # env_file/settings unavailable (e.g. bare alembic run without the app
        # on sys.path) — the raw env var below is the last-resort source.
        resolved = ""
    if resolved:
        return _unescape_bcrypt(resolved)
    return _unescape_bcrypt(os.environ.get("AUTH_PASSWORD") or "")


def _insert_admin_row(bind: sa.engine.Connection, username: str, password_hash: str) -> None:
    """Insert the bootstrap admin row (id=1) unless it already exists.

    ``ON CONFLICT DO NOTHING`` keeps the data pass idempotent so a re-run is
    a no-op. ``created_at``/``updated_at`` are bound from Python so the
    statement stays portable across dialects (``now()`` is PostgreSQL-only).
    """
    now = datetime.now(UTC).replace(tzinfo=None)
    bind.execute(
        sa.text(
            "INSERT INTO users "
            "(id, username, password_hash, role, must_set_password, created_at, updated_at) "
            "VALUES (1, :username, :password_hash, 'admin', false, :now, :now) "
            "ON CONFLICT (id) DO NOTHING"
        ),
        {"username": username, "password_hash": password_hash, "now": now},
    )


def _sync_serial_sequence(bind: sa.engine.Connection) -> None:
    """Advance the ``users.id`` serial past the seeded id=1.

    The explicit ``id=1`` insert leaves the serial sequence at its start —
    without this the next auto-assigned id would collide with the seeded
    admin. PostgreSQL-only (serial columns are a PG concept); alembic
    migrations never run against the SQLite test fallback.
    """
    bind.execute(
        sa.text(
            "SELECT setval(pg_get_serial_sequence('users', 'id'), COALESCE((SELECT MAX(id) FROM users), 0) + 1, false)"
        )
    )


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("username", sa.String(length=150), nullable=False),
        sa.Column("password_hash", sa.String(length=255), nullable=False),
        sa.Column(
            "role",
            sa.Enum(*_USER_ROLE_VALUES, name="userrole"),
            server_default="viewer",
            nullable=False,
        ),
        sa.Column("must_set_password", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("username", name="users_username_key"),
    )
    op.create_index("ix_users_username", "users", ["username"], unique=True)

    bind = op.get_bind()
    _insert_admin_row(bind, _SEED_USERNAME, _load_auth_password())
    if bind.dialect.name == "postgresql":
        _sync_serial_sequence(bind)


def downgrade() -> None:
    op.drop_index("ix_users_username", table_name="users")
    op.drop_table("users")
    sa.Enum(name="userrole").drop(op.get_bind(), checkfirst=True)
