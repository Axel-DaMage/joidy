"""Daily ritual session service (#1808, epic #1807).

Holds the once-per-ritual-day Startup state server-side so the ritual runs
exactly once per day across devices, reboots, tab closes and AFK. All day
boundaries use the ritual day (``get_ritual_day`` — a configurable local
cutoff hour, default 04:00), not the calendar day.

Close semantics (#1813): closing the current ritual day is ``manual``; any
past session still open is resolved with ``close_mode=auto`` — either
eagerly in bulk (sessions older than yesterday) or lazily when the Startup
step 0 resolves yesterday.

Plan modes (#2510, epic #2514): completing the Startup stores
``plan_json["plan_mode"]`` — ``"committed"`` (primary goal required, the
original rule) or ``"open"`` (orientation-first: the primary may be ``None``
and is committed later the same ritual day via ``commit_plan``).
"""

import json
import logging
from datetime import UTC, date, datetime, timedelta

from models.calendar_task import CalendarTask
from models.daily_session import (
    CLOSE_MODE_AUTO,
    CLOSE_MODE_MANUAL,
    STARTUP_COMPLETED,
    STARTUP_IN_PROGRESS,
    STARTUP_PENDING,
    STARTUP_SKIPPED,
    DailySession,
)
from models.gamification import XPEvent
from models.goal import Goal, GoalState
from services import kv_settings
from services import personal_streak_service as _streak_service
from services.exceptions import (
    RitualFutureDayCloseError,
    RitualPlanGoalNotFound,
    RitualPlanGoalNotPlannable,
    RitualPlanModeInvalid,
    RitualPlanPrimaryRequired,
    RitualPlanTaskNotFound,
    RitualSessionNotFound,
    RitualStartupNotCompleted,
)
from services.gamification_engine import award_ritual_event
from services.timezone_utils import get_ritual_cutoff_hour, get_ritual_day
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

# TODO(#1815): the system-streak check-in helpers land with #1815
# (``feat/1815-ritual-system-streak``). Until they merge, the streak hook
# below is a no-op guarded by ``record_system_checkin is None`` — do NOT
# reimplement the helper here. Resolved dynamically via getattr so this
# module works both before and after the helpers exist (and mypy stays happy
# on the not-yet-merged names).
DAILY_RITUAL_SYSTEM_KEY = getattr(_streak_service, "DAILY_RITUAL_SYSTEM_KEY", "daily_ritual")
record_system_checkin = getattr(_streak_service, "record_system_checkin", None)
compute_system_streak = getattr(_streak_service, "compute_system_streak", None)

# Completing Startup under this elapsed time pays the ``ritual_startup_fast``
# bonus on top of ``ritual_startup_completed`` (#1816).
STARTUP_FAST_THRESHOLD = timedelta(minutes=10)

# Ritual streak lengths that pay a ``ritual_streak_milestone_<n>`` XP bonus.
RITUAL_STREAK_MILESTONES = (7, 30, 100, 365)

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

# ``plan_json["plan_mode"]`` — whether the day's plan is settled yet (#2510,
# epic #2514). ``committed`` is the pre-#2510 rule: the Startup only
# completes with a primary goal. ``open`` is the orientation-first escape
# valve: the Startup completes without a primary (secondaries/light tasks
# still allowed) and the user commits one later the same ritual day via
# ``commit_plan`` (``POST /ritual/startup/plan``). Sessions that predate
# ``plan_mode`` behave as committed — they could only complete with a
# primary goal.
PLAN_MODE_COMMITTED = "committed"
PLAN_MODE_OPEN = "open"
PLAN_MODES = (PLAN_MODE_COMMITTED, PLAN_MODE_OPEN)

# Stored via ``PUT /user-settings/ritual_startup_lock`` — the value column
# holds ``json.dumps`` of the payload, i.e. a JSON boolean. The Startup lock
# defaults to ON: an unset, malformed or non-boolean value must never
# silently unlock the app (#1819).
STARTUP_LOCK_STORAGE_KEY = "user_settings:ritual_startup_lock"


def _refresh_daily_note(db: Session, ritual_day: date, user_id: int = 1) -> None:
    """Best-effort event-driven daily-note refresh (#1814).

    Vault availability must never change ritual semantics, so write failures
    are logged and swallowed here; the worker fallback rewrites the note later.
    ``user_id`` keeps the refresh inside the acting user's vault (#2595) —
    without it a member's ritual events wrote into the bootstrap daily note.
    """
    try:
        from services.joidy_vault_writer import write_daily

        write_daily(db, target_date=ritual_day, user_id=user_id)
    except Exception:
        logger.warning("Failed to refresh daily note for %s", ritual_day, exc_info=True)


def _checkin_ritual_streak(db: Session, user_id: int, ritual_day: date) -> None:
    """Check in the ``daily_ritual`` system streak and award milestone XP.

    A completed Startup checks in the session's ritual day (deduped per
    (streak, day) inside the helper). A reached streak milestone pays
    ``ritual_streak_milestone_<n>`` **once ever per user** — the xp_events
    ledger is the source of truth: per-ritual-day dedup alone would re-pay
    the bonus every day the streak stays at or above the milestone. The
    ledger check also makes the award robust for deployments whose streak
    already crossed a milestone before this logic ran (paid rows are never
    re-paid; a milestone crossed but never paid is granted once on the next
    completion).
    """
    if record_system_checkin is None or compute_system_streak is None:
        return
    streak = record_system_checkin(db, DAILY_RITUAL_SYSTEM_KEY, ritual_day, user_id=user_id)
    current, _longest = compute_system_streak([c.check_date for c in streak.checkins])
    # Per-tenant (#2593): ``xp_events.user_id`` scopes the paid-milestone
    # scan — legacy rows backfill to the bootstrap admin (user_id=1) in the
    # tenancy migration, so global keys written before user scoping still
    # count. A global scan would starve every other user's milestone
    # forever once the first tenant's row exists.
    awarded_milestones = {
        row.event_type
        for row in db.query(XPEvent.event_type)
        .filter(XPEvent.user_id == user_id, XPEvent.event_type.like("ritual_streak_milestone_%"))
        .all()
    }
    for milestone in RITUAL_STREAK_MILESTONES:
        event_type = f"ritual_streak_milestone_{milestone}"
        if current >= milestone and event_type not in awarded_milestones:
            award_ritual_event(
                db,
                event_type,
                ritual_day,
                metadata={"current_streak": current},
                user_id=user_id,
            )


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


def record_step(db: Session, user_id: int, step: str, data: dict | None = None) -> DailySession:
    """Persist the resume pointer for today's Startup (idempotent).

    ``data`` is an optional, server-bounded step payload — today the check-in
    step's self-report (``{"energy": 1-5}``, #1809). It is merged into
    ``plan_json["checkin"]`` so a reload or second device resumes the values
    and the daily note can render them (#1814).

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
        if data:
            plan = dict(session.plan_json or {})
            checkin = plan.get("checkin")
            merged = dict(checkin) if isinstance(checkin, dict) else {}
            merged.update(data)
            plan["checkin"] = merged
            session.plan_json = plan
    db.commit()
    db.refresh(session)
    return session


def _dedupe_ids(ids: list[int]) -> list[int]:
    return list(dict.fromkeys(ids))


def _validate_plan(
    db: Session,
    user_id: int,
    primary_goal_id: int | None,
    secondary_goal_ids: list[int],
    light_task_ids: list[int],
) -> dict:
    """Validate the chosen plan server-side and return its normalized shape.

    Every referenced goal must exist and be in a plannable (non-terminal)
    state — the ritual cannot complete on goals that no longer exist.
    ``primary_goal_id`` may be ``None`` (``plan_mode="open"``, #2510); the
    caller decides whether a primary is required, this helper only checks
    the references it is given.
    """
    secondary = [g for g in _dedupe_ids(secondary_goal_ids) if g != primary_goal_id]
    light = _dedupe_ids(light_task_ids)
    goal_ids = {*secondary, *([primary_goal_id] if primary_goal_id is not None else [])}
    goals = {g.id: g for g in db.query(Goal).filter(Goal.id.in_(goal_ids), Goal.user_id == user_id).all()}
    for goal_id in goal_ids:
        goal = goals.get(goal_id)
        if goal is None:
            raise RitualPlanGoalNotFound(detail=f"Goal {goal_id} does not exist")
        if goal.state not in _PLANNABLE_GOAL_STATES:
            raise RitualPlanGoalNotPlannable(
                detail=f"Goal {goal_id} is not plannable (state={goal.state.value})",
            )
    if light:
        existing_tasks = {
            task.id
            for task in db.query(CalendarTask).filter(CalendarTask.id.in_(light), CalendarTask.user_id == user_id).all()
        }
        for task_id in light:
            if task_id not in existing_tasks:
                raise RitualPlanTaskNotFound(detail=f"Light task {task_id} does not exist")
    return {
        "primary_goal_id": primary_goal_id,
        "secondary_goal_ids": secondary,
        "light_task_ids": light,
    }


def complete_startup(
    db: Session,
    user_id: int,
    primary_goal_id: int | None,
    secondary_goal_ids: list[int],
    light_task_ids: list[int],
    plan_mode: str = PLAN_MODE_COMMITTED,
) -> DailySession:
    """Mark today's Startup completed (idempotent).

    Server-side completion conditions: ``plan_mode="committed"`` requires a
    primary goal (the original rule); ``plan_mode="open"`` (#2510) accepts a
    ``None`` primary so the user can complete the Startup while still
    orienting and commit a plan later the same ritual day via
    ``commit_plan``. In both modes every referenced goal must exist in a
    plannable state. ``skipped → completed`` is allowed within the same
    ritual day — never after, because this only ever touches today's
    session.
    """
    session = _today_with_housekeeping(db, user_id)
    if session.startup_status != STARTUP_COMPLETED:
        # Validated only on the completing call — once completed the session
        # is terminal and replays are no-ops regardless of their payload.
        if plan_mode not in PLAN_MODES:
            raise RitualPlanModeInvalid(detail=f"Invalid plan_mode: {plan_mode!r}")
        if plan_mode == PLAN_MODE_COMMITTED and primary_goal_id is None:
            raise RitualPlanPrimaryRequired()
        plan = _validate_plan(db, user_id, primary_goal_id, secondary_goal_ids, light_task_ids)
        now = datetime.now(UTC)
        session.startup_status = STARTUP_COMPLETED
        session.startup_step = RITUAL_STEPS[-1]
        session.startup_completed_at = now
        if session.startup_started_at is None:
            session.startup_started_at = now
        # Merge over the existing document — ``record_step`` may have stored
        # the check-in payload under ``plan_json["checkin"]`` already (#1809).
        session.plan_json = {**(session.plan_json or {}), **plan, "plan_mode": plan_mode}
    db.commit()
    db.refresh(session)
    # XP wiring (#1816): ``ritual_startup_completed`` pays once per ritual
    # day — the dedup key makes replays, second devices and the
    # ``skipped → completed`` path all collapse into a single award. The
    # ``ritual_startup_fast`` bonus applies when the elapsed time from the
    # first recorded step (or completion, if none was persisted) is under
    # STARTUP_FAST_THRESHOLD.
    award_ritual_event(db, "ritual_startup_completed", session.day, user_id=user_id)
    started = session.startup_started_at
    completed = session.startup_completed_at
    if started is not None and completed is not None and completed - started < STARTUP_FAST_THRESHOLD:
        award_ritual_event(db, "ritual_startup_fast", session.day, user_id=user_id)
    _checkin_ritual_streak(db, user_id, session.day)
    _refresh_daily_note(db, session.day, user_id)
    return session


def commit_plan(
    db: Session,
    user_id: int,
    primary_goal_id: int | None,
    secondary_goal_ids: list[int],
    light_task_ids: list[int],
) -> DailySession:
    """Commit a primary goal on today's ``open`` Startup session (#2510).

    The intraday "plan later" path: a day completed with ``plan_mode="open"``
    transitions to ``committed`` by supplying a real plan — the same
    ``_validate_plan`` rules apply, so the primary is required here and every
    referenced goal must be plannable.

    Guards: only today's session is ever touched (same ritual day), only
    while ``startup_status == completed`` and ``plan_mode == "open"``. Once
    committed the plan is terminal — further calls are no-ops, the same
    idempotency contract ``complete_startup`` and ``record_step`` follow.

    XP: committing pays nothing on its own. The #1816/#1828 economy
    invariant (day's planning XP ≤ ``ritual_primary_completed``) is already
    saturated — the reward for committing is unlocking the +40 primary
    execution award via ``award_primary_completion``.
    """
    session = _today_with_housekeeping(db, user_id)
    if session.startup_status != STARTUP_COMPLETED:
        raise RitualStartupNotCompleted()
    plan = dict(session.plan_json or {})
    if plan.get("plan_mode") == PLAN_MODE_OPEN:
        if primary_goal_id is None:
            raise RitualPlanPrimaryRequired()
        validated = _validate_plan(db, user_id, primary_goal_id, secondary_goal_ids, light_task_ids)
        session.plan_json = {**plan, **validated, "plan_mode": PLAN_MODE_COMMITTED}
    # Already committed (or a legacy pre-#2510 plan): terminal — the call is
    # an idempotent no-op and the stored plan is left untouched.
    db.commit()
    db.refresh(session)
    _refresh_daily_note(db, session.day, user_id)
    return session


def session_plan_mode(session: DailySession) -> str | None:
    """Derived ``plan_mode`` for serialization (#2510).

    Sessions completed after #2510 store ``plan_mode`` in ``plan_json``
    explicitly. Older completed rows predate the key: they could only finish
    with a primary goal, so they report ``committed``. A session with no
    plan yet reports ``None``.
    """
    plan = session.plan_json or {}
    mode = plan.get("plan_mode")
    if mode in PLAN_MODES:
        return str(mode)
    return PLAN_MODE_COMMITTED if plan.get("primary_goal_id") is not None else None


def award_primary_completion(db: Session, goal_id: int, user_id: int | None = None) -> None:
    """Award ``ritual_primary_completed`` when ``goal_id`` is today's planned primary (#1816).

    Called from the goal-completion flow — the ritual day comes from the
    session, not the wall clock, so a completion after midnight still counts
    for the day it was planned. Only a completed Startup pays; pending /
    in-progress / skipped sessions never do. Dedup-keyed per ritual day.
    An ``open``-mode session with a ``None`` primary simply never matches —
    the award starts firing once the user commits a real plan (#2510).
    """
    ritual_day = get_ritual_day()
    query = db.query(DailySession).filter(DailySession.day == ritual_day)
    if user_id is not None:
        query = query.filter(DailySession.user_id == user_id)
    session = query.first()
    if session is None or session.startup_status != STARTUP_COMPLETED:
        return
    plan = session.plan_json or {}
    owner = user_id if user_id is not None else session.user_id
    if plan.get("primary_goal_id") == goal_id:
        award_ritual_event(db, "ritual_primary_completed", session.day, metadata={"goal_id": goal_id}, user_id=owner)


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
    _refresh_daily_note(db, session.day, user_id)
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
        raise RitualFutureDayCloseError()
    if target_day == ritual_day:
        session = get_or_create_session(db, user_id, target_day)
        _bulk_auto_close_stale(db, user_id, ritual_day)
    else:
        past = _get_session(db, user_id, target_day)
        if past is None:
            raise RitualSessionNotFound()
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
    # XP wiring (#1816): manual closes of the current ritual day pay
    # ``ritual_day_closed`` once per day (dedup-keyed); ``close_mode=auto``
    # (Startup step-0 resolution, bulk stale close) never pays.
    if session.close_mode == CLOSE_MODE_MANUAL:
        award_ritual_event(db, "ritual_day_closed", session.day, user_id=user_id)
    _refresh_daily_note(db, session.day, user_id)
    return session


def cutoff_hour() -> int:
    """The effective ritual-day cutoff hour (0-23) for this deployment."""
    return get_ritual_cutoff_hour()


def startup_lock_enabled(db: Session, user_id: int = 1) -> bool:
    """Whether the Startup lock preference is on — default True (#1819).

    Reads the user's ``ritual_startup_lock`` blob from the per-user KV
    namespace (#2594); user 1 still resolves the legacy
    ``user_settings:ritual_startup_lock`` row. The lock fails closed:
    unset, malformed or non-boolean values all resolve to True, so a corrupt
    blob can never leave the app unlocked.
    """
    raw = kv_settings.get(db, user_id, kv_settings.legacy_key(STARTUP_LOCK_STORAGE_KEY))
    if raw is None:
        return True
    try:
        value = json.loads(raw)
    except (ValueError, TypeError):
        return True
    return value if isinstance(value, bool) else True
