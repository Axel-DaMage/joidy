# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Long-term agent memory store (#2551).

Boundary vs ``note_embeddings``: embeddings are a *retrieval index* over raw
note content — opaque vectors used by RAG to ground answers in the user's
own documents. ``agent_memories`` are *distilled facts about the user*
(facts, preferences, commitments, people) extracted from conversations or
explicitly distilled from a note. They are typed, small, user-inspectable,
user-editable and individually deletable — never a substitute for note
content search, and never populated automatically from note bodies without
an opt-in ``POST /ai/memories/distill`` call.
"""

from datetime import datetime
from enum import StrEnum

from database import Base
from sqlalchemy import DateTime, Enum, Index, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column


def _enum_values(e: type[StrEnum]) -> list[str]:
    """Persist the enum *values* (lowercase) — not the member names — so the
    API contract and the ai-service raw-SQL filters see ``'fact'`` rather
    than ``'FACT'`` (the codebase's uppercase-name convention would leak
    into the public payload here)."""
    return [m.value for m in e]


class AgentMemoryKind(StrEnum):
    """Typed memory categories — also the unit of per-category user toggles."""

    FACT = "fact"  # durable statement about the user/world ("lives in Madrid")
    PREFERENCE = "preference"  # likes/dislikes/working style
    COMMITMENT = "commitment"  # promises/deadlines the user stated
    PERSON = "person"  # people in the user's life (names, roles, relations)


class AgentMemorySource(StrEnum):
    """Provenance of a stored memory."""

    CONVERSATION = "conversation"  # extracted from a chat turn
    NOTE = "note"  # opt-in distillation of note content
    MANUAL = "manual"  # created/edited by the user in the UI or CLI


class AgentMemory(Base):
    """One distilled, typed, user-scoped memory (#2551).

    ``user_id`` defaults to 1 (single-user deployments) — real multi-user
    scoping lands with #2554; the column exists from day one so no data
    migration is needed.

    ``expires_at`` makes memories expirable: rows past expiry stay stored
    (visible in the UI as expired) but are never injected into chat context.
    """

    __tablename__ = "agent_memories"

    # No index=True on the PK: a standalone index would duplicate the
    # primary-key index every backend already maintains (mirrors the
    # z0a1b2c3d4e5 migration, which does not create ix_agent_memories_id).
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, nullable=False, default=1, index=True)
    kind: Mapped[AgentMemoryKind] = mapped_column(
        Enum(AgentMemoryKind, values_callable=_enum_values), nullable=False, index=True
    )
    content: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[AgentMemorySource] = mapped_column(
        Enum(AgentMemorySource, values_callable=_enum_values), nullable=False
    )
    # Structured provenance: "chat_session:<id>" / "note:<id>" / None for
    # manual entries. ``source_label`` is the human-readable display form.
    source_ref: Mapped[str | None] = mapped_column(String(120), nullable=True)
    source_label: Mapped[str | None] = mapped_column(String(200), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now(), nullable=False
    )

    __table_args__ = (
        Index("ix_agent_memories_user_kind", "user_id", "kind"),
        Index("ix_agent_memories_user_expires", "user_id", "expires_at"),
        Index("ix_agent_memories_user_updated", "user_id", "updated_at"),
    )
