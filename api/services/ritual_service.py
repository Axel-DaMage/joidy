"""Daily ritual session service (#1808, epic #1807).

Holds the once-per-ritual-day Startup state server-side so the ritual runs
exactly once per day across devices, reboots, tab closes and AFK. All day
boundaries use the ritual day (``get_ritual_day`` — a configurable local
cutoff hour, default 04:00), not the calendar day.

Close semantics (#1813): closing the current ritual day is ``manual``; any
past session still open is resolved with ``close_mode=auto`` — either
eagerly in bulk (sessions older than yesterday) or lazily when the Startup
step 0 resolves yesterday.
"""

import logging
from datetime import UTC, date, datetime, timedelta

from fastapi import HTTPException
from models.daily_session import (
    CLOSE_MODE_AUTO,
    CLOSE_MODE_MANUAL,
    STARTUP_COMPLETED,
    STARTUP_IN_PROGRESS,
    STARTUP_PENDING,
    STARTUP_SKIPPED,
    DailySession,
)
from models.goal import Goal, GoalState
from services.timezone_utils import get_ritual_cutoff_hour, get_ritual_day
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

# Canonical Startup step ids in pipeline order (#1807). The frontend owns
# per-step applicability (``isApplicable(ctx)``); the API reports the full
# order minus ``close_yesterday`` when no previous session is left open.
STEP_CLOSE_YESTERDAY = "close_yesterday"
RITUAL_STEPS: tuple[str, ...] = (
    STEP_CLOSE_YESTERDAY,
    "checkin",
    "empty",
    "choose",
    "schedule",
    "launch",
)

# Goal states that may be planned for a ritual day. Terminal states
# (completed/failed/cancelled) are rejected on Startup completion.
_PLANNABLE_GOAL_STATES = (GoalState.INBOX, GoalState.ACTIVE, GoalState.PAUSED)


def _get_session(db: Session, user_id: int, day: date) -> DailySession | None:
    return db.query(DailySession).filter(DailySession.user_id == user_id, DailySession.day == day).first()


def get_or_create_session(db: Session, user_id: int, day: date) -> DailySession:
    """Return the session for ``day``, creating it if missing.

    Exactly-once under concurrency: the ``uq_daily_session_user_day``
    constraint is the backstop — a losing insert flips the flush into
    ``IntegrityError``, which we translate into re-reading the winner's row.

    Must be called before any other pending writes in the caller's
    transaction: the conflict path issues ``db.rollback()``.
    """
    session = _get_session(db, user_id, day)
    if session is not None:
        return session
    session = DailySession(user_id=user_id, day=day, startup_status=STARTUP_PENDING)
    db.add(session)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        session = _get_session(db, user_id, day)
        if session is None:
            # Constraint fired but the row is not there — not a plain
            # duplicate-day conflict; surface the real error.
            raise
    return session


def _bulk_auto_close_stale(db: Session, user_id: int, ritual_day: date) -> int:
    """Close still-open sessions older than yesterday with close_mode=auto.

    Sessions older than the previous ritual day are never resolved
    interactively — they are sealed in bulk (carry over by default, #1813)
    instead of prompting once per missed day.
    """
    cutoff = ritual_day - timedelta(days=1)
    stale = (
        db.query(DailySession)
        .filter(
            DailySession.user_id == user_id,
            DailySession.day < cutoff,
            DailySession.closed_at.is_(None),
        )
        .all()
    )
    now = datetime.now(UTC)
    for session in stale:
        session.closed_at = now
        session.close_mode = CLOSE_MODE_AUTO
    if stale:
        logger.info("Auto-closed %d stale ritual session(s) for user %s", len(stale), user_id)
    return len(stale)


def _today_with_housekeeping(db: Session, user_id: int) -> DailySession:
    """Return today's session (lazily created) after bulk auto-closing stale ones."""
    session = get_or_create_session(db, user_id, get_ritual_day())
    _bulk_auto_close_stale(db, user_id, session.day)
    return session


def get_today_state(db: Session, user_id: int) -> tuple[DailySession, DailySession | None, date]:
    """Return ``(today's session, previous open session | None, ritual_day)``.

    Lazily creates today's row and bulk auto-closes stale open sessions. The
    previous ritual day's session is reported while still open so the UI can
    run Startup step 0 (carry over / drop, #1813).
    """
    session = _today_with_housekeeping(db, user_id)
    ritual_day = session.day
    yesterday = _get_session(db, user_id, ritual_day - timedelta(days=1))
    previous_open = yesterday if yesterday is not None and yesterday.closed_at is None else None
    db.commit()
    db.refresh(session)
    if previous_open is not None:
        db.refresh(previous_open)
    return session, previous_open, ritual_day


def applicable_steps(previous_open: DailySession | None) -> tuple[str, ...]:
    """Ordered Startup step ids the backend already knows are applicable."""
    if previous_open is None:
        return tuple(s for s in RITUAL_STEPS if s != STEP_CLOSE_YESTERDAY)
    return RITUAL_STEPS


def record_step(db: Session, user_id: int, step: str) -> DailySession:
    """Persist the resume pointer for today's Startup (idempotent).

    A completed Startup is terminal — later step writes are a no-op so two
    devices cannot regress a finished ritual. From ``pending`` or ``skipped``
    the session moves (back) to ``in_progress``.
    """
    session = _today_with_housekeeping(db, user_id)
    if session.startup_status != STARTUP_COMPLETED:
        if session.startup_status != STARTUP_IN_PROGRESS:
            session.startup_status = STARTUP_IN_PROGRESS
        if session.startup_started_at is None:
            session.startup_started_at = datetime.now(UTC)
        session.startup_step = step
    db.commit()
    db.refresh(session)
    return session


def _dedupe_ids(ids: list[int]) -> list[int]:
    return list(dict.fromkeys(ids))


def _validate_plan(
    db: Session,
    primary_goal_id: int,
    secondary_goal_ids: list[int],
    light_task_ids: list[int],
) -> dict:
    """Validate the chosen plan server-side and return its normalized shape.

    Every referenced goal must exist and be in a plannable (non-terminal)
    state — the ritual cannot complete on goals that no longer exist.
    """
    secondary = [g for g in _dedupe_ids(secondary_goal_ids) if g != primary_goal_id]
    light = _dedupe_ids(light_task_ids)
    goal_ids = {primary_goal_id, *secondary, *light}
    goals = {g.id: g for g in db.query(Goal).filter(Goal.id.in_(goal_ids)).all()}
    for goal_id in goal_ids:
        goal = goals.get(goal_id)
        if goal is None:
            raise HTTPException(status_code=422, detail=f"Goal {goal_id} does not exist")
        if goal.state not in _PLANNABLE_GOAL_STATES:
            raise HTTPException(
                status_code=422,
                detail=f"Goal {goal_id} is not plannable (state={goal.state.value})",
            )
    return {
        "primary_goal_id": primary_goal_id,
        "secondary_goal_ids": secondary,
        "light_task_ids": light,
    }


def complete_startup(
    db: Session,
    user_id: int,
    primary_goal_id: int,
    secondary_goal_ids: list[int],
    light_task_ids: list[int],
) -> DailySession:
    """Mark today's Startup completed (idempotent).

    Server-side completion conditions: a primary goal is required and every
    referenced goal must exist in a plannable state. ``skipped → completed``
    is allowed within the same ritual day — never after, because this only
    ever touches today's session.
    """
    session = _today_with_housekeeping(db, user_id)
    if session.startup_status != STARTUP_COMPLETED:
        plan = _validate_plan(db, primary_goal_id, secondary_goal_ids, light_task_ids)
        now = datetime.now(UTC)
        session.startup_status = STARTUP_COMPLETED
        session.startup_step = RITUAL_STEPS[-1]
        session.startup_completed_at = now
        if session.startup_started_at is None:
            session.startup_started_at = now
        session.plan_json = plan
    db.commit()
    db.refresh(session)
    # Hook point (#1815/#1816): check in the ``daily_ritual`` system streak
    # and award ``ritual_startup_completed`` XP here — both dedup-keyed per
    # ritual day so retries and second devices stay exactly-once.
    return session


def skip_startup(db: Session, user_id: int) -> DailySession:
    """Mark today's Startup skipped (idempotent).

    Skipping unlocks the app; the Startup can still be completed later the
    same ritual day (``skipped → completed``). ``skipped_at`` is kept when
    the user resumes — it records that the skip happened.
    """
    session = _today_with_housekeeping(db, user_id)
    if session.startup_status not in (STARTUP_COMPLETED, STARTUP_SKIPPED):
        session.startup_status = STARTUP_SKIPPED
        session.skipped_at = datetime.now(UTC)
    db.commit()
    db.refresh(session)
    return session


def close_session(
    db: Session,
    user_id: int,
    day: date | None = None,
    retro_line: str | None = None,
    carry_over_goal_ids: list[int] | None = None,
    dropped_goal_ids: list[int] | None = None,
) -> DailySession:
    """Close a ritual day's session (idempotent).

    ``day`` defaults to the current ritual day → ``close_mode=manual`` (#1813).
    Closing an explicit past day (the Startup step-0 resolution) records
    ``close_mode=auto`` — no close XP applies there. ``carry_over_goal_ids``
    / ``dropped_goal_ids`` are merged into ``plan_json`` so the next
    shortlist (#1810) can pick up the carry-over.
    """
    ritual_day = get_ritual_day()
    target_day = ritual_day if day is None else day
    if target_day > ritual_day:
        raise HTTPException(status_code=422, detail="Cannot close a future ritual day")
    if target_day == ritual_day:
        session = get_or_create_session(db, user_id, target_day)
        _bulk_auto_close_stale(db, user_id, ritual_day)
    else:
        past = _get_session(db, user_id, target_day)
        if past is None:
            raise HTTPException(status_code=404, detail="No ritual session for that day")
        session = past
    if session.closed_at is None:
        session.closed_at = datetime.now(UTC)
        session.close_mode = CLOSE_MODE_MANUAL if target_day == ritual_day else CLOSE_MODE_AUTO
    if retro_line is not None:
        session.retro_line = retro_line
    if carry_over_goal_ids is not None or dropped_goal_ids is not None:
        plan = dict(session.plan_json or {})
        if carry_over_goal_ids is not None:
            plan["carry_over_goal_ids"] = _dedupe_ids(carry_over_goal_ids)
        if dropped_goal_ids is not None:
            plan["dropped_goal_ids"] = _dedupe_ids(dropped_goal_ids)
        session.plan_json = plan
    db.commit()
    db.refresh(session)
    # Hook point (#1816): award ``ritual_day_closed`` XP here, once per ritual
    # day and only when close_mode == manual (dedup-keyed).
    return session


def cutoff_hour() -> int:
    """The effective ritual-day cutoff hour (0-23) for this deployment."""
    return get_ritual_cutoff_hour()
