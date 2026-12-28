from datetime import datetime

from database import Base
from sqlalchemy import DateTime, String, func
from sqlalchemy.orm import Mapped, mapped_column


class GoogleEventDeletion(Base):
    """Mirrored Google event still to be deleted upstream.

    The calendar task is gone by the time Google is reachable again, so the
    event id is kept here until the deletion goes through.
    """

    __tablename__ = "google_event_deletions"

    google_event_id: Mapped[str] = mapped_column(String(255), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
