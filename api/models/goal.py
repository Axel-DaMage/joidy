from datetime import date, datetime
from enum import Enum as PyEnum
from typing import TYPE_CHECKING

from database import Base
from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

if TYPE_CHECKING:
    from models.note import Note, Tag


class GoalTemporality(str, PyEnum):
    DAILY = "DAILY"
    WEEKLY = "WEEKLY"
    MONTHLY = "MONTHLY"
    ANNUAL = "ANNUAL"
    ONEOFF = "ONEOFF"


class GoalMeasurement(str, PyEnum):
    COUNT = "COUNT"
    BOOLEAN = "BOOLEAN"
    PERCENT = "PERCENT"


class GoalState(str, PyEnum):
    INBOX = "INBOX"
    ACTIVE = "ACTIVE"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    PAUSED = "PAUSED"
    CANCELLED = "CANCELLED"


class GoalContext(str, PyEnum):
    """Energy/context slot for execution-mode queues (#1197).

    ANY tasks appear in every queue; MORNING/NIGHT tasks only in their slot.
    """

    ANY = "ANY"
    MORNING = "MORNING"
    NIGHT = "NIGHT"


class GoalFailConfig(str, PyEnum):
    STATIC = "STATIC"
    ROLLOVER = "ROLLOVER"
    SNOWBALL = "SNOWBALL"


class Goal(Base):
    __tablename__ = "goals"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    # Tenant owner (epic #2554, phase 3 — #2592). Existing rows backfilled to
    # the bootstrap admin (id=1); every query filters on the authenticated
    # user. Not a FK — same convention as the other user-scoped tables.
    user_id: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="")

    temporality: Mapped[GoalTemporality] = mapped_column(Enum(GoalTemporality), default=GoalTemporality.DAILY)
    context: Mapped[GoalContext] = mapped_column(
        Enum(GoalContext), default=GoalContext.ANY, server_default=GoalContext.ANY.value, index=True
    )
    measurement_type: Mapped[GoalMeasurement] = mapped_column(Enum(GoalMeasurement), default=GoalMeasurement.COUNT)

    target_value: Mapped[float] = mapped_column(Float, default=1.0)
    current_value: Mapped[float] = mapped_column(Float, default=0.0)
    max_assignment_days: Mapped[int | None] = mapped_column(Integer, nullable=True)

    state: Mapped[GoalState] = mapped_column(Enum(GoalState), default=GoalState.ACTIVE)
    fail_config: Mapped[GoalFailConfig] = mapped_column(Enum(GoalFailConfig), default=GoalFailConfig.STATIC)
    fail_emoji: Mapped[str] = mapped_column(String(20), default="🔴")
    color: Mapped[str] = mapped_column(String(20), default="#c8a96e")
    theme: Mapped[str] = mapped_column(String(20), default="solid")

    note_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("notes.id", ondelete="SET NULL"), nullable=True)
    tag_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("tags.id", ondelete="SET NULL"), nullable=True)

    parent_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("goals.id", ondelete="SET NULL"), nullable=True)

    pending_removal: Mapped[bool] = mapped_column(Boolean, default=False)

    # Higher number = higher priority (0 = no explicit priority). Sorted DESC
    # in every goal listing, after is_completed and before created_at (#1097).
    priority: Mapped[int] = mapped_column(Integer, default=0)

    is_completed: Mapped[bool] = mapped_column(Boolean, default=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    source_path: Mapped[str | None] = mapped_column(String(1000), nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())

    tag: Mapped["Tag | None"] = relationship("Tag")
    note: Mapped["Note | None"] = relationship("Note")
    day_checks: Mapped[list["GoalDayCheck"]] = relationship(
        "GoalDayCheck",
        back_populates="goal",
        cascade="all, delete-orphan",
        order_by="GoalDayCheck.check_date",
    )

    __table_args__ = (
        # PostgreSQL does not auto-create indexes on FKs. These cover the
        # common hierarchy/join/filter paths (#403).
        Index("ix_goals_parent_id", "parent_id"),
        Index("ix_goals_note_id", "note_id"),
        Index("ix_goals_tag_id", "tag_id"),
        Index("ix_goals_state", "state"),
        # get_completed_since filters on completed_at (#1524).
        Index("ix_goals_completed_at", "completed_at"),
        # Per-user scoping (#2592).
        Index("ix_goals_user_id", "user_id"),
    )


class GoalDayCheck(Base):
    """Per-goal, per-day "done for today" marker (#2518).

    Mirrors the streak check-in contract: one row per (goal, local day key)
    acknowledging the goal was handled today. It is deliberately orthogonal
    to goal measurement — checking off does NOT mutate ``progress_pct``,
    ``current_value`` or ``state`` — and awards no XP in v1 (#1828).
    """

    __tablename__ = "goal_day_checks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    goal_id: Mapped[int] = mapped_column(Integer, ForeignKey("goals.id", ondelete="CASCADE"), nullable=False)
    # Single-user app (user_id=1) like the other user-scoped tables; kept as a
    # column so the day-checks list query stays per-user if multi-user lands.
    user_id: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    # Local day key (YYYY-MM-DD as a DATE) — same convention as streak
    # check-ins: the client sends its localDayKey; the server default is the
    # logical (cutoff-aware) today (#1306, #1818).
    check_date: Mapped[date] = mapped_column(Date, nullable=False)
    checked_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    # Who wrote the check: 'manual' (user tap) | 'ritual' | 'system'.
    source: Mapped[str] = mapped_column(String(20), default="manual")

    goal: Mapped["Goal"] = relationship("Goal", back_populates="day_checks")

    __table_args__ = (
        UniqueConstraint("goal_id", "check_date", name="uq_goal_day_check_date"),
        Index("ix_goal_day_checks_user_date", "user_id", "check_date"),
        Index("ix_goal_day_checks_goal_id", "goal_id"),
    )
