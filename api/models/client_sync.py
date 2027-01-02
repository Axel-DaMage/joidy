# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Client-sync persistence models (#2793).

Additive tables for the offline-first sync contract: ``sync_tombstones``
records hard deletions so clients learn about them on incremental pull, and
``client_idempotency`` stores per-key responses so retried POSTs never
duplicate an entity.
"""

from datetime import datetime

from database import Base
from sqlalchemy import DateTime, Index, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column


class SyncTombstone(Base):
    """Deletion record a sync client replays on its next pull.

    Entity rows stay hard-deleted — the tombstone only carries the
    identifiers a client needs to drop its local copy. ``deleted_by``
    records which surface removed the row (``api``, ``vault``, ``inbox``).
    """

    __tablename__ = "sync_tombstones"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    # Owner of the deleted row — tombstones are per-tenant like the
    # entities they describe (#2554 convention, not a FK).
    user_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    entity_type: Mapped[str] = mapped_column(String(50), nullable=False)
    entity_id: Mapped[int] = mapped_column(Integer, nullable=False)
    deleted_by: Mapped[str] = mapped_column(String(50), nullable=False, default="api")
    deleted_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    __table_args__ = (
        # Incremental pull filters on (user_id, deleted_at >= since) and
        # pages in ascending deleted_at order.
        Index("ix_sync_tombstones_pull", "user_id", "deleted_at"),
        # Entity-keyed lookups (dedup checks, per-entity delete filters).
        Index("ix_sync_tombstones_entity", "entity_type", "entity_id"),
    )


class ClientIdempotency(Base):
    """Stored response for a client-supplied idempotency key.

    Scoped per (user, endpoint, client_request_id): a retried POST replays
    the recorded payload instead of creating a second entity. Follows the
    ``client_session_id`` precedent on focus sessions, generalized to a
    table so any write endpoint can opt in without schema churn (#2793).
    """

    __tablename__ = "client_idempotency"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    user_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    # Logical route the key was minted against (e.g. "POST /notes/") — the
    # same UUID on a different endpoint is a different request.
    endpoint: Mapped[str] = mapped_column(String(100), nullable=False)
    client_request_id: Mapped[str] = mapped_column(String(64), nullable=False)
    # Entity reference for observability/cleanup joins.
    entity_type: Mapped[str | None] = mapped_column(String(50), nullable=True)
    entity_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Serialized response body replayed verbatim on key reuse.
    response_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    __table_args__ = (
        # The backstop for the select-then-insert replay check — a racing
        # duplicate insert loses to the constraint and replays the winner.
        UniqueConstraint("user_id", "endpoint", "client_request_id", name="uq_client_idempotency_key"),
    )
