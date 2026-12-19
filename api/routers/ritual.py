"""Daily Startup ("Arranque") ritual endpoints (#1808, epic #1807).

Server-side once-per-ritual-day state. The ritual day rolls over at the
configurable local hour ``ritual_day_cutoff_hour`` (default 04:00), not at
midnight — see ``services.timezone_utils.get_ritual_day``.
"""

from datetime import date

from database import get_db
from fastapi import APIRouter, Depends
from models.daily_session import DailySession
from pydantic import BaseModel, Field
from services import ritual_service
from services.auth_service import get_current_user
from sqlalchemy.orm import Session

router = APIRouter(prefix="/ritual", tags=["ritual"])


class StartupStepPayload(BaseModel):
    """Resume pointer — the step id the takeover should reopen at."""

    step: str = Field(min_length=1, max_length=64, pattern=r"^[a-z0-9_-]+$")


class PlanPayload(BaseModel):
    """The day's plan: 1 primary + N secondary goals + light tasks."""

    primary_goal_id: int
    secondary_goal_ids: list[int] = Field(default_factory=list)
    light_task_ids: list[int] = Field(default_factory=list)


class CompletePayload(BaseModel):
    plan: PlanPayload


class ClosePayload(BaseModel):
    """Optional close payload. ``day`` defaults to the current ritual day;
    passing an earlier day's date resolves that session (Startup step 0)."""

    day: date | None = None
    retro_line: str | None = Field(default=None, max_length=500)
    carry_over_goal_ids: list[int] | None = None
    dropped_goal_ids: list[int] | None = None


def _iso(value) -> str | None:
    return value.isoformat() if value else None


def _serialize_session(session: DailySession) -> dict:
    return {
        "id": session.id,
        "user_id": session.user_id,
        "day": session.day.isoformat(),
        "startup_status": session.startup_status,
        "startup_step": session.startup_step,
        "startup_started_at": _iso(session.startup_started_at),
        "startup_completed_at": _iso(session.startup_completed_at),
        "skipped_at": _iso(session.skipped_at),
        "closed_at": _iso(session.closed_at),
        "close_mode": session.close_mode,
        "plan": session.plan_json,
        "retro_line": session.retro_line,
        "created_at": _iso(session.created_at),
        "updated_at": _iso(session.updated_at),
    }


@router.get("/today")
def get_today(
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
):
    """Current ritual day's session (created lazily), the applicable Startup
    steps, and whether the previous day's session is still open."""
    session, previous_open, ritual_day = ritual_service.get_today_state(db, user_id)
    return {
        "session": _serialize_session(session),
        "ritual_day": ritual_day.isoformat(),
        "cutoff_hour": ritual_service.cutoff_hour(),
        "startup_lock_enabled": ritual_service.startup_lock_enabled(db),
        "steps": list(ritual_service.applicable_steps(previous_open)),
        "yesterday_open": previous_open is not None,
        "previous_session": _serialize_session(previous_open) if previous_open is not None else None,
    }


@router.post("/startup/step")
def startup_step(
    payload: StartupStepPayload,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
):
    """Persist step progress so a reload or a second device resumes in place."""
    return _serialize_session(ritual_service.record_step(db, user_id, payload.step))


@router.post("/startup/complete")
def startup_complete(
    payload: CompletePayload,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
):
    """Complete today's Startup. Idempotent; the plan is validated
    server-side (primary goal required, all goals must be plannable)."""
    session = ritual_service.complete_startup(
        db,
        user_id,
        payload.plan.primary_goal_id,
        payload.plan.secondary_goal_ids,
        payload.plan.light_task_ids,
    )
    return _serialize_session(session)


@router.post("/startup/skip")
def startup_skip(
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
):
    """Skip today — unlocks the app; the Startup can still be completed
    later the same ritual day."""
    return _serialize_session(ritual_service.skip_startup(db, user_id))


@router.post("/close")
def close_day(
    payload: ClosePayload | None = None,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
):
    """Close a ritual day. Today's close is ``close_mode=manual``; passing a
    past ``day`` resolves that still-open session with ``close_mode=auto``
    (the Startup step-0 path). Idempotent."""
    payload = payload or ClosePayload()
    session = ritual_service.close_session(
        db,
        user_id,
        day=payload.day,
        retro_line=payload.retro_line,
        carry_over_goal_ids=payload.carry_over_goal_ids,
        dropped_goal_ids=payload.dropped_goal_ids,
    )
    return _serialize_session(session)
