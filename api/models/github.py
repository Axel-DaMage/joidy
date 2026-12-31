from datetime import datetime
from enum import Enum as PyEnum
from typing import TYPE_CHECKING

from database import Base
from encryption import EncryptedText
from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Enum,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

if TYPE_CHECKING:
    from models.goal import Goal


class GitHubRepoStatus(str, PyEnum):
    ACTIVE = "ACTIVE"
    PAUSED = "PAUSED"
    DISABLED = "DISABLED"


class GitHubItemType(str, PyEnum):
    ISSUE = "ISSUE"
    PR = "PR"
    COMMIT = "COMMIT"


class GitHubSyncStatus(str, PyEnum):
    SYNCED = "SYNCED"
    PENDING = "PENDING"
    FAILED = "FAILED"


class GitHubEventType(str, PyEnum):
    ISSUES = "issues"
    PULL_REQUEST = "pull_request"
    ISSUE_COMMENT = "issue_comment"
    PUSH = "push"


class GitHubOrg(Base):
    """A GitHub organization the connected user belongs to (#766).

    ``user_id`` owns the row: different joidy accounts can track the same
    GitHub org, so ``external_id`` and ``login`` are unique per user, not
    globally (#2594).
    """

    __tablename__ = "github_orgs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    # Default 1 keeps single-user installs on the bootstrap admin (#2594).
    user_id: Mapped[int] = mapped_column(Integer, default=1, nullable=False, index=True)
    external_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    login: Mapped[str] = mapped_column(String(200), nullable=False, index=True)
    name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    avatar_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    __table_args__ = (
        UniqueConstraint("user_id", "external_id", name="uq_github_orgs_user_external_id"),
        UniqueConstraint("user_id", "login", name="uq_github_orgs_user_login"),
    )


class GitHubRepo(Base):
    """A GitHub repo tracked by a joidy user (#2594: ``full_name`` is unique
    per user so different accounts can watch the same repository)."""

    __tablename__ = "github_repos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    user_id: Mapped[int] = mapped_column(Integer, default=1, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    full_name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    url: Mapped[str] = mapped_column(String(500), nullable=False)
    default_branch: Mapped[str] = mapped_column(String(100), default="main")
    is_private: Mapped[bool] = mapped_column(Boolean, default=False)

    status: Mapped[GitHubRepoStatus] = mapped_column(Enum(GitHubRepoStatus), default=GitHubRepoStatus.ACTIVE)
    webhook_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Fernet ciphertext exceeds String(100) — widened to TEXT in the
    # encryption-at-rest migration (#1329). Column stores the encrypted
    # webhook-forgery secret; reads return plaintext.
    webhook_secret: Mapped[str | None] = mapped_column(EncryptedText, nullable=True)

    # Organization ownership (#766): NULL for personal-account repos.
    org_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("github_orgs.id", ondelete="SET NULL"), nullable=True, index=True
    )
    # Soft-delete flag: repos absent from a complete org listing are flagged
    # removed instead of hard-deleted, so linked items/events keep history.
    removed: Mapped[bool] = mapped_column(Boolean, default=False)

    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())

    org: Mapped["GitHubOrg | None"] = relationship("GitHubOrg")

    __table_args__ = (UniqueConstraint("user_id", "full_name", name="uq_github_repos_user_full_name"),)


class GitHubItem(Base):
    __tablename__ = "github_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    # Denormalized owner of the parent repo — scoped reads never join (#2594).
    user_id: Mapped[int] = mapped_column(Integer, default=1, nullable=False, index=True)
    repo_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("github_repos.id", ondelete="CASCADE"), nullable=False, index=True
    )
    external_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)

    item_type: Mapped[GitHubItemType] = mapped_column(Enum(GitHubItemType), nullable=False)
    number: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    body: Mapped[str] = mapped_column(Text, default="")
    state: Mapped[str] = mapped_column(String(20), default="open")
    state_reason: Mapped[str | None] = mapped_column(String(50), nullable=True)

    author: Mapped[str] = mapped_column(String(100), default="")
    assignee: Mapped[str | None] = mapped_column(String(100), nullable=True)
    labels: Mapped[str] = mapped_column(String(500), default="")

    url: Mapped[str] = mapped_column(String(500), nullable=False)
    html_url: Mapped[str] = mapped_column(String(500), nullable=False)

    goal_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("goals.id", ondelete="SET NULL"), nullable=True, index=True
    )
    note_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("notes.id", ondelete="SET NULL"), nullable=True, index=True
    )

    synced_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())

    repo: Mapped["GitHubRepo"] = relationship("GitHubRepo")
    goal: Mapped["Goal | None"] = relationship("Goal")


class GitHubEvent(Base):
    __tablename__ = "github_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    # Owner of the repo the webhook was received for (#2594).
    user_id: Mapped[int] = mapped_column(Integer, default=1, nullable=False, index=True)
    repo_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("github_repos.id", ondelete="CASCADE"), nullable=False, index=True
    )

    event_type: Mapped[GitHubEventType] = mapped_column(Enum(GitHubEventType), nullable=False)
    action: Mapped[str] = mapped_column(String(50), nullable=False)
    sender: Mapped[str] = mapped_column(String(100), nullable=False)

    item_type: Mapped[GitHubItemType | None] = mapped_column(Enum(GitHubItemType), nullable=True)
    item_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    item_external_id: Mapped[int | None] = mapped_column(Integer, nullable=True)

    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    processed: Mapped[bool] = mapped_column(Boolean, default=False)

    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), index=True)

    repo: Mapped["GitHubRepo"] = relationship("GitHubRepo")
