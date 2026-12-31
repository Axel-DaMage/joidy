# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later

from datetime import datetime

from database import Base
from sqlalchemy import Boolean, DateTime, Index, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import JSON


class AgentAction(Base):
    """Pending/resolved agent write action (#2552).

    Every write tool the agent loop invokes lands here first: the row is the
    audit record AND the confirmation ticket — ``arguments`` stay stored so
    ``POST /agent-tools/actions/confirm`` can replay them after the user
    approves. ``args_digest`` (SHA-256 truncated, same scheme as ai-service)
    lets audit lines and dedup reference the call without echoing raw args
    into logs. ``preview`` carries the dry-run payload the confirmation card
    renders.

    Status lifecycle: ``pending`` → ``executing`` → ``executed`` | ``failed``;
    ``pending`` may also resolve directly to ``rejected`` | ``expired``.
    ``executing`` is the atomic claim marker — the confirm endpoint takes it
    via a conditional UPDATE so two concurrent confirms cannot double-execute.
    ``auto_confirmed`` marks writes that bypassed the confirmation step via
    the per-tool allowlist in agent-tool settings.
    """

    __tablename__ = "agent_actions"

    STATUS_PENDING = "pending"
    STATUS_EXECUTING = "executing"
    STATUS_EXECUTED = "executed"
    STATUS_REJECTED = "rejected"
    STATUS_FAILED = "failed"
    STATUS_EXPIRED = "expired"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    # Owner of the action — pending confirmations and the audit trail are
    # per-user so one account can never see/confirm/reject another's staged
    # writes. Defaults to the bootstrap admin (1) like the other
    # single-user-scoped tables (#2552).
    user_id: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    tool: Mapped[str] = mapped_column(String(64), nullable=False)
    arguments: Mapped[dict] = mapped_column(JSON, default=dict)
    args_digest: Mapped[str] = mapped_column(String(32), default="")
    preview: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    status: Mapped[str] = mapped_column(String(16), default=STATUS_PENDING, nullable=False)
    auto_confirmed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    result_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    actor: Mapped[str] = mapped_column(String(64), default="agent", nullable=False)
    # Correlation id of the internal tool call that created the action —
    # ties the row back to the agent run in the logs.
    request_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), nullable=False)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    __table_args__ = (
        Index("ix_agent_actions_user_status_created", "user_id", "status", "created_at"),
        Index("ix_agent_actions_user_tool_digest_pending", "user_id", "tool", "args_digest", "status"),
    )
