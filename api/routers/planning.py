from datetime import UTC, date, datetime
from typing import Any

from database import get_db
from fastapi import APIRouter, Depends, HTTPException
from models.calendar_task import (
    CalendarTask,
    CalendarTaskPriority,
    CalendarTaskRecurrence,
)
from models.goal import Goal
from models.planning import PlanningAssignment
from pydantic import BaseModel
from services import task_google_sync
from services.auth_service import get_current_user
from services.response_cache import invalidate_cache_groups, register_cache_clearer, ttl_cache
from sqlalchemy.orm import Session

router = APIRouter(prefix="/planning", tags=["planning"])


class AssignmentsIn(BaseModel):
    date: str
    goal_ids: list[int]
    # Planning assignments mirror into calendar_tasks by default so the real
    # calendar reflects them (#goal-planning-calendar). Pass false to opt out.
    create_calendar_task: bool = True
    # Optional goal_id → Google event id map for assignments created from a
    # calendar event. Stored on the row so planning can hide the raw event
    # chip — the goal chip already represents it.
    goal_event_ids: dict[int, str] | None = None


class AssignmentsOut(BaseModel):
    date: str
    goal_ids: list[int]
    goal_event_ids: dict[int, str] = {}


def _event_sources(rows: list[PlanningAssignment]) -> dict[int, str]:
    return {r.goal_id: r.source_event_id for r in rows if r.source_event_id}


@ttl_cache(ignore_params={"db"})
def _cached_assignments(date: str | None = None, user_id: int = 1, db: Session = Depends(get_db)) -> Any:
    if not date:
        raise HTTPException(status_code=400, detail="date is required")
    try:
        date_obj = datetime.strptime(date, "%Y-%m-%d").date()
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date format. Use YYYY-MM-DD")

    # user_id stays in the cache key — per-tenant data must never cross-serve
    # (#2592). Only ``db`` is excluded from the key.
    rows = (
        db.query(PlanningAssignment)
        .filter(PlanningAssignment.date == date_obj, PlanningAssignment.user_id == user_id)
        .all()
    )
    return {
        "date": date,
        "goal_ids": [r.goal_id for r in rows],
        "goal_event_ids": _event_sources(rows),
    }


register_cache_clearer(_cached_assignments.cache_clear, groups={"planning"})


def _mirror_new_assignments_to_tasks(
    db: Session, date_obj: date, new_goal_ids: list[int], user_id: int
) -> list[CalendarTask]:
    """Create a calendar_task per newly assigned goal (#1234).

    Skips goals that already have a task on that date so re-saving the same
    assignments does not duplicate tasks. Returns the created tasks so the
    caller can publish them to Google Calendar.
    """
    if not new_goal_ids:
        return []
    goals_by_id = {g.id: g for g in db.query(Goal).filter(Goal.id.in_(new_goal_ids), Goal.user_id == user_id).all()}
    already = {
        t.goal_id
        for t in db.query(CalendarTask)
        .filter(
            CalendarTask.user_id == user_id,
            CalendarTask.date == date_obj,
            CalendarTask.goal_id.in_(new_goal_ids),
        )
        .all()
    }
    created: list[CalendarTask] = []
    for gid in dict.fromkeys(new_goal_ids):
        goal = goals_by_id.get(gid)
        if goal is None or gid in already:
            continue
        task = CalendarTask(user_id=user_id, title=goal.title, date=date_obj, goal_id=goal.id)
        db.add(task)
        created.append(task)
    return created


def _is_pristine_mirror(task: CalendarTask, goal_title: str) -> bool:
    """True when ``task`` still looks exactly like an auto-created mirror.

    Any user customization (time, priority, recurrence, reminder, color,
    completion) detaches it from the mirror so unassigning the goal never
    destroys work the user did in the calendar. ``google_event_id`` is NOT
    checked: scheduled tasks auto-publish to Google, so every mirror owns a
    remote event by default — unpublish handles its cleanup on removal.
    """
    return (
        task.title == goal_title
        and task.start_time is None
        and task.end_time is None
        and task.priority == CalendarTaskPriority.MEDIUM
        and task.recurrence == CalendarTaskRecurrence.NONE
        and task.reminder_minutes is None
        and task.color is None
        and not task.done
    )


def _remove_pristine_mirrors(db: Session, date_obj: date, removed_goal_ids: list[int], user_id: int) -> None:
    """Delete untouched mirror tasks for goals unassigned from ``date_obj``.

    Keeps the planning ↔ calendar link coherent: unassigning a goal removes
    the calendar entry the mirror created, unless the user already turned it
    into a real task (customized fields) — those survive as standalone tasks.
    """
    if not removed_goal_ids:
        return
    goals_by_id = {g.id: g for g in db.query(Goal).filter(Goal.id.in_(removed_goal_ids), Goal.user_id == user_id).all()}
    tasks = (
        db.query(CalendarTask)
        .filter(
            CalendarTask.user_id == user_id,
            CalendarTask.date == date_obj,
            CalendarTask.goal_id.in_(removed_goal_ids),
        )
        .all()
    )
    for task in tasks:
        goal = goals_by_id.get(task.goal_id) if task.goal_id is not None else None
        if goal is not None and _is_pristine_mirror(task, goal.title):
            # Auto-published mirrors own a Google event — remove it too so
            # unassigning the goal does not orphan an all-day event upstream.
            task_google_sync.unpublish_task(db, task)
            db.delete(task)


@router.get("/assignments")
def get_assignments(
    date: str | None = None,
    user_id: int = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Any:
    return _cached_assignments(date=date, user_id=user_id, db=db)


@router.post("/assignments")
def set_assignments(
    data: AssignmentsIn,
    user_id: int = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Any:
    try:
        date_obj = datetime.strptime(data.date, "%Y-%m-%d").date()
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date format. Use YYYY-MM-DD")

    # The goal ids themselves must belong to the caller (#2592) — assigning
    # another user's goal is silently dropped rather than leaking it into
    # this user's plan.
    owned_goal_ids = {g.id for g in db.query(Goal.id).filter(Goal.id.in_(data.goal_ids), Goal.user_id == user_id).all()}
    goal_ids = [gid for gid in data.goal_ids if gid in owned_goal_ids]

    previous_ids = {
        r.goal_id
        for r in db.query(PlanningAssignment)
        .filter(PlanningAssignment.date == date_obj, PlanningAssignment.user_id == user_id)
        .all()
    }
    new_ids = set(goal_ids)
    removed_ids = [gid for gid in previous_ids if gid not in new_ids]
    # Replace assignments for the given date
    # Delete existing
    db.query(PlanningAssignment).filter(
        PlanningAssignment.date == date_obj, PlanningAssignment.user_id == user_id
    ).delete()
    # Insert new
    event_ids = data.goal_event_ids or {}
    for gid in goal_ids:
        pa = PlanningAssignment(
            user_id=user_id,
            date=date_obj,
            goal_id=gid,
            created_at=datetime.now(UTC),
            source_event_id=event_ids.get(gid),
        )
        db.add(pa)
    mirrored: list[CalendarTask] = []
    if data.create_calendar_task:
        mirrored = (
            _mirror_new_assignments_to_tasks(
                db, date_obj, [gid for gid in goal_ids if gid not in previous_ids], user_id
            )
            or []
        )
    _remove_pristine_mirrors(db, date_obj, removed_ids, user_id)
    # #2356 — flag each new mirror inside the assignment transaction so the
    # queued sync commits atomically with the rows it mirrors.
    for task in mirrored:
        task_google_sync.queue_sync(db, task)
    db.commit()
    invalidate_cache_groups("planning")
    # Scheduled tasks mirror to Google Calendar as all-day events — publish
    # each new mirror (best-effort, never breaks the assignment).
    for task in mirrored:
        task_google_sync.push_task(db, task)
    return {
        "date": data.date,
        "goal_ids": goal_ids,
        "goal_event_ids": {str(gid): event_ids[gid] for gid in goal_ids if gid in event_ids},
    }
