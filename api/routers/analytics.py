"""Analytics router — unified dashboard + internal usage tracking (#251, #250).

``GET /analytics/dashboard`` aggregates the existing system stats, activity
time-series, mood stats, and AI usage into a single response so the frontend
analytics page can render everything with one round-trip. ``POST /analytics/track``
records a lightweight usage event from the frontend (only while the app is in
the foreground). ``GET /analytics/usage`` returns the aggregated usage summary.
"""

import asyncio
import json
from typing import Any

import httpx
from config import settings
from database import get_db
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, field_validator
from services import github_service as ghs
from services.achievement_service import MAX_METADATA_BYTES
from services.ai_status import ai_module_available
from services.analytics_service import get_overview, webhook_github_activity
from services.auth_service import get_current_user
from services.github_activity import fetch_weekly_activity
from services.http_client import http_client, internal_headers
from services.mood_service import get_mood_history, get_mood_stats
from services.stats_service import get_activity_stats, get_system_stats
from services.usage_service import (
    VALID_EVENT_TYPES,
    get_usage_summary,
    track_event,
)
from sqlalchemy.orm import Session

router = APIRouter(prefix="/analytics", tags=["analytics"])


class TrackRequest(BaseModel):
    """Schema for a usage event sent from the frontend."""

    event_type: str
    event_data: dict | None = None

    @field_validator("event_type")
    @classmethod
    def valid_type(cls, v: str) -> str:
        if v not in VALID_EVENT_TYPES:
            raise ValueError(f"event_type must be one of: {', '.join(sorted(VALID_EVENT_TYPES))}")
        return v

    @field_validator("event_data")
    @classmethod
    def event_data_is_bounded(cls, v: dict | None) -> dict | None:
        # Mirrors AchievementUnlock.metadata_is_bounded (#2274): the payload is
        # persisted verbatim in ``usage_events``, so cap its serialized size.
        if v is not None and len(json.dumps(v, default=str)) > MAX_METADATA_BYTES:
            raise ValueError(f"event_data exceeds {MAX_METADATA_BYTES} bytes")
        return v


async def _ai_usage() -> dict:
    """Fetch monthly AI usage from the ai-service (best-effort)."""
    if not await ai_module_available():
        return {"ai_enabled": False, "estimated_cost_usd": 0, "status": "disabled"}
    async with http_client(timeout=5.0) as client:
        try:
            r = await client.get(f"{settings.ai_service_url}/usage", headers=internal_headers())
            r.raise_for_status()
            data: dict = r.json()
            return data
        except httpx.HTTPError:
            return {"ai_enabled": False, "estimated_cost_usd": 0, "error": "AI service unreachable"}


def _dashboard_db_stats(db: Session, days: int, user_id: int) -> dict:
    """All sync DB aggregations for ``/dashboard`` — runs off the event loop
    (``asyncio.to_thread``) so the queries cannot starve other requests."""
    return {
        "system": get_system_stats(db, user_id),
        "activity": get_activity_stats(db, days),
        "mood_stats": get_mood_stats(db, user_id),
        "mood_history": [
            {
                "entry_date": e.entry_date.isoformat(),
                "score": e.score,
            }
            for e in get_mood_history(db, user_id, days)
        ],
        "usage": get_usage_summary(db, user_id, days),
    }


@router.get("/dashboard")
async def get_dashboard(
    days: int = Query(30, ge=1, le=366),
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Any:
    """Unified analytics dashboard: system + activity + mood + AI usage + usage summary."""
    # Sync DB aggregations run in a worker thread, concurrently with the
    # ai-service /usage fetch.
    db_stats, ai_usage = await asyncio.gather(
        asyncio.to_thread(_dashboard_db_stats, db, days, user_id),
        _ai_usage(),
    )

    return {
        "system": db_stats["system"],
        "activity": db_stats["activity"],
        "mood": {
            "stats": db_stats["mood_stats"],
            "history": db_stats["mood_history"],
        },
        "ai_usage": ai_usage,
        "usage": db_stats["usage"],
    }


@router.get("/overview")
def overview(
    days: int = Query(180, ge=1, le=366),
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Any:
    """Holistic analytics overview for the last ``days`` days (#1499)."""
    return get_overview(db, user_id, days)


@router.get("/github")
async def github_activity(
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Any:
    """Weekly GitHub activity (last 12 ISO weeks) for the analytics page.

    Read from the GitHub Events API when an account is connected (token or
    username) — no webhook needed — otherwise from webhook-recorded events.
    Kept separate from ``/overview`` so GitHub latency never blocks the page.
    """
    # Per-user GitHub credential (#2594) — stored OAuth grant wins, env
    # token remains the fallback for the bootstrap user.
    token = await asyncio.to_thread(ghs.resolve_github_token, db, user_id)
    live = await fetch_weekly_activity(token=token, user_id=user_id)
    if live is not None and live.get("available"):
        return live
    fallback = await asyncio.to_thread(webhook_github_activity, db, user_id)
    if live is not None and live.get("error"):
        # Account configured but the API failed — tell the UI why.
        fallback["error"] = live["error"]
    return fallback


@router.post("/track")
def track(
    data: TrackRequest,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Any:
    """Record a usage event from the frontend (foreground-only)."""
    event = track_event(db, user_id, data.event_type, data.event_data)
    return {"status": "ok", "id": event.id}


@router.get("/usage")
def usage(
    days: int = Query(30, ge=1, le=366),
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Any:
    """Aggregated internal usage summary for the last ``days`` days."""
    return get_usage_summary(db, user_id, days)
