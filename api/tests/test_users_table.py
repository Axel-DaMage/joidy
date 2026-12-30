# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Users table & bootstrap admin (#2586, epic #2554 phase 1).

Covers:
- The ``User`` model contract: unique username, role enum values
  (admin/editor/commenter/viewer — commenter reserved for #2575),
  ``must_set_password`` flag, timestamp defaults.
- The Alembic migration itself: creates the ``users`` table, seeds exactly
  one ``id=1`` admin row bound to the existing ``AUTH_PASSWORD`` credential,
  unescapes compose ``$$2b$$`` hashes (#1456), and is idempotent on re-run —
  the "existing installs migrate with zero data loss" acceptance criterion.
"""

import importlib.util
import os
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from models.user import User, UserRole
from services.auth_service import hash_password, verify_password
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError

MIGRATION_PATH = Path(__file__).resolve().parents[1] / "alembic" / "versions" / "y8z9a0b1c2d3_add_users_table.py"


def _load_migration():
    spec = importlib.util.spec_from_file_location("y8z9a0b1c2d3_add_users_table", MIGRATION_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ── Model ────────────────────────────────────────────────────────────────────


def test_user_model_defaults(db_session):
    user = User(username="alice", password_hash=hash_password("s3cret"))
    db_session.add(user)
    db_session.commit()

    assert user.role == UserRole.VIEWER
    assert user.must_set_password is False
    assert user.created_at is not None
    assert user.updated_at is not None


def test_user_role_enum_values():
    # The Notion-style ladder; COMMENTER is reserved for #2575 (phase 2) and
    # already part of the PG enum so no ALTER TYPE is needed later.
    assert {r.value for r in UserRole} == {"admin", "editor", "commenter", "viewer"}


def test_username_unique_constraint(db_session):
    db_session.add(User(username="dup", password_hash="x"))
    db_session.commit()
    db_session.add(User(username="dup", password_hash="y"))
    with pytest.raises(IntegrityError):
        db_session.commit()


# ── Migration ────────────────────────────────────────────────────────────────


def _run_migration(engine, monkeypatch, auth_password: str | None = None):
    """Execute the real migration's upgrade() against ``engine``.

    ``auth_password`` is injected through the AUTH_PASSWORD env var so the
    real ``_load_auth_password`` resolution + ``$$``-unescape path runs (the
    per-test .env from ``_isolated_env_file`` is empty, and ``settings`` is
    neutralized to keep the env var authoritative).
    """
    mig = _load_migration()
    monkeypatch.setattr("config.settings.auth_password", "")
    if auth_password is not None:
        monkeypatch.setenv("AUTH_PASSWORD", auth_password)
    with engine.connect() as conn:
        ctx = MigrationContext.configure(conn)
        with Operations.context(ctx):
            mig.upgrade()
        conn.commit()
    return mig


def _user_rows(engine):
    with engine.connect() as conn:
        return conn.execute(text("SELECT * FROM users")).fetchall()


def test_migration_creates_table_and_seeds_admin(monkeypatch):
    engine = create_engine("sqlite:///:memory:")
    stored = hash_password("existing-admin-pw")
    _run_migration(engine, monkeypatch, auth_password=stored)

    with engine.connect() as conn:
        cols = {c["name"] for c in inspect(conn).get_columns("users")}
    assert {"id", "username", "password_hash", "role", "must_set_password", "created_at", "updated_at"} <= cols

    rows = _user_rows(engine)
    assert len(rows) == 1
    seeded = rows[0]._mapping
    assert seeded["id"] == 1
    assert seeded["username"] == "user"  # the login default clients send
    assert seeded["role"] == "admin"
    assert seeded["must_set_password"] in (False, 0)
    # The seeded hash IS the existing AUTH_PASSWORD — password login keeps
    # working after the upgrade (zero re-setup).
    assert seeded["password_hash"] == stored
    assert verify_password("existing-admin-pw", seeded["password_hash"])


def test_migration_seed_idempotent(monkeypatch):
    engine = create_engine("sqlite:///:memory:")
    mig = _run_migration(engine, monkeypatch, auth_password=hash_password("pw"))

    # Re-running the seed statement must not duplicate or clobber the row.
    with engine.connect() as conn:
        mig._insert_admin_row(conn, mig._SEED_USERNAME, "different-hash")
        conn.commit()

    rows = _user_rows(engine)
    assert len(rows) == 1
    assert rows[0]._mapping["password_hash"] != "different-hash"


def test_migration_unescapes_compose_bcrypt(monkeypatch):
    """An AUTH_PASSWORD persisted with compose ``$$`` escaping (#1456) lands
    in the row in canonical ``$2b$`` form, so verify_password accepts it."""
    engine = create_engine("sqlite:///:memory:")
    stored = hash_password("s3cret")
    escaped = stored.replace("$", "$$")
    _run_migration(engine, monkeypatch, auth_password=escaped)

    rows = _user_rows(engine)
    assert len(rows) == 1
    seeded = rows[0]._mapping["password_hash"]
    assert seeded == stored
    assert verify_password("s3cret", seeded)


def test_migration_loads_auth_password_from_env_file(persisted_env, monkeypatch):
    """_load_auth_password resolves the persisted .env first — same source as
    runtime auth — with the raw env var as fallback."""
    mig = _load_migration()
    # Neutralize the settings-level fallback so each source is probed alone.
    monkeypatch.setattr("config.settings.auth_password", "")
    persisted_env.write_text("AUTH_PASSWORD=$2b$04$persistedhash\n")
    monkeypatch.delenv("AUTH_PASSWORD", raising=False)
    assert mig._load_auth_password() == "$2b$04$persistedhash"

    persisted_env.write_text("")
    monkeypatch.setenv("AUTH_PASSWORD", "$2b$04$envvarhash")
    assert mig._load_auth_password() == "$2b$04$envvarhash"

    monkeypatch.delenv("AUTH_PASSWORD")
    assert mig._load_auth_password() == ""


def test_migration_seeds_empty_hash_when_no_password(monkeypatch):
    """Fresh/dev installs without AUTH_PASSWORD still get id=1 — the empty
    hash preserves the historical no-password dev mode (login accepts any
    password) and setup binds the real credential on first boot."""
    engine = create_engine("sqlite:///:memory:")
    _run_migration(engine, monkeypatch, auth_password="")

    rows = _user_rows(engine)
    assert len(rows) == 1
    assert rows[0]._mapping["password_hash"] == ""


@pytest.mark.skipif(
    not os.environ.get("DATABASE_URL", "").startswith("postgresql"),
    reason="serial-sequence sync is PostgreSQL-only",
)
def test_migration_advances_serial_sequence(_db_engine):
    """On PostgreSQL the explicit id=1 must advance the serial sequence —
    otherwise the next auto-assigned id collides with the seeded admin."""
    mig = _load_migration()
    with _db_engine.begin() as conn:
        conn.execute(text("DELETE FROM users"))
        mig._insert_admin_row(conn, mig._SEED_USERNAME, "")
        mig._sync_serial_sequence(conn)
        next_id = conn.execute(
            text("INSERT INTO users (username, password_hash) VALUES ('seq-probe', '') RETURNING id")
        ).scalar()
        conn.execute(text("DELETE FROM users"))
    assert next_id == 2
