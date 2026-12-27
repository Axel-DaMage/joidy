from datetime import date, datetime

from database import Base
from sqlalchemy import Date, DateTime, Index, Integer, String, func, text
from sqlalchemy.orm import Mapped, mapped_column


class XPEvent(Base):
    __tablename__ = "xp_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    event_type: Mapped[str] = mapped_column(String(100), nullable=False)
    xp: Mapped[int] = mapped_column(Integer, nullable=False)
    metadata_json: Mapped[str] = mapped_column(String(500), default="{}")
    # Idempotency key (issue #1320): callers that must never double-award pass
    # a stable dedup key (e.g. "pomodoro:<uuid>", "goal:<id>"). NULL means the
    # event is not dedup-guarded; the partial unique index ignores NULLs.
    dedup_key: Mapped[str | None] = mapped_column(String(200), nullable=True)
    # Note attribution (issue #2016): indexed non-FK column populated for
    # note-scoped XP and freeze-grant rows so deletion reversal avoids a JSON
    # LIKE scan. Intentionally no FK: ledger rows outlive deleted notes.
    note_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), index=True)

    __table_args__ = (
        Index(
            "uq_xp_events_type_dedup",
            "event_type",
            "dedup_key",
            unique=True,
            postgresql_where=text("dedup_key IS NOT NULL"),
            sqlite_where=text("dedup_key IS NOT NULL"),
        ),
        Index(
            "ix_xp_events_note_id",
            "note_id",
            postgresql_where=text("note_id IS NOT NULL"),
            sqlite_where=text("note_id IS NOT NULL"),
        ),
        Index("ix_xp_events_type_created_at", "event_type", "created_at"),
    )


class StreakRecord(Base):
    __tablename__ = "streak_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    activity_date: Mapped[date] = mapped_column(Date, unique=True, nullable=False)
    xp_earned: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class UserStats(Base):
    __tablename__ = "user_stats"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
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
