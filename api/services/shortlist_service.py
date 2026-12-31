"""Deterministic daily shortlist and adaptive secondary-goal limit (#1810, epic #1807).

No AI anywhere in this path: every ranking signal is derived from persisted
state, and same inputs always produce the same shortlist and limit.

Read contract (same as ``GET /goals``, #1519): this module NEVER runs the
goal evaluator and never writes to the vault. Due/overdue is *derived* from
each goal's temporality window (the same windows ``evaluate_active_goals``
applies) without applying any transition — the periodic background pass owns
state changes.

Degradable upgrade paths, in place until the daily-session work lands:

* Carry-over — ``_carry_over_goal_ids`` reads ``daily_sessions`` only when
  the model (``models.daily_session``, #1808) AND the table both exist;
  otherwise it returns "no carry-over". Once #1808 merges, the same code
  picks up ``plan_json.carry_over_goal_ids`` (the explicit close-time
  resolution, #1813), falling back to the previous session's planned goals.
* 7-day completion rate — ``_completion_rate`` approximates "completion rate
  of chosen goals over the last 7 completed sessions" as the rate over the
  last 7 calendar days, where "chosen" = assigned via ``planning_assignments``
  and "completed" = ``completed_at`` inside the window. When session history
  exists this function is the single place to swap in per-session
  plan-vs-actual rates; ``resolve_secondary_limit`` does not change.
* Ritual day — uses ``timezone_utils.get_ritual_day`` when that helper exists
  (added by #1808); until then the user-local calendar day is the boundary.
"""

import json
import math
from collections.abc import Callable
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, cast

import services.timezone_utils as _timezone_utils
from models.calendar_task import CalendarTask
from models.goal import Goal, GoalContext, GoalState, GoalTemporality
from models.google_calendar_event import GoogleCalendarEvent
from models.planning import PlanningAssignment
from services import google_token_service, kv_settings
from services.timezone_utils import get_local_now, get_user_tz
from sqlalchemy import MetaData, Table, inspect
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

# Added by #1808; until that merges the local calendar day is the boundary.
_get_ritual_day: Callable[[datetime], date] | None = getattr(_timezone_utils, "get_ritual_day", None)

# ─── Day structure ───────────────────────────────────────────────────────────
# 1 primary goal (always) + N secondary goals + unlimited light tasks.
# Light tasks never count against N.

SECONDARY_MIN = 2
SECONDARY_MAX = 6
# Base secondary count grows one step per this many active goals.
ACTIVE_GOALS_PER_SECONDARY = 5

# Adaptive step: completion rate of chosen goals over the trailing window.
ADAPTIVE_WINDOW_DAYS = 7
ADAPTIVE_RAISE_ABOVE = 0.90  # > 90% completed → +1 secondary slot
ADAPTIVE_LOWER_BELOW = 0.60  # < 60% completed → −1 secondary slot

# Capacity cap: remaining free minutes today ÷ pomodoro length, applied only
# when a Google Calendar is connected. The "workday" is a fixed window —
# there is no work-hours setting anywhere in the product to reuse.
WORKDAY_START_HOUR = 8
WORKDAY_END_HOUR = 20
# A timed calendar task with no end_time occupies one slot by convention.
DEFAULT_TIMED_TASK_MINUTES = 60
DEFAULT_POMODORO_MINUTES = 25

# Stored via PUT /user-settings/<key> — the value column holds json.dumps of
# the payload, so the raw value is a JSON int (``4``) or a small JSON object.
MANUAL_LIMIT_STORAGE_KEY = "user_settings:ritual_secondary_limit"
POMODORO_PREFS_STORAGE_KEY = "user_settings:pomodoro"  # {"workMins": N, ...}
MANUAL_LIMIT_MAX = 20

# Mirrors EXECUTION_QUEUE_MORNING_CUTOFF_HOUR in routers/goals.py (#1198):
# hour < 15 resolves to the MORNING context, else NIGHT.
_MORNING_CUTOFF_HOUR = 15

# States the ritual may plan (mirrors _PLANNABLE_GOAL_STATES in
# services/ritual_service.py, #1808) — used only for carried-over ids whose
# goal is outside the active pool.
_PLANNABLE_STATES = (GoalState.INBOX, GoalState.ACTIVE, GoalState.PAUSED)


# ─── Pure limit logic (unit-tested table of cases) ───────────────────────────


def base_secondary_limit(active_goal_count: int) -> int:
    """clamp(ceil(active_goals / 5), 2, 6) — the default day size."""
    return min(SECONDARY_MAX, max(SECONDARY_MIN, math.ceil(max(active_goal_count, 0) / ACTIVE_GOALS_PER_SECONDARY)))


def adaptive_adjustment(completion_rate: float | None) -> int:
    """+1 when the 7-day rate beats 90%, −1 below 60%, else 0."""
    if completion_rate is None:
        return 0
    if completion_rate > ADAPTIVE_RAISE_ABOVE:
        return 1
    if completion_rate < ADAPTIVE_LOWER_BELOW:
        return -1
    return 0


def resolve_secondary_limit(
    *,
    active_goal_count: int,
    manual_override: int | None,
    completion_rate: float | None,
    capacity_limit: int | None,
) -> tuple[int, str]:
    """Resolve N, the secondary-goal limit. Returns ``(limit, limit_source)``.

    Order (issue #1810): manual override → base → adaptive → capacity cap.
    ``limit_source`` names the step that fixed the final number:
    ``manual`` when the override exists (it always wins); ``adaptive`` when
    the history signal adjusted the base (the result stays inside the
    [SECONDARY_MIN, SECONDARY_MAX] clamp); ``capacity`` when the free-time
    cap bound below the running limit; otherwise ``base``.
    """
    if manual_override is not None:
        return manual_override, "manual"
    limit = base_secondary_limit(active_goal_count)
    source = "base"
    adjustment = adaptive_adjustment(completion_rate)
    if adjustment:
        limit = min(SECONDARY_MAX, max(SECONDARY_MIN, limit + adjustment))
        source = "adaptive"
    if capacity_limit is not None and capacity_limit < limit:
        return max(capacity_limit, 0), "capacity"
    return limit, source


def _resolve_context(now_local: datetime, requested: str = "auto") -> GoalContext:
    """Same resolution as GET /goals/execution-queue (#1198)."""
    if requested == "morning":
        return GoalContext.MORNING
    if requested == "night":
        return GoalContext.NIGHT
    return GoalContext.MORNING if now_local.hour < _MORNING_CUTOFF_HOUR else GoalContext.NIGHT


def _due_rank(goal: Goal, today: date) -> int:
    """0 = not due, 1 = due today, 2 = overdue — derived read-only.

    Mirrors the temporality windows in ``evaluate_active_goals`` without
    applying them: a goal whose period already ended but still reads ACTIVE
    (the evaluator pass has not run yet, or it failed open) is "overdue";
    a goal on the last day of its window is "due today".
    """
    created_day = goal.created_at.date()
    age = (today - created_day).days
    if goal.temporality == GoalTemporality.DAILY:
        return 2 if age >= 1 else 1
    if goal.temporality == GoalTemporality.WEEKLY:
        return 2 if age >= 7 else (1 if age == 6 else 0)
    if goal.temporality == GoalTemporality.MONTHLY:
        return 2 if age >= 30 else (1 if age == 29 else 0)
    if goal.temporality == GoalTemporality.ANNUAL:
        if created_day.year != today.year:
            return 2
        return 1 if (today.month, today.day) == (12, 31) else 0
    return 0  # ONEOFF goals have no window


# ─── Degradable daily_sessions interface ─────────────────────────────────────


def _ritual_today(now_local: datetime) -> date:
    """The ritual day for ``now_local`` when #1808 exists, else the local date."""
    if _get_ritual_day is not None:
        return _get_ritual_day(now_local)
    return now_local.date()


def _carry_over_goal_ids(db: Session, user_id: int, today: date) -> set[int]:
    """Goal ids carried over from the previous ritual session.

    The ``daily_sessions`` table (#1808) is read through reflection — no ORM
    model needed — so this works identically before and after the model and
    migration merge. Returns the empty set — never raises — when the table is
    absent or unreadable: "no carry-over" is the graceful default.
    """
    try:
        bind = db.get_bind()
        if not inspect(bind).has_table("daily_sessions"):
            return set()
        table = Table("daily_sessions", MetaData(), autoload_with=bind)
        row = db.execute(
            table.select().where(table.c.user_id == user_id, table.c.day < today).order_by(table.c.day.desc()).limit(1)
        ).first()
    except SQLAlchemyError:
        return set()
    if row is None:
        return set()
    plan = row.plan_json
    if isinstance(plan, str):  # SQLite can surface the column as TEXT
        try:
            plan = json.loads(plan)
        except ValueError:
            return set()
    if not isinstance(plan, dict):
        return set()
    dropped = {int(i) for i in plan.get("dropped_goal_ids") or []}
    carry = plan.get("carry_over_goal_ids")
    if carry is None:
        # No explicit close-time resolution recorded (e.g. the session was
        # auto-closed): the day's unplayed plan is the carry-over. Completed
        # goals drop out later — they never enter the candidate pool.
        carry = [
            *(plan.get("secondary_goal_ids") or []),
            *(plan.get("light_task_ids") or []),
            *([plan["primary_goal_id"]] if plan.get("primary_goal_id") is not None else []),
        ]
    return {int(i) for i in carry} - dropped


# ─── Signal readers ──────────────────────────────────────────────────────────


def _assigned_today_goal_ids(db: Session, user_id: int, today: date) -> set[int]:
    """Goals already assigned to today via planning or a calendar task."""
    assigned = {
        r.goal_id
        for r in db.query(PlanningAssignment.goal_id)
        .filter(PlanningAssignment.user_id == user_id, PlanningAssignment.date == today)
        .all()
    }
    assigned |= {
        r.goal_id
        for r in db.query(CalendarTask.goal_id)
        .filter(
            CalendarTask.user_id == user_id,
            CalendarTask.date == today,
            CalendarTask.goal_id.isnot(None),
        )
        .all()
    }
    return assigned


def _completion_rate(db: Session, user_id: int, today: date) -> tuple[float | None, int, int]:
    """(rate | None, chosen count, completed count) over the last 7 days.

    APPROXIMATION until daily_sessions land: "chosen" = goals assigned to a
    day in ``[today − 7, today)`` through planning_assignments; "completed" =
    those with ``completed_at`` in the same window. No assignments → None,
    which leaves the adaptive step disengaged (limit stays at base).
    """
    start = today - timedelta(days=ADAPTIVE_WINDOW_DAYS)
    chosen = {
        r.goal_id
        for r in db.query(PlanningAssignment.goal_id)
        .filter(
            PlanningAssignment.user_id == user_id,
            PlanningAssignment.date >= start,
            PlanningAssignment.date < today,
        )
        .distinct()
        .all()
    }
    if not chosen:
        return None, 0, 0
    start_dt = datetime.combine(start, time.min)
    today_dt = datetime.combine(today, time.min)
    completed = (
        db.query(Goal.id)
        .filter(
            Goal.user_id == user_id,
            Goal.id.in_(chosen),
            Goal.completed_at.isnot(None),
            Goal.completed_at >= start_dt,
            Goal.completed_at < today_dt,
        )
        .distinct()
        .count()
    )
    return completed / len(chosen), len(chosen), completed


def _json_setting(db: Session, user_id: int, storage_key: str) -> Any:
    # ``storage_key`` constants keep the historical ``user_settings:<name>``
    # shape; kv_settings resolves them per-user (#2594).
    raw = kv_settings.get(db, user_id, kv_settings.legacy_key(storage_key))
    if raw is None:
        return None
    try:
        return json.loads(raw)
    except (ValueError, TypeError):
        return None


def _manual_secondary_limit(db: Session, user_id: int = 1) -> int | None:
    """Manual override from Settings, or None when unset/invalid.

    Stored via ``PUT /user-settings/ritual_secondary_limit``; accepts a bare
    JSON int (``4``) or ``{"value": 4}`` / ``{"limit": 4}`` and ignores
    anything outside [0, MANUAL_LIMIT_MAX] so a corrupt blob falls back to
    the computed limit rather than breaking the ritual.
    """
    value = _json_setting(db, user_id, MANUAL_LIMIT_STORAGE_KEY)
    if isinstance(value, dict):
        value = value.get("value", value.get("limit"))
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    n = int(value)
    return n if 0 <= n <= MANUAL_LIMIT_MAX else None


def _pomodoro_minutes(db: Session, user_id: int = 1) -> int:
    """Work-block length from the pomodoro prefs blob, default 25."""
    prefs = _json_setting(db, user_id, POMODORO_PREFS_STORAGE_KEY)
    if isinstance(prefs, dict):
        work = prefs.get("workMins")
        if isinstance(work, int | float) and not isinstance(work, bool) and 1 <= work <= 180:
            return int(work)
    return DEFAULT_POMODORO_MINUTES


def _to_local(dt: datetime, tz: Any) -> datetime:
    """Normalize a stored datetime: naive values are UTC (storage convention)."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(tz)


def _merge_minutes(intervals: list[tuple[datetime, datetime]]) -> int:
    """Total minutes covered by a set of possibly-overlapping intervals."""
    merged = 0
    end_of_last: datetime | None = None
    for start, end in sorted(intervals):
        if end_of_last is None or start > end_of_last:
            merged += int((end - start).total_seconds() // 60)
            end_of_last = end
        elif end > end_of_last:
            merged += int((end - end_of_last).total_seconds() // 60)
            end_of_last = end
    return merged


def _free_minutes_today(db: Session, user_id: int, today: date, now_local: datetime) -> int:
    """Minutes left in today's work window minus timed commitments.

    Busy = Google Calendar events and timed joidy calendar tasks overlapping
    ``[max(now, 08:00), 20:00)`` local; overlapping intervals are merged so a
    planning-mirror task and its published Google event never double-count.
    All-day events are ignored — birthdays and holidays do not block work.
    """
    tz = get_user_tz()
    window_start = max(now_local, datetime.combine(today, time(WORKDAY_START_HOUR), tzinfo=tz))
    window_end = datetime.combine(today, time(WORKDAY_END_HOUR), tzinfo=tz)
    if window_start >= window_end:
        return 0

    end_utc = window_end.astimezone(UTC)
    events = (
        db.query(GoogleCalendarEvent)
        .filter(
            GoogleCalendarEvent.user_id == user_id,
            GoogleCalendarEvent.all_day.is_(False),
            GoogleCalendarEvent.start_at < end_utc,
        )
        .all()
    )
    busy: list[tuple[datetime, datetime]] = []
    for event in events:
        start = _to_local(event.start_at, tz)
        # Events without an end time occupy an hour by convention.
        end = _to_local(event.end_at, tz) if event.end_at else start + timedelta(minutes=DEFAULT_TIMED_TASK_MINUTES)
        if end > window_start and start < window_end:
            busy.append((max(start, window_start), min(end, window_end)))

    for task in db.query(CalendarTask).filter(
        CalendarTask.user_id == user_id,
        CalendarTask.date == today,
        CalendarTask.start_time.isnot(None),
    ):
        # start_time/end_time are Time columns — the model annotates them as
        # datetime, but the driver hands back ``time`` objects.
        task_start = cast("time", task.start_time)
        start = datetime.combine(today, task_start, tzinfo=tz)
        task_end = cast("time | None", task.end_time)
        end = (
            datetime.combine(today, task_end, tzinfo=tz)
            if task_end
            else start + timedelta(minutes=DEFAULT_TIMED_TASK_MINUTES)
        )
        if end > window_start and start < window_end:
            busy.append((max(start, window_start), min(end, window_end)))

    window_minutes = int((window_end - window_start).total_seconds() // 60)
    return max(0, window_minutes - _merge_minutes(busy))


def _capacity_limit(
    db: Session, user_id: int, today: date, now_local: datetime
) -> tuple[int | None, int | None, int | None]:
    """(capacity limit | None, free minutes, pomodoro minutes).

    ``None`` limit when no calendar is connected — the capacity step does not
    apply and ``limit_source`` can never be ``capacity`` there.
    """
    if not google_token_service.is_connected(db, user_id):
        return None, None, None
    free = _free_minutes_today(db, user_id, today, now_local)
    pomodoro = _pomodoro_minutes(db, user_id)
    return free // pomodoro, free, pomodoro


# ─── Ranking ─────────────────────────────────────────────────────────────────


def _rank_candidates(candidates: list[dict]) -> list[dict]:
    """Stable descending rank on the issue's reason order, then queue order.

    carried_over > due/overdue > assigned_today > priority > newest first —
    the tail of the key is the execution-queue ordering (#1198), so equal
    reasons fall back to the familiar execution order.
    """
    return sorted(
        candidates,
        key=lambda c: (
            c["carried_over"],
            c["due_rank"],
            c["assigned_today"],
            c["priority"],
            c["created_ts"],
        ),
        reverse=True,
    )


def _serialize_candidate(c: dict) -> dict:
    return {
        "goal_id": c["goal"].id,
        "title": c["goal"].title,
        "state": c["goal"].state.value,
        "context": c["goal"].context.value,
        "temporality": c["goal"].temporality.value,
        "priority": c["goal"].priority,
        "reasons": c["reasons"],
    }


# ─── Entry point ─────────────────────────────────────────────────────────────


def build_shortlist(
    db: Session,
    user_id: int,
    context: str = "auto",
    now_local: datetime | None = None,
) -> dict:
    """Ranked shortlist candidates with per-pick reasons + resolved limit.

    Deterministic: the same DB state and ``now_local`` always produce the same
    response. Pure reads — no commits, no vault writes, no evaluator, no AI.
    """
    now_local = now_local or get_local_now()
    today = _ritual_today(now_local)
    resolved = _resolve_context(now_local, context)

    carry_ids = _carry_over_goal_ids(db, user_id, today)
    assigned_ids = _assigned_today_goal_ids(db, user_id, today)

    active_q = db.query(Goal).filter(
        Goal.user_id == user_id, Goal.state == GoalState.ACTIVE, Goal.is_completed.is_(False)
    )
    active_count = active_q.count()
    # Candidate pool = the execution queue's pool: active, uncompleted goals
    # matching the resolved context (ANY goals appear in every queue).
    pool = list(active_q.filter(Goal.context.in_([resolved, GoalContext.ANY])).all())
    in_pool = {g.id for g in pool}
    missing_carry = [gid for gid in carry_ids if gid not in in_pool]
    if missing_carry:
        # Carried-over goals surface even when paused/inbox or off-context —
        # the previous session already chose them for today.
        pool += list(
            db.query(Goal)
            .filter(
                Goal.user_id == user_id,
                Goal.id.in_(missing_carry),
                Goal.state.in_(_PLANNABLE_STATES),
                Goal.is_completed.is_(False),
            )
            .all()
        )

    candidates = []
    for goal in pool:
        carried = goal.id in carry_ids
        due = _due_rank(goal, today)
        assigned = goal.id in assigned_ids
        context_match = goal.context == resolved
        reasons = []
        if carried:
            reasons.append("carried_over")
        if due == 2:
            reasons.append("overdue")
        elif due == 1:
            reasons.append("due_today")
        if assigned:
            reasons.append("assigned_today")
        if goal.priority > 0:
            reasons.append("priority")
        if context_match:
            reasons.append("context_match")
        candidates.append(
            {
                "goal": goal,
                "carried_over": carried,
                "due_rank": due,
                "assigned_today": assigned,
                "context_match": context_match,
                "priority": goal.priority,
                "created_ts": goal.created_at.timestamp() if goal.created_at else 0.0,
                "reasons": reasons,
            }
        )

    ranked = _rank_candidates(candidates)
    serialized = [_serialize_candidate(c) for c in ranked]

    completion_rate, chosen_7d, completed_7d = _completion_rate(db, user_id, today)
    capacity, free_minutes, pomodoro = _capacity_limit(db, user_id, today, now_local)
    limit, limit_source = resolve_secondary_limit(
        active_goal_count=active_count,
        manual_override=_manual_secondary_limit(db, user_id),
        completion_rate=completion_rate,
        capacity_limit=capacity,
    )

    return {
        "date": today.isoformat(),
        "context": resolved.value,
        "generated_at": now_local.isoformat(),
        # Day structure: 1 primary (always), N secondary, unlimited light.
        "primary": serialized[0] if serialized else None,
        "secondary": serialized[1 : 1 + limit],
        "light": serialized[1 + limit :],
        "candidates": serialized,
        "limit": limit,
        "limit_source": limit_source,
        "signals": {
            "active_goals": active_count,
            "carry_over": len(carry_ids),
            "chosen_7d": chosen_7d,
            "completed_7d": completed_7d,
            "completion_rate": round(completion_rate, 4) if completion_rate is not None else None,
            "calendar_connected": capacity is not None,
            "free_minutes": free_minutes,
            "pomodoro_minutes": pomodoro,
        },
    }
