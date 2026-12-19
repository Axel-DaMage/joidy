from database import Base
from sqlalchemy import (
    Boolean,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import relationship


class PersonalStreak(Base):
    __tablename__ = "personal_streaks"

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String, nullable=False)
    emoji = Column(String, default="🔥")
    icon = Column(String, default="")  # Lucide icon name (alternative to emoji)
    description = Column(String, default="")
    color = Column(String, default="")
    theme = Column(String, default="solid")  # 'solid' | 'gradient' | 'glow' | 'minimal'
    category = Column(String, default="general")  # general, salud, estudio, fitness, creatividad, habito, trabajo
    start_date = Column(Date, nullable=True)
    target_date = Column(Date, nullable=True)  # Optional goal date
    offset = Column(Integer, default=0)  # For migrating streaks from other apps
    frequency = Column(String, default="daily")  # 'daily' | 'every_n'
    frequency_days = Column(Integer, default=1)  # Every N days (1 = daily)
    snowball_mode = Column(Boolean, default=False)  # True = streak never fails/resets on missed days
    is_system = Column(Boolean, default=False)  # System-managed (e.g. daily_ritual): router guards apply
    system_key = Column(String, nullable=True)  # Unique identity for system streaks ('daily_ritual', ...)
    is_archived = Column(Boolean, default=False)
    best_streak = Column(Integer, default=0)  # Historical record
    total_checkins = Column(Integer, default=0)  # Accumulated check-in count
    freeze_count = Column(Integer, default=0)  # Available shields
    freeze_used = Column(Integer, default=0)  # Shields used
    created_at = Column(DateTime, default=func.now())

    checkins = relationship(
        "StreakCheckIn",
        back_populates="streak",
        cascade="all, delete-orphan",
        order_by="StreakCheckIn.check_date",
    )

    __table_args__ = (
        # list_streaks filters on is_archived and category on every request (#403).
        Index("ix_personal_streaks_is_archived", "is_archived"),
        Index("ix_personal_streaks_category", "category"),
        # Exactly one row per system_key (system streaks like 'daily_ritual').
        Index("uq_personal_streaks_system_key", "system_key", unique=True),
        Index("ix_personal_streaks_active", "id", postgresql_where=(is_archived == False)),  # noqa: E712 -- SQLAlchemy partial-index predicate requires ==
    )


class StreakCheckIn(Base):
    __tablename__ = "streak_checkins"

    id = Column(Integer, primary_key=True, autoincrement=True)
    streak_id = Column(Integer, ForeignKey("personal_streaks.id", ondelete="CASCADE"), nullable=False)
    check_date = Column(Date, nullable=False)
    note = Column(String, default="")
    mood = Column(Integer, nullable=True)  # 1-5
    # Manual per-day miss (#1901): the day was explicitly marked as failed —
    # it is NOT a check-in (excluded from streak math and check-in counts) but
    # it resolves the day's pending check-in so reminders stop nagging.
    failed = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime, default=func.now())

    streak = relationship("PersonalStreak", back_populates="checkins")

    __table_args__ = (
        UniqueConstraint("streak_id", "check_date", name="uq_streak_checkin_date"),
        Index("ix_streak_checkins_query", "streak_id", "check_date"),
    )
