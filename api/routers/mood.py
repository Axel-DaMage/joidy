from datetime import datetime
from typing import Any
from uuid import UUID

from database import get_db
from fastapi import APIRouter, Depends, Query
from models.mood_entry import MoodEntry
from pydantic import BaseModel, Field, field_validator
from services.auth_service import get_current_user
from services.client_sync import ENDPOINT_MOOD_CREATE, find_replay, store_replay
from services.mood_service import (
    create_or_update_mood,
    get_mood_history,
    get_mood_stats,
    get_today_mood,
)
from services.sync_service import to_utc_naive
from sqlalchemy.orm import Session

router = APIRouter(prefix="/mood", tags=["mood"])


class MoodCreate(BaseModel):
    """Schema for creating/updating today's mood."""

    score: int
    note: str | None = Field(default=None, max_length=500)  # bound note size (#1321)
    # Optional idempotency key (#2793): replaying a POST with the same
    # (user, endpoint, key) returns the stored first response instead of
    # writing twice.
    client_request_id: UUID | None = None

    @field_validator("score")
    @classmethod
    def score_range(cls, v: int) -> int:
        if v < 1 or v > 5:
            raise ValueError("score must be between 1 and 5")
        return v


def _serialize_mood(entry: MoodEntry) -> dict:
    return {
        "id": entry.id,
        "user_id": entry.user_id,
        "score": entry.score,
        "note": entry.note,
        "entry_date": entry.entry_date.isoformat(),
        "created_at": entry.created_at.isoformat() if entry.created_at else None,
        "updated_at": entry.updated_at.isoformat() if entry.updated_at else None,
    }


@router.post("/")
def create_mood(
    data: MoodCreate,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Any:
    """Create or update today's mood entry."""
    if data.client_request_id is not None:
        replay = find_replay(
            db,
            user_id=user_id,
            endpoint=ENDPOINT_MOOD_CREATE,
            client_request_id=str(data.client_request_id),
        )
        if replay is not None:
            return replay
    entry = create_or_update_mood(db, user_id, data.score, data.note)
    response = _serialize_mood(entry)
    if data.client_request_id is not None:
        winner = store_replay(
            db,
            user_id=user_id,
            endpoint=ENDPOINT_MOOD_CREATE,
            client_request_id=str(data.client_request_id),
            entity_type="mood_entry",
            entity_id=entry.id,
            response=response,
        )
        if winner is not None:
            return winner
    return response


@router.get("/today")
def get_today(
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Any:
    """Get today's mood entry, or null if not yet recorded."""
    entry = get_today_mood(db, user_id)
    if not entry:
        return None
    return _serialize_mood(entry)


@router.get("/history")
def get_history(
    days: int = Query(30, ge=1, le=366),
    updated_since: datetime | None = Query(None),
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Any:
    """Get mood history for the last N days (oldest → newest).

    ``updated_since`` (ISO-8601, inclusive) turns this into the incremental
    sync pull (#2793): the ``days`` window is dropped and every entry
    changed since the cursor is returned, oldest→newest by ``updated_at``.
    """
    entries = get_mood_history(db, user_id, days, to_utc_naive(updated_since))
    return [_serialize_mood(e) for e in entries]


@router.get("/stats")
def get_stats(
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Any:
    """Get mood statistics: average, streak, total entries, notes correlation."""
    return get_mood_stats(db, user_id)
