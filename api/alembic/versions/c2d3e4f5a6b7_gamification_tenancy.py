# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later

"""user_id on the gamification domain: XP ledger, streaks, stats, skills (#2593)

Revision ID: c2d3e4f5a6b7
Revises: a0b1c2d3e4f5
Create Date: 2026-12-30 00:00:00.000000

Multi-user tenancy for the gamification surface (epic #2554, phase 3;
hard-depends on the goals-tenancy revision, which itself chains on
notes-tenancy — ``skills.tag_id`` ties this batch to the tags
composite-key migration). Every table in the
gamification/streaks/skills domain gains a ``user_id`` owner column;
pre-existing rows belong to the bootstrap admin (``user_id=1``) so
single-user installs carry over with zero data loss — the same convention
the notes tenancy (#2591) and ``goal_day_checks`` already use.

``user_stats`` stops being a singleton row (id=1): it becomes one row per
user, keyed by a unique ``user_id``. The legacy row backfills to
``user_id=1`` via the column default — same net effect as the old
``id=1`` lookup, now explicit.

Uniqueness re-scopes per owner where the old constraint was global:

- ``xp_events`` dedup index becomes ``(user_id, event_type, dedup_key)`` —
  idempotency keys are per-user, so two accounts may both consume e.g.
  ``ritual:2026-01-01:ritual_startup_completed``.
- ``streak_records.activity_date`` becomes composite
  ``(user_id, activity_date)`` — each user has one activity row per day.
- ``personal_streaks.system_key`` becomes composite
  ``(user_id, system_key)`` — each user gets their own ``daily_ritual``
  system streak.

``streak_checkins`` and ``skills`` denormalize the owner id so scoped
reads and per-user delete cascades never join back through the parent
row, matching the notes-domain join tables.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c2d3e4f5a6b7"
down_revision: str | None = "a0b1c2d3e4f5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Every owner column is indexed: per-user list/read queries filter on it,
# and per-user delete cascades would otherwise seq scan the tables.
_TABLES = (
    "xp_events",
    "streak_records",
    "user_stats",
    "personal_streaks",
    "streak_checkins",
    "skills",
)


def upgrade() -> None:
    for table in _TABLES:
        op.add_column(
            table,
            sa.Column("user_id", sa.Integer(), nullable=False, server_default="1"),
        )
        op.create_index(f"ix_{table}_user_id", table, ["user_id"], unique=False)

    # Explicit backfill to the bootstrap admin — the server_default already
    # stamps existing rows, so this is a documented no-op that keeps the
    # convention uniform with the notes tenancy.
    for table in _TABLES:
        op.execute(f"UPDATE {table} SET user_id = 1 WHERE user_id IS NULL")  # noqa: S608

    # skills.user_id follows the *tag's* owner, not the flat bootstrap
    # default — a skill row belongs to whoever owns the tag it derives from
    # (#2593). Runs after the generic backfill so rows whose tag was deleted
    # (orphaned tag_id) keep the admin default instead of NULLing out.
    op.execute(
        sa.text(
            "UPDATE skills SET user_id = (SELECT t.user_id FROM tags t WHERE t.id = skills.tag_id) "
            "WHERE EXISTS (SELECT 1 FROM tags t WHERE t.id = skills.tag_id)"
        )
    )

    # xp_events: dedup uniqueness scopes per user (#2593).
    op.drop_index("uq_xp_events_type_dedup", table_name="xp_events")
    op.create_index(
        "uq_xp_events_type_dedup",
        "xp_events",
        ["user_id", "event_type", "dedup_key"],
        unique=True,
        postgresql_where=sa.text("dedup_key IS NOT NULL"),
        sqlite_where=sa.text("dedup_key IS NOT NULL"),
    )

    # streak_records: one activity row per user per day.
    op.drop_constraint("streak_records_activity_date_key", "streak_records", type_="unique")
    op.create_unique_constraint("uq_streak_records_user_date", "streak_records", ["user_id", "activity_date"])

    # user_stats: one stats row per user (was the id=1 singleton).
    op.create_unique_constraint("uq_user_stats_user_id", "user_stats", ["user_id"])

    # personal_streaks: system streaks (daily_ritual) exist once per user.
    op.drop_index("uq_personal_streaks_system_key", table_name="personal_streaks")
    op.create_index(
        "uq_personal_streaks_user_system_key",
        "personal_streaks",
        ["user_id", "system_key"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index("uq_personal_streaks_user_system_key", table_name="personal_streaks")
    op.create_index("uq_personal_streaks_system_key", "personal_streaks", ["system_key"], unique=True)

    op.drop_constraint("uq_user_stats_user_id", "user_stats", type_="unique")

    op.drop_constraint("uq_streak_records_user_date", "streak_records", type_="unique")
    op.create_unique_constraint("streak_records_activity_date_key", "streak_records", ["activity_date"])

    op.drop_index("uq_xp_events_type_dedup", table_name="xp_events")
    op.create_index(
        "uq_xp_events_type_dedup",
        "xp_events",
        ["event_type", "dedup_key"],
        unique=True,
        postgresql_where=sa.text("dedup_key IS NOT NULL"),
        sqlite_where=sa.text("dedup_key IS NOT NULL"),
    )

    for table in reversed(_TABLES):
        op.drop_index(f"ix_{table}_user_id", table_name=table)
        op.drop_column(table, "user_id")
