import json
from datetime import date, datetime
from typing import Any

from database import Base
from sqlalchemy import Date, DateTime, Index, Integer, String, Text, UniqueConstraint, event, func, text
from sqlalchemy.orm import Mapped, mapped_column


class XPEvent(Base):
    __tablename__ = "xp_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    # Owner of the award (#2593): pre-multi-user rows backfill to the
    # bootstrap admin (user_id=1) via server_default — same convention as
    # the notes domain (#2591).
    user_id: Mapped[int] = mapped_column(Integer, nullable=False, default=1, index=True)
    event_type: Mapped[str] = mapped_column(String(100), nullable=False)
    xp: Mapped[int] = mapped_column(Integer, nullable=False)
    # Text, not String(500) (#2141): callers stuff arbitrary metadata in here
    # (e.g. a 500-char CalendarTask.title plus JSON overhead > 500 chars),
    # which used to raise StringDataRightTruncation → 500 on Postgres.
    metadata_json: Mapped[str] = mapped_column(Text, default="{}")
    # Idempotency key (issue #1320): callers that must never double-award pass
    # a stable dedup key (e.g. "pomodoro:<uuid>", "goal:<id>"). NULL means the
    # event is not dedup-guarded; the partial unique index ignores NULLs.
    dedup_key: Mapped[str | None] = mapped_column(String(200), nullable=True)
    # Note attribution (#2016): populated on insert from
    # ``metadata_json.note_id`` so XP reversal on note delete filters an
    # indexed column instead of LIKE-scanning the JSON text. Plain indexed
    # column, no FK — ledger rows must keep their attribution after the note
    # is gone (a ``note_deleted`` row references a dead note by design).
    note_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), index=True)

    __table_args__ = (
        # Idempotency keys are per-user (#2593): two accounts may consume
        # the same dedup_key (e.g. the same ritual day) independently.
        Index(
            "uq_xp_events_type_dedup",
            "user_id",
            "event_type",
            "dedup_key",
            unique=True,
            postgresql_where=text("dedup_key IS NOT NULL"),
            sqlite_where=text("dedup_key IS NOT NULL"),
        ),
        # Ledger queries filter on event_type and order/range on created_at
        # (#2019) — the standalone created_at index cannot serve the filter.
        Index("ix_xp_events_type_created", "event_type", "created_at"),
    )


@event.listens_for(XPEvent, "before_insert")
def _xp_event_note_id_from_metadata(_mapper: Any, _connection: Any, target: XPEvent) -> None:
    """Copy ``metadata_json.note_id`` into the indexed ``note_id`` column.

    Single funnel (#2016): every writer — ``process_event``, the attributed
    follow-on rows (daily bonus, streak milestones, freeze grants) and the
    note-service ledger entries — gets the column populated without each
    call site remembering to set it.
    """
    if target.note_id is not None:
        return
    try:
        metadata = json.loads(target.metadata_json or "{}")
    except (TypeError, ValueError):
        return
    note_id = metadata.get("note_id") if isinstance(metadata, dict) else None
    if isinstance(note_id, int) and not isinstance(note_id, bool):
        target.note_id = note_id


class StreakRecord(Base):
    __tablename__ = "streak_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    user_id: Mapped[int] = mapped_column(Integer, nullable=False, default=1, index=True)
    # One activity row per user per day (#2593) — was globally unique.
    activity_date: Mapped[date] = mapped_column(Date, nullable=False)
    xp_earned: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    __table_args__ = (UniqueConstraint("user_id", "activity_date", name="uq_streak_records_user_date"),)


class UserStats(Base):
    __tablename__ = "user_stats"

    # One row per user (#2593) — was the id=1 singleton. ``user_id`` is the
    # unique owner key; ``id`` stays an ordinary autoincrement PK so rows
    # for later users never collide with the legacy id=1 row.
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, nullable=False, default=1, index=True)
    total_xp: Mapped[int] = mapped_column(Integer, default=0)
    current_streak: Mapped[int] = mapped_column(Integer, default=0)
    longest_streak: Mapped[int] = mapped_column(Integer, default=0)
    plant_stage: Mapped[int] = mapped_column(Integer, default=0)
    # Geometric 1–100 level derived from total_xp (#1828). Denormalized so
    # clients never recompute the curve; the migration backfills it from
    # total_xp and process_event keeps it in sync on every award.
    level: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    # Global streak-freeze instrumentation (#1828): stock / lifetime earned /
    # lifetime consumed. Earned at global streak milestones, auto-consumed
    # when a gap would otherwise break the streak (or spent manually via
    # POST /gamification/streak/freeze). Per-streak shields on
    # PersonalStreak are a separate mechanism — these are the global ones.
    streak_freezes: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    streak_freezes_earned: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    streak_freezes_used: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    last_activity_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())

    __table_args__ = (UniqueConstraint("user_id", name="uq_user_stats_user_id"),)
