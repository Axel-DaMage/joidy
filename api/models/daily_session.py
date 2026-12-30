"""Daily ritual session — one row per user-local ritual day (#1808).

The ritual day is NOT the calendar day: it rolls over at the configurable
local hour ``settings.ritual_day_cutoff_hour`` (default 04:00) so working
past midnight keeps the same session. See ``services.timezone_utils``.
"""

from datetime import date, datetime

from database import Base
from sqlalchemy import JSON, Date, DateTime, Index, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

# ``startup_status`` lifecycle: pending → in_progress → completed, with a
# ``skipped`` detour that can still transition back to in_progress/completed
# (skip today, complete later the same ritual day). Stored as a plain String;
# the valid values are asserted in services.ritual_service.
STARTUP_PENDING = "pending"
STARTUP_IN_PROGRESS = "in_progress"
STARTUP_COMPLETED = "completed"
STARTUP_SKIPPED = "skipped"
STARTUP_STATUSES = (STARTUP_PENDING, STARTUP_IN_PROGRESS, STARTUP_COMPLETED, STARTUP_SKIPPED)

CLOSE_MODE_MANUAL = "manual"
CLOSE_MODE_AUTO = "auto"
CLOSE_MODES = (CLOSE_MODE_MANUAL, CLOSE_MODE_AUTO)


class DailySession(Base):
    """State of the once-per-day Startup ritual for one ritual day."""

    __tablename__ = "daily_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    user_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    # The user-local ritual day this session belongs to (post-cutoff date).
    day: Mapped[date] = mapped_column(Date, nullable=False)
    startup_status: Mapped[str] = mapped_column(String(16), nullable=False, default=STARTUP_PENDING)
    # Resume pointer: id of the step the takeover should reopen at.
    startup_step: Mapped[str | None] = mapped_column(String(64), nullable=True)
    startup_started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    startup_completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    skipped_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    close_mode: Mapped[str | None] = mapped_column(String(8), nullable=True)
    # The day's plan: {"plan_mode": "committed"|"open", "primary_goal_id":
    # int|None, "secondary_goal_ids": [int], "light_task_ids": [int]}
    # written at Startup completion; carry-over and dropped goal ids are
    # merged in when the day is closed (#1813). The check-in step's payload
    # ({"energy": 1-5}, #1809) is merged under "checkin" by record_step and
    # survives completion. "open" mode (#2510) allows a None primary that is
    # committed later via POST /ritual/startup/plan; rows written before
    # #2510 have no plan_mode key and behave as "committed".
    plan_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    retro_line: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        # Exactly one session per user per ritual day — the hard backstop for
        # the lazy upsert in services.ritual_service: a racing insert flips
        # the flush into IntegrityError and the loser re-reads the row.
        UniqueConstraint("user_id", "day", name="uq_daily_session_user_day"),
        Index("ix_daily_sessions_day", "day"),
    )
