"""add vault git sync tables (#768)

Revision ID: n4o5p6q7r8s9
Revises: l3m4n5o6p7q8
Create Date: 2026-12-30 00:00:00.000000

``vault_git_link`` stores the single active vault → GitHub repo link per
``vault_id`` (repo_url, branch, auth_ref — never a secret). The worker
clones/pulls/commits/pushes against it. ``vault_git_sync_state`` is the
last worker-reported sync state (branch, ahead/behind, dirty, conflict,
timestamps) powering ``GET /vault/git/status`` and the ``vault.git.status``
WebSocket broadcast.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "n4o5p6q7r8s9"
# Parent is o7p8q9r0s1t2 (PR #2009), not l3m4n5o6p7q8: both branched off the
# same head and only one may parent it. Assumes #2009 merges first — if this
# PR lands first, flip this back to l3m4n5o6p7q8 (and fix #2009's parent).
down_revision: str | None = "o7p8q9r0s1t2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "vault_git_link",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("vault_id", sa.String(length=100), nullable=False),
        sa.Column("repo_url", sa.String(length=500), nullable=False),
        sa.Column("branch", sa.String(length=200), nullable=True),
        sa.Column("auth_ref", sa.String(length=100), nullable=False, server_default="env:GITHUB_TOKEN"),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("vault_id"),
    )
    op.create_index("ix_vault_git_link_id", "vault_git_link", ["id"], unique=False)
    op.create_table(
        "vault_git_sync_state",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("vault_id", sa.String(length=100), nullable=False),
        sa.Column("branch", sa.String(length=200), nullable=True),
        sa.Column("commits_ahead", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("commits_behind", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("dirty", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("conflict_state", sa.String(length=50), nullable=True),
        sa.Column("detail", sa.Text(), nullable=True),
        sa.Column("last_commit_at", sa.DateTime(), nullable=True),
        sa.Column("last_push_at", sa.DateTime(), nullable=True),
        sa.Column("last_pull_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("vault_id"),
    )
    op.create_index("ix_vault_git_sync_state_id", "vault_git_sync_state", ["id"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_vault_git_sync_state_id", table_name="vault_git_sync_state")
    op.drop_table("vault_git_sync_state")
    op.drop_index("ix_vault_git_link_id", table_name="vault_git_link")
    op.drop_table("vault_git_link")
