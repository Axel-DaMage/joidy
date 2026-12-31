from datetime import datetime

from database import Base
from sqlalchemy import DateTime, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column


class GoogleEventDeletion(Base):
    """Mirrored Google event still to be deleted upstream.

    The calendar task is gone by the time Google is reachable again, so the
    event id is kept here until the deletion goes through. ``user_id``
    records which tenant's Google grant the deletion replays against
    (#2594); ``google_event_id`` stays the sole PK because iCal UIDs are
    globally unique.
    """

    __tablename__ = "google_event_deletions"

    google_event_id: Mapped[str] = mapped_column(String(255), primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, default=1, nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
