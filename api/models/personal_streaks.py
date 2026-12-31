from datetime import date, datetime

from database import Base
from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship


class PersonalStreak(Base):
    __tablename__ = "personal_streaks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    # Owner (#2593): pre-multi-user rows backfill to the bootstrap admin.
    user_id: Mapped[int] = mapped_column(Integer, nullable=False, default=1, index=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    emoji: Mapped[str | None] = mapped_column(String, default="🔥")
    icon: Mapped[str | None] = mapped_column(String, default="")  # Lucide icon name (alternative to emoji)
    description: Mapped[str | None] = mapped_column(String, default="")
    color: Mapped[str | None] = mapped_column(String, default="")
    theme: Mapped[str | None] = mapped_column(String, default="solid")  # 'solid' | 'gradient' | 'glow' | 'minimal'
    category: Mapped[str | None] = mapped_column(
        String, default="general"
    )  # general, salud, estudio, fitness, creatividad, habito, trabajo
    start_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    target_date: Mapped[date | None] = mapped_column(Date, nullable=True)  # Optional goal date
    offset: Mapped[int] = mapped_column(Integer, default=0)  # For migrating streaks from other apps
    frequency: Mapped[str] = mapped_column(String, default="daily")  # 'daily' | 'every_n'
    frequency_days: Mapped[int] = mapped_column(Integer, default=1)  # Every N days (1 = daily)
    snowball_mode: Mapped[bool] = mapped_column(
        Boolean, default=False
    )  # True = streak never fails/resets on missed days
    is_system: Mapped[bool] = mapped_column(
        Boolean, default=False
    )  # System-managed (e.g. daily_ritual): router guards apply
    system_key: Mapped[str | None] = mapped_column(
        String, nullable=True
    )  # Unique identity for system streaks ('daily_ritual', ...)
    is_archived: Mapped[bool] = mapped_column(Boolean, default=False)
    best_streak: Mapped[int] = mapped_column(Integer, default=0)  # Historical record
    total_checkins: Mapped[int] = mapped_column(Integer, default=0)  # Accumulated check-in count
    freeze_count: Mapped[int] = mapped_column(Integer, default=0)  # Available shields
    freeze_used: Mapped[int] = mapped_column(Integer, default=0)  # Shields used
    created_at: Mapped[datetime | None] = mapped_column(DateTime, default=func.now())

    checkins: Mapped[list["StreakCheckIn"]] = relationship(
        "StreakCheckIn",
        back_populates="streak",
        cascade="all, delete-orphan",
        order_by="StreakCheckIn.check_date",
    )

    __table_args__ = (
        # list_streaks filters on is_archived and category on every request (#403).
        Index("ix_personal_streaks_is_archived", "is_archived"),
        Index("ix_personal_streaks_category", "category"),
        # Exactly one row per (user, system_key) (#2593): each account gets
        # its own system streaks like 'daily_ritual'. NULL system_key rows
        # never conflict — PG treats NULLs as distinct, same as before.
        Index("uq_personal_streaks_user_system_key", "user_id", "system_key", unique=True),
        Index("ix_personal_streaks_active", "id", postgresql_where=(is_archived == False)),  # noqa: E712 -- SQLAlchemy partial-index predicate requires ==
    )


class StreakCheckIn(Base):
    __tablename__ = "streak_checkins"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    # Denormalized owner (#2593): scoped reads/deletes never join back
    # through personal_streaks — same convention as note_tags (#2591).
    user_id: Mapped[int] = mapped_column(Integer, nullable=False, default=1, index=True)
    streak_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("personal_streaks.id", ondelete="CASCADE"), nullable=False
    )
    check_date: Mapped[date] = mapped_column(Date, nullable=False)
    note: Mapped[str | None] = mapped_column(String, default="")
    mood: Mapped[int | None] = mapped_column(Integer, nullable=True)  # 1-5
    # Manual per-day miss (#1901): the day was explicitly marked as failed —
    # it is NOT a check-in (excluded from streak math and check-in counts) but
    # it resolves the day's pending check-in so reminders stop nagging.
    failed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime | None] = mapped_column(DateTime, default=func.now())

    streak: Mapped["PersonalStreak"] = relationship("PersonalStreak", back_populates="checkins")

    __table_args__ = (
        UniqueConstraint("streak_id", "check_date", name="uq_streak_checkin_date"),
        Index("ix_streak_checkins_query", "streak_id", "check_date"),
    )
