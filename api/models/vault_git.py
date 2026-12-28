"""Vault Git Sync models (#768).

``vault_git_link`` holds the single active link between the Obsidian vault
and a GitHub repository (one row per ``vault_id`` — the deployment is
single-vault so ``"default"`` is the norm). The worker resolves the actual
credential through ``auth_ref`` at read time; secrets never live here.

``vault_git_sync_state`` mirrors the last state the worker reported
(branch, ahead/behind, dirty, conflict flag, timestamps) so
``GET /vault/git/status`` stays fast and the state survives worker
restarts; the worker pushes updates and the API broadcasts them over
WebSocket as ``vault.git.status``.
"""

from datetime import datetime

from database import Base
from sqlalchemy import JSON, Boolean, DateTime, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column


class VaultGitLink(Base):
    __tablename__ = "vault_git_link"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    # Vault scope key — one active link per vault.
    vault_id: Mapped[str] = mapped_column(String(100), unique=True, nullable=False, default="default")
    repo_url: Mapped[str] = mapped_column(String(500), nullable=False)
    # None = sync the remote's default branch.
    branch: Mapped[str | None] = mapped_column(String(200), nullable=True)
    # Which credential the worker resolves for HTTPS auth, e.g.
    # "env:GITHUB_TOKEN". Never stores the secret itself.
    auth_ref: Mapped[str] = mapped_column(String(100), nullable=False, default="env:GITHUB_TOKEN")
    # Per-vault automated commit/push/pull trigger conditions (#772).
    conditions: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())


class VaultGitSyncState(Base):
    __tablename__ = "vault_git_sync_state"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    vault_id: Mapped[str] = mapped_column(String(100), unique=True, nullable=False, default="default")
    branch: Mapped[str | None] = mapped_column(String(200), nullable=True)
    commits_ahead: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    commits_behind: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    dirty: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # None | "conflict" — set while a pull is stopped on merge conflicts.
    conflict_state: Mapped[str | None] = mapped_column(String(50), nullable=True)
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_commit_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_push_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_pull_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())
