# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later

"""user_id on the integrations & settings domain (#2594)

Revision ID: b2c3d4e5f6a7
Revises: y8z9a0b1c2d3
Create Date: 2026-12-30 00:00:00.000000

Multi-user tenancy for the integrations surface (epic #2554, phase 3). Every
table in the GitHub / OAuth-token / sync / telegram domain gains a ``user_id``
owner column; pre-existing rows belong to the bootstrap admin (``user_id=1``)
so single-user installs carry over with zero data loss — the same convention
``goal_day_checks``, ``google_calendar_sync`` and the notes-tenancy migration
(``z9a1b2c3d4e5``) already use.

Notes on specific tables:

- ``github_orgs.external_id``/``login`` and ``github_repos.full_name`` stop
  being globally unique and become composite ``(user_id, …)`` so different
  accounts can track the same org/repo. ``integration_tokens.provider`` becomes
  ``(user_id, provider)`` — one OAuth grant per provider per user.
- ``sync_state.user_id`` denormalizes the note owner so conflict listings and
  deletes never join back to ``notes`` (same pattern ``z9a1b2c3d4e5`` used on
  the notes join tables). Existing rows backfill to 1: every pre-tenancy note
  belongs to the bootstrap admin.
- ``google_event_deletions`` keeps ``google_event_id`` as the sole primary
  key (iCal UIDs are globally unique); ``user_id`` just records which tenant
  the pending upstream deletion belongs to.
- ``telegram_events.user_id`` is the only nullable owner column: updates from
  senders that resolve to no joidy account (unmapped / unauthorized) have no
  tenant to stamp.
- New ``telegram_user_links`` maps Telegram sender ids to joidy users so a
  shared bot can route commands to the right account. ``user_id`` and
  ``telegram_user_id`` are both nullable on pending-link rows (created by
  ``POST /telegram/link`` before the sender claims the code in the bot).

KV namespacing: ``user_settings:{key}`` blobs in ``system_config`` are renamed
to ``user_settings:1:{key}`` — per-user keys now live under
``user_settings:{user_id}:{key}``. Deployment-level keys that intentionally
stay global (``vault_inbox_folder``, ``vault_templates_folder``,
``public_url``, ``integration_health``, ``event_retention:*``, ``daily_ritual``
and the gamification ``xp_*``/``plant_stage_*`` config) are untouched: they use
the un-prefixed ``system_config`` namespace.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b2c3d4e5f6a7"
down_revision: str | None = "y8z9a0b1c2d3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# (table). Every owner column is indexed: user-scoped list/rebuild queries
# filter on it, and per-user deletes would otherwise seq-scan.
_TABLES = (
    "github_orgs",
    "github_repos",
    "github_items",
    "github_events",
    "integration_tokens",
    "google_event_deletions",
    "sync_state",
)


def upgrade() -> None:
    for table in _TABLES:
        op.add_column(
            table,
            sa.Column("user_id", sa.Integer(), nullable=False, server_default="1"),
        )
        op.create_index(f"ix_{table}_user_id", table, ["user_id"], unique=False)

    # telegram_events.user_id is nullable — unmapped/unauthorized senders have
    # no joidy owner.
    op.add_column(
        "telegram_events",
        sa.Column("user_id", sa.Integer(), nullable=True),
    )
    op.create_index("ix_telegram_events_user_id", "telegram_events", ["user_id"], unique=False)

    # ── Uniqueness rescoping ─────────────────────────────────────────────
    # github_orgs: external_id/login were single-column unique indexes.
    op.drop_index("ix_github_orgs_external_id", table_name="github_orgs")
    op.drop_index("ix_github_orgs_login", table_name="github_orgs")
    op.create_index("ix_github_orgs_external_id", "github_orgs", ["external_id"], unique=False)
    op.create_index("ix_github_orgs_login", "github_orgs", ["login"], unique=False)
    op.create_unique_constraint("uq_github_orgs_user_external_id", "github_orgs", ["user_id", "external_id"])
    op.create_unique_constraint("uq_github_orgs_user_login", "github_orgs", ["user_id", "login"])

    # github_repos.full_name was a UniqueConstraint → github_repos_full_name_key.
    op.drop_constraint("github_repos_full_name_key", "github_repos", type_="unique")
    op.create_unique_constraint("uq_github_repos_user_full_name", "github_repos", ["user_id", "full_name"])

    # integration_tokens.provider was a UniqueConstraint.
    op.drop_constraint("integration_tokens_provider_key", "integration_tokens", type_="unique")
    op.create_unique_constraint("uq_integration_tokens_user_provider", "integration_tokens", ["user_id", "provider"])

    # ── telegram_user_links ──────────────────────────────────────────────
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

    # ── KV namespacing backfill ──────────────────────────────────────────
    # Per-user blobs move to user_settings:{user_id}:{key}; existing installs
    # are single-user so everything lands under user 1. Deployment-global
    # keys use other namespaces and are untouched.
    op.execute(
        sa.text(
            "UPDATE system_config SET key = 'user_settings:1:' || substr(key, 15) "
            "WHERE key LIKE 'user_settings:%' AND key NOT LIKE 'user_settings:1:%'"
        )
    )


def downgrade() -> None:
    op.execute(
        sa.text("UPDATE system_config SET key = 'user_settings:' || substr(key, 17) WHERE key LIKE 'user_settings:1:%'")
    )

    op.drop_index("uq_telegram_user_links_link_code", table_name="telegram_user_links")
    op.drop_index("uq_telegram_user_links_telegram_user_id", table_name="telegram_user_links")
    op.drop_index(op.f("ix_telegram_user_links_user_id"), table_name="telegram_user_links")
    op.drop_index(op.f("ix_telegram_user_links_id"), table_name="telegram_user_links")
    op.drop_table("telegram_user_links")

    op.drop_constraint("uq_integration_tokens_user_provider", "integration_tokens", type_="unique")
    op.create_unique_constraint("integration_tokens_provider_key", "integration_tokens", ["provider"])

    op.drop_constraint("uq_github_repos_user_full_name", "github_repos", type_="unique")
    op.create_unique_constraint("github_repos_full_name_key", "github_repos", ["full_name"])

    op.drop_constraint("uq_github_orgs_user_login", "github_orgs", type_="unique")
    op.drop_constraint("uq_github_orgs_user_external_id", "github_orgs", type_="unique")
    op.drop_index("ix_github_orgs_login", table_name="github_orgs")
    op.drop_index("ix_github_orgs_external_id", table_name="github_orgs")
    op.create_index("ix_github_orgs_login", "github_orgs", ["login"], unique=True)
    op.create_index("ix_github_orgs_external_id", "github_orgs", ["external_id"], unique=True)

    op.drop_index("ix_telegram_events_user_id", table_name="telegram_events")
    op.drop_column("telegram_events", "user_id")

    for table in reversed(_TABLES):
        op.drop_index(f"ix_{table}_user_id", table_name=table)
        op.drop_column(table, "user_id")
