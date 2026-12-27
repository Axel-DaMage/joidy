"""add github_orgs table + github_repos org link (#766)

Revision ID: o7p8q9r0s1t2
Revises: l3m4n5o6p7q8
Create Date: 2026-12-27 00:00:00.000000

GitHub Organizations access: ``github_orgs`` persists the organizations the
connected user belongs to (populated by the org browsing endpoints), and
``github_repos`` gains a nullable ``org_id`` FK (personal repos have no org)
plus a ``removed`` soft-delete flag — the org repo sync flags rows missing
from a complete upstream listing instead of hard-deleting them, so linked
items/events keep their history.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "o7p8q9r0s1t2"
down_revision: str | None = "l3m4n5o6p7q8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "github_orgs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("external_id", sa.Integer(), nullable=False),
        sa.Column("login", sa.String(length=200), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=True),
        sa.Column("avatar_url", sa.String(length=500), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("external_id"),
        sa.UniqueConstraint("login"),
    )
    op.create_index(op.f("ix_github_orgs_id"), "github_orgs", ["id"], unique=False)
    op.create_index(op.f("ix_github_orgs_external_id"), "github_orgs", ["external_id"], unique=True)
    op.create_index(op.f("ix_github_orgs_login"), "github_orgs", ["login"], unique=True)

    op.add_column(
        "github_repos",
        sa.Column("org_id", sa.Integer(), nullable=True),
    )
    op.create_foreign_key(
        "fk_github_repos_org_id",
        "github_repos",
        "github_orgs",
        ["org_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(op.f("ix_github_repos_org_id"), "github_repos", ["org_id"], unique=False)
    op.add_column(
        "github_repos",
        sa.Column("removed", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade() -> None:
    op.drop_column("github_repos", "removed")
    op.drop_index(op.f("ix_github_repos_org_id"), table_name="github_repos")
    op.drop_constraint("fk_github_repos_org_id", "github_repos", type_="foreignkey")
    op.drop_column("github_repos", "org_id")
    op.drop_index(op.f("ix_github_orgs_login"), table_name="github_orgs")
    op.drop_index(op.f("ix_github_orgs_external_id"), table_name="github_orgs")
    op.drop_index(op.f("ix_github_orgs_id"), table_name="github_orgs")
    op.drop_table("github_orgs")
