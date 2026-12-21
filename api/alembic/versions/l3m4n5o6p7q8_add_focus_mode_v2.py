"""add focus_sessions + focus_rulesets for Focus Mode v2 Phase 1 (#1912)

Revision ID: l3m4n5o6p7q8
Revises: m3n4o5p6q7r8
Create Date: 2026-12-29 00:00:00.000000

Backend half of Focus Mode v2 (epic #1912). ``focus_sessions`` persists one
row per deep-work session, unique on (user_id, client_session_id) so the
idempotent ``POST /focus/sessions`` contract has a hard backstop: two racing
creates flip the loser's flush into IntegrityError and it re-reads the row.
Distraction events live in a bounded JSON ledger on the session row.

``focus_rulesets`` holds the per-user deterministic filter (one row per
user): mode (blocklist|allowlist), a validated ``rules`` JSON list
(pattern + type: domain|url_prefix|regex), an ``enabled`` kill-switch and
preset/name metadata. The rules are data for the future Tauri enforcement
layer — the API stores and validates them but filters no traffic.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "l3m4n5o6p7q8"
down_revision: str | None = "m3n4o5p6q7r8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "focus_sessions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("note_id", sa.Integer(), nullable=True),
        sa.Column("client_session_id", sa.String(length=64), nullable=False),
        sa.Column("started_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.Column("ended_at", sa.DateTime(), nullable=True),
        sa.Column("planned_minutes", sa.Integer(), nullable=False),
        sa.Column("elapsed_seconds", sa.Integer(), nullable=False),
        sa.Column("pomodoros_done", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("distraction_count", sa.Integer(), nullable=False),
        sa.Column("distraction_events", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["note_id"], ["notes.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "client_session_id", name="uq_focus_session_user_client"),
    )
    op.create_index(op.f("ix_focus_sessions_id"), "focus_sessions", ["id"], unique=False)
    op.create_index(op.f("ix_focus_sessions_user_id"), "focus_sessions", ["user_id"], unique=False)
    op.create_index(
        "ix_focus_sessions_user_started",
        "focus_sessions",
        ["user_id", "started_at"],
        unique=False,
    )

    op.create_table(
        "focus_rulesets",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("mode", sa.String(length=16), nullable=False),
        sa.Column("rules", sa.JSON(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("preset", sa.String(length=32), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", name="uq_focus_ruleset_user"),
    )
    op.create_index(op.f("ix_focus_rulesets_id"), "focus_rulesets", ["id"], unique=False)
    op.create_index(op.f("ix_focus_rulesets_user_id"), "focus_rulesets", ["user_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_focus_rulesets_user_id"), table_name="focus_rulesets")
    op.drop_index(op.f("ix_focus_rulesets_id"), table_name="focus_rulesets")
    op.drop_table("focus_rulesets")
    op.drop_index("ix_focus_sessions_user_started", table_name="focus_sessions")
    op.drop_index(op.f("ix_focus_sessions_user_id"), table_name="focus_sessions")
    op.drop_index(op.f("ix_focus_sessions_id"), table_name="focus_sessions")
    op.drop_table("focus_sessions")
