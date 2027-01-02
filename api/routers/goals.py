import logging
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal
from uuid import UUID

from database import get_db
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from models.calendar_task import CalendarTask
from models.goal import (
    Goal,
    GoalContext,
    GoalDayCheck,
    GoalFailConfig,
    GoalMeasurement,
    GoalState,
    GoalTemporality,
)
from models.note import Note
from pydantic import BaseModel, ConfigDict, field_validator
from services import ritual_service, task_google_sync
from services.auth_service import get_current_user
from services.client_sync import ENDPOINT_GOALS_CREATE, ENTITY_GOAL, find_replay, store_replay
from services.gamification_engine import no_award_result, process_event
from services.goal_service import (
    MAX_ACTIVE_GOAL_CAP,
    get_bulk_goal_progress,
    get_goal_progress,
    get_goal_review_status,
    get_goal_streak,
    mark_goal_review_done,
    record_goal_review_decision,
    resolve_pending_removal,
    update_goal_review_settings,
    validate_goal_parent,
)
from services.joidy_vault_writer import (
    delete_goal_file,
    get_objectives_dir,
    goal_file_source_path,
    read_goal_file,
    update_goal_file,
    write_goal_file,
)
from services.note_service import write_to_vault
from services.sanitizer import sanitize_color, sanitize_content, sanitize_emoji, sanitize_theme, sanitize_title
from services.sync_service import to_utc_naive, update_local_mtime
from services.timezone_utils import get_local_now, get_logical_today
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/goals", tags=["goals"])


GOAL_PRIORITY_MAX = 99


def _validate_priority_range(v: int) -> int:
    if not 0 <= v <= GOAL_PRIORITY_MAX:
        raise ValueError(f"Priority must be between 0 and {GOAL_PRIORITY_MAX}")
    return v


def _reject_newlines(v: str, field: str) -> str:
    """Reject CR/LF in single-line scalars written verbatim into vault
    ``.md`` files — a newline injects extra frontmatter keys or body
    lines (``theme="x\\nstate: COMPLETED"``, ``# {title}`` headings) (#1319)."""
    if "\n" in v or "\r" in v:
        raise ValueError(f"{field} must be a single line")
    return v


# Terminal goal states carry side effects (XP award, ``completed_at``,
# snowball redistribution) and must be reached only through the dedicated
# /complete and /fail endpoints — never via plain create/update payloads,
# which would fabricate phantom completions (#1319).
_GOAL_TERMINAL_STATES = frozenset({GoalState.COMPLETED, GoalState.FAILED})


def _reject_terminal_state(v: GoalState) -> GoalState:
    if v in _GOAL_TERMINAL_STATES:
        raise ValueError(
            "Goal state can only become COMPLETED or FAILED via POST /goals/{id}/complete or POST /goals/{id}/fail"
        )
    return v


def _validate_note_exists(db: Session, note_id: int, user_id: int) -> None:
    """Reject linking a goal to a note that does not exist — the save path
    would otherwise overwrite an arbitrary/absent note body or blow up with
    a FK IntegrityError (500) (#1319).

    Owner-scoped (#2592): the note must belong to the caller — an unscoped
    check let a goal link another tenant's note (and the linked-note save
    path overwrite it) and doubled as an existence oracle. ``user_id`` lands
    on notes in the parallel #2591 slice, so until the column exists every
    row is treated as bootstrap-owned (``user_id = 1``, the same backfill
    the tenancy migrations apply) — the getattr fallback in
    ``goal_service.sync_goals_from_note`` documents this convention.
    """
    note = db.get(Note, note_id)
    owner_id = getattr(note, "user_id", 1) if note is not None else None
    if owner_id != user_id:
        raise HTTPException(status_code=404, detail="Note not found")


def _validate_tag_exists(db: Session, tag_id: int, user_id: int) -> None:
    """Same existence+ownership guarantee as ``_validate_note_exists`` for
    the ``tag_id`` FK — avoids raw IntegrityError 500s on bogus ids (#1319)
    and cross-tenant tag links (#2592)."""
    from models.note import Tag

    tag = db.get(Tag, tag_id)
    owner_id = getattr(tag, "user_id", 1) if tag is not None else None
    if owner_id != user_id:
        raise HTTPException(status_code=404, detail="Tag not found")


class GoalCreate(BaseModel):
    """Schema for creating a new goal.

    ``priority`` uses a higher-wins scale: 0 = no explicit priority, higher
    numbers float to the top of every goal listing (sorted DESC, #1097).
    """

    title: str
    description: str = ""
    temporality: GoalTemporality = GoalTemporality.ONEOFF
    context: GoalContext = GoalContext.ANY
    measurement_type: GoalMeasurement = GoalMeasurement.COUNT
    target_value: float = 1.0
    state: GoalState = GoalState.ACTIVE
    fail_config: GoalFailConfig = GoalFailConfig.STATIC
    fail_emoji: str = "🔴"
    color: str = "#c8a96e"
    theme: str = "solid"
    note_id: int | None = None
    tag_id: int | None = None
    parent_id: int | None = None
    max_assignment_days: int | None = None
    priority: int = 0
    # Optional idempotency key (#2793): replaying a POST with the same
    # (user, endpoint, key) returns the stored first response instead of
    # creating a second goal. Not a Goal column — popped before model_dump.
    client_request_id: UUID | None = None

    @field_validator("title")
    @classmethod
    def title_not_empty(cls, v: str) -> str:
        return _reject_newlines(sanitize_title(v), "Title")

    @field_validator("target_value")
    @classmethod
    def target_positive(cls, v: float) -> float:
        if v <= 0:
            raise ValueError("Target value must be positive")
        return v

    @field_validator("state")
    @classmethod
    def state_not_terminal(cls, v: GoalState) -> GoalState:
        return _reject_terminal_state(v)

    @field_validator("color")
    @classmethod
    def validate_color(cls, v: str) -> str:
        return sanitize_color(v)

    @field_validator("theme")
    @classmethod
    def validate_theme(cls, v: str) -> str:
        return sanitize_theme(v)

    @field_validator("fail_emoji")
    @classmethod
    def validate_emoji(cls, v: str) -> str:
        return sanitize_emoji(v)

    @field_validator("description")
    @classmethod
    def validate_description(cls, v: str) -> str:
        return sanitize_content(v)

    @field_validator("priority")
    @classmethod
    def validate_priority(cls, v: int) -> int:
        return _validate_priority_range(v)


class GoalUpdate(BaseModel):
    title: str | None = None
    description: str | None = None
    temporality: GoalTemporality | None = None
    context: GoalContext | None = None
    measurement_type: GoalMeasurement | None = None
    target_value: float | None = None
    # ``current_value`` is computed server-side (get_goal_progress) and is not
    # client-settable; extra fields are ignored by Pydantic, so a stray
    # ``{"current_value": 999}`` is silently dropped rather than stored (#1319).
    state: GoalState | None = None
    fail_config: GoalFailConfig | None = None
    fail_emoji: str | None = None
    color: str | None = None
    theme: str | None = None
    note_id: int | None = None
    tag_id: int | None = None
    max_assignment_days: int | None = None
    content: str | None = None
    priority: int | None = None

    @field_validator("title")
    @classmethod
    def title_not_empty(cls, v: str | None) -> str | None:
        if v is None:
            return v
        return _reject_newlines(sanitize_title(v), "Title")

    @field_validator("target_value")
    @classmethod
    def target_positive(cls, v: float | None) -> float | None:
        if v is None:
            return v
        if v <= 0:
            raise ValueError("Target value must be positive")
        return v

    @field_validator("state")
    @classmethod
    def state_not_terminal(cls, v: GoalState | None) -> GoalState | None:
        # Pause/cancel/reactivate/un-complete via PUT stays allowed; only the
        # side-effectful terminal states are forced through /complete|/fail.
        if v is None:
            return v
        return _reject_terminal_state(v)

    @field_validator("theme")
    @classmethod
    def validate_theme(cls, v: str | None) -> str | None:
        if v is None:
            return v
        return sanitize_theme(v)

    @field_validator("description")
    @classmethod
    def validate_description(cls, v: str | None) -> str | None:
        if v is None:
            return v
        return sanitize_content(v)

    @field_validator("color")
    @classmethod
    def validate_color(cls, v: str | None) -> str | None:
        if v is None:
            return v
        return sanitize_color(v)

    @field_validator("fail_emoji")
    @classmethod
    def validate_emoji(cls, v: str | None) -> str | None:
        if v is None:
            return v
        return sanitize_emoji(v)

    @field_validator("content")
    @classmethod
    def validate_content(cls, v: str | None) -> str | None:
        if v is None:
            return v
        return sanitize_content(v)

    @field_validator("priority")
    @classmethod
    def validate_priority(cls, v: int | None) -> int | None:
        if v is None:
            return v
        return _validate_priority_range(v)


class GoalContent(BaseModel):
    """Payload for POST /goals/{id}/content — mirrors GoalCreate's
    sanitization so editor saves cannot inject XSS into stored titles or
    extra keys into vault frontmatter (#1319).

    ``state`` is accepted for payload compatibility with GET /content's
    response shape but is NEVER applied server-side — state transitions
    must go through PUT /goals/{id} (non-terminal) or /complete|/fail.
    """

    title: str
    content: str
    temporality: GoalTemporality = GoalTemporality.ONEOFF
    context: GoalContext = GoalContext.ANY
    measurement_type: GoalMeasurement = GoalMeasurement.COUNT
    target_value: float = 1.0
    state: GoalState = GoalState.ACTIVE
    fail_config: GoalFailConfig = GoalFailConfig.STATIC
    fail_emoji: str = "🔴"
    color: str = "#c8a96e"
    theme: str = "solid"
    note_id: int | None = None
    tag_id: int | None = None
    parent_id: int | None = None
    max_assignment_days: int | None = None
    description: str = ""

    @field_validator("title")
    @classmethod
    def title_not_empty(cls, v: str) -> str:
        return _reject_newlines(sanitize_title(v), "Title")

    @field_validator("content")
    @classmethod
    def validate_content(cls, v: str) -> str:
        return sanitize_content(v)

    @field_validator("description")
    @classmethod
    def validate_description(cls, v: str) -> str:
        return sanitize_content(v)

    @field_validator("target_value")
    @classmethod
    def target_positive(cls, v: float) -> float:
        if v <= 0:
            raise ValueError("Target value must be positive")
        return v

    @field_validator("color")
    @classmethod
    def validate_color(cls, v: str) -> str:
        return sanitize_color(v)

    @field_validator("theme")
    @classmethod
    def validate_theme(cls, v: str) -> str:
        return sanitize_theme(v)

    @field_validator("fail_emoji")
    @classmethod
    def validate_emoji(cls, v: str) -> str:
        return sanitize_emoji(v)


def _serialize_goal(goal: Goal, db: Session, precalculated_progress: float | None = None) -> dict:
    progress = precalculated_progress if precalculated_progress is not None else get_goal_progress(goal, db)
    return {
        "id": goal.id,
        "title": goal.title,
        "description": goal.description,
        "source_path": goal.source_path,
        "temporality": goal.temporality,
        "context": goal.context,
        "measurement_type": goal.measurement_type,
        "target_value": goal.target_value,
        "current_value": progress,
        "state": goal.state,
        "fail_config": goal.fail_config,
        "fail_emoji": goal.fail_emoji,
        "color": goal.color,
        "theme": goal.theme,
        "note_id": goal.note_id,
        "tag_id": goal.tag_id,
        "parent_id": goal.parent_id,
        "max_assignment_days": goal.max_assignment_days,
        "priority": goal.priority,
        "progress_pct": min(100, int(progress / max(goal.target_value, 1) * 100)),
        "pending_removal": goal.pending_removal,
        "is_completed": goal.is_completed,
        "completed_at": goal.completed_at.isoformat() if goal.completed_at else None,
        "created_at": goal.created_at.isoformat(),
        "updated_at": goal.updated_at.isoformat(),
    }


@router.get("/")
def list_goals(
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=1000),
    state: GoalState | None = Query(None),
    context: GoalContext | None = Query(None),
    updated_since: datetime | None = Query(None),
    user_id: int = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Any:
    """List goals. ACTIVE rows are the current period instances.

    ``updated_since`` (ISO-8601, inclusive) turns this into the incremental
    sync pull (#2793): only rows changed since the cursor, ordered
    oldest→newest by ``updated_at`` so the client can page forward and
    store the last seen timestamp as its next cursor.
    """
    # #1519 — goal evaluation (expiry, rollover/snowball, vault writes)
    # runs on the periodic background pass; reads serve persisted state.
    query = db.query(Goal).filter(Goal.user_id == user_id)
    if state is not None:
        query = query.filter(Goal.state == state)
    if context is not None:
        query = query.filter(Goal.context == context)
    if updated_since is not None:
        query = query.filter(Goal.updated_at >= to_utc_naive(updated_since))
        goals = query.order_by(Goal.updated_at.asc(), Goal.id.asc()).offset(skip).limit(limit).all()
    else:
        goals = (
            query.order_by(Goal.is_completed, Goal.priority.desc(), Goal.created_at.desc())
            .offset(skip)
            .limit(limit)
            .all()
        )
    progress_map = get_bulk_goal_progress(goals, db)
    return [_serialize_goal(g, db, precalculated_progress=progress_map.get(g.id)) for g in goals]


@router.get("/streak")
def goal_streak(user_id: int = Depends(get_current_user), db: Session = Depends(get_db)) -> Any:
    return get_goal_streak(db, user_id)


@router.post("/", status_code=201)
def create_goal(data: GoalCreate, user_id: int = Depends(get_current_user), db: Session = Depends(get_db)) -> Any:
    """Create a goal.

    ``client_request_id`` (optional UUID) makes the write idempotent
    (#2793): a retried POST replays the stored first response instead of
    creating a duplicate goal.
    """
    # Idempotent retry (#2793): a client_request_id that already completed
    # replays its stored response instead of creating a second goal.
    if data.client_request_id is not None:
        replay = find_replay(
            db,
            user_id=user_id,
            endpoint=ENDPOINT_GOALS_CREATE,
            client_request_id=str(data.client_request_id),
        )
        if replay is not None:
            return replay
    # New goal has no id yet, so only parent existence can be violated, but
    # validate anyway for consistency and to reject non-existent parents.
    validate_goal_parent(db, goal_id=None, parent_id=data.parent_id, user_id=user_id)

    # FK targets must exist before linking — otherwise the commit dies with
    # a raw IntegrityError (500) and, for note_id, a later save would
    # silently overwrite an arbitrary note's body (#1319). Both checks are
    # owner-scoped so a foreign note/tag can never be linked (#2592).
    if data.note_id is not None:
        _validate_note_exists(db, data.note_id, user_id)
    if data.tag_id is not None:
        _validate_tag_exists(db, data.tag_id, user_id)

    note_id = data.note_id
    if note_id is None:
        from services.note_service import create_note as create_note_service

        note_title = f"{data.title}"
        note_content = (
            f"# Objetivo: {data.title}\n\nEscribe aquí tus estrategias, pasos y registros para este objetivo.\n"
        )
        note, _ = create_note_service(
            db,
            title=note_title,
            content=note_content,
            tags=[],
            source="joidy",
            source_path=None,
            sync_goals=False,
            xp_eligible=False,
        )
        # source_path=None can never hit the objectives-folder skip, but
        # create_note's signature admits the sentinel — stay defensive.
        note_id = note.id if note is not None else None

    # client_request_id is transport metadata, not a Goal column — it is
    # excluded here and keyed through client_idempotency instead (#2793).
    goal_data = data.model_dump(exclude={"client_request_id"})
    goal_data["note_id"] = note_id
    goal_data["user_id"] = user_id
    goal = Goal(**goal_data)
    db.add(goal)
    db.commit()
    db.refresh(goal)

    # Vault write is a side effect only — a missing or unwritable
    # vault must not 500 the request; the goal row stands on its own and
    # ``source_path`` simply stays unset (#1478).
    try:
        obj_dir = get_objectives_dir(user_id)
        if obj_dir:
            write_goal_file(db, goal, obj_dir, user_id=user_id)
            # #1583 — ``write_goal_file`` only assigns ``source_path``
            # in-memory, after the operation's last commit; persist it in
            # the same request or the value reached the response but never
            # the DB. Still inside the best-effort guard: a failure here
            # rolls back only the pending ``source_path``, the goal stands.
            db.commit()
    except Exception:
        db.rollback()
        logger.exception("Failed to write goal file")

    response_payload = _serialize_goal(goal, db)
    if data.client_request_id is not None:
        # Lost a same-key race → replay the winner's stored response so both
        # callers converge on the canonical first write (#2793).
        winner = store_replay(
            db,
            user_id=user_id,
            endpoint=ENDPOINT_GOALS_CREATE,
            client_request_id=str(data.client_request_id),
            entity_type=ENTITY_GOAL,
            entity_id=goal.id,
            response=response_payload,
        )
        if winner is not None:
            return winner
    return response_payload


@router.put("/{goal_id}")
def update_goal(
    goal_id: int,
    data: GoalUpdate,
    user_id: int = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Any:
    goal = db.query(Goal).filter(Goal.id == goal_id, Goal.user_id == user_id).first()
    if not goal:
        raise HTTPException(status_code=404, detail="Goal not found")

    update_data = data.model_dump(exclude_none=True)
    content = update_data.pop("content", None)

    if "parent_id" in update_data:
        validate_goal_parent(db, goal_id=goal.id, parent_id=update_data["parent_id"], user_id=user_id)

    # Linked FKs must exist before the setattr loop — a bogus note_id would
    # otherwise 500 on commit and open the linked-note overwrite path (#1319).
    # Owner-scoped like create (#2592).
    if "note_id" in update_data:
        _validate_note_exists(db, update_data["note_id"], user_id)
    if "tag_id" in update_data:
        _validate_tag_exists(db, update_data["tag_id"], user_id)

    previous_title = goal.title
    for field, value in update_data.items():
        setattr(goal, field, value)

    if "title" in update_data and goal.title != previous_title:
        # Keep pristine planning mirrors aligned with the goal they represent.
        # Customized tasks keep both their local and remote user-chosen title,
        # so only mirrors whose payload actually changed need a Google sync.
        linked_tasks = db.query(CalendarTask).filter(CalendarTask.goal_id == goal.id).all()
        synced_tasks = []
        for task in linked_tasks:
            if task.title == previous_title:
                task.title = goal.title
                synced_tasks.append(task)
    else:
        synced_tasks = []

    # #2356 — flag the retitles inside the goal-update transaction: a crash
    # after this commit leaves every mirror consistently re-titled AND queued
    # (flush retries), never some re-titled-but-unsynced and others untouched.
    for task in synced_tasks:
        task_google_sync.queue_sync(db, task)

    db.commit()

    for task in synced_tasks:
        task_google_sync.push_task(db, task)

    if content is not None:
        metadata = {
            "temporality": goal.temporality,
            "context": goal.context,
            "measurement_type": goal.measurement_type,
            "target_value": goal.target_value,
            "current_value": goal.current_value,
            "state": goal.state,
            "fail_config": goal.fail_config,
            "fail_emoji": goal.fail_emoji,
            "color": goal.color,
            "theme": goal.theme,
            "note_id": goal.note_id,
            "tag_id": goal.tag_id,
            "parent_id": goal.parent_id,
            "max_assignment_days": goal.max_assignment_days,
            "is_completed": goal.is_completed,
            "completed_at": goal.completed_at.isoformat() if goal.completed_at else None,
        }
        # #1478 — goal-file sync is best-effort (same guard as create_goal).
        try:
            written = update_goal_file(goal_id, goal.title, content, metadata, user_id=user_id)
            # #1583 — persist the path of the file actually written (it may
            # have just been created if the create-time write failed).
            if written is not None:
                goal.source_path = goal_file_source_path(written, user_id)
                db.commit()
        except Exception:
            db.rollback()
            logger.exception("Failed to write goal file")

        # #1141 — mirror into the linked real note (same as /content save).
        if goal.note_id is not None:
            linked_note = db.query(Note).filter(Note.id == goal.note_id).first()
            if linked_note is not None:
                linked_note.content = sanitize_content(content)
                db.commit()
                write_to_vault(linked_note)
                update_local_mtime(db, linked_note.id, user_id=linked_note.user_id)
                db.commit()

    return _serialize_goal(goal, db)


class GoalSortItem(BaseModel):
    id: int
    priority: int

    @field_validator("priority")
    @classmethod
    def validate_priority(cls, v: int) -> int:
        return _validate_priority_range(v)


class GoalSortRequest(BaseModel):
    items: list[GoalSortItem]


@router.patch("/sort")
def sort_goals(data: GoalSortRequest, user_id: int = Depends(get_current_user), db: Session = Depends(get_db)) -> Any:
    ids = [item.id for item in data.items]
    if len(ids) != len(set(ids)):
        raise HTTPException(status_code=422, detail="Duplicate goal ids in sort payload")

    goals = db.query(Goal).filter(Goal.id.in_(ids), Goal.user_id == user_id).all() if ids else []
    found_ids = {g.id for g in goals}
    missing = [gid for gid in ids if gid not in found_ids]
    if missing:
        raise HTTPException(status_code=404, detail=f"Goals not found: {missing}")

    priority_by_id = {item.id: item.priority for item in data.items}
    for goal in goals:
        goal.priority = priority_by_id[goal.id]
    db.commit()
    return {"updated": len(goals)}


# Execution queue time-of-day threshold: hour < 15 is MORNING, else NIGHT.
# Morning slots target low-friction tasks; night slots focus on deep work (#1198).
EXECUTION_QUEUE_MORNING_CUTOFF_HOUR = 15


@router.get("/execution-queue")
def get_execution_queue(
    context: str = Query("auto", pattern="^(auto|morning|night)$"),
    user_id: int = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Any:
    """Execution mode queue (#1198).

    Resolves active, uncompleted goals ordered by priority DESC, created_at DESC.
    Includes tasks matching the resolved context plus ANY tasks.
    """
    # #1519 — same as list_goals: no evaluator (and no vault writes) on a
    # read; the periodic pass keeps states fresh.
    now_local = get_local_now()

    if context == "auto":
        resolved_context = (
            GoalContext.MORNING if now_local.hour < EXECUTION_QUEUE_MORNING_CUTOFF_HOUR else GoalContext.NIGHT
        )
    elif context == "morning":
        resolved_context = GoalContext.MORNING
    else:
        resolved_context = GoalContext.NIGHT

    goals = (
        db.query(Goal)
        .filter(
            Goal.user_id == user_id,
            Goal.state == GoalState.ACTIVE,
            Goal.is_completed.is_(False),
            Goal.context.in_([resolved_context, GoalContext.ANY]),
        )
        .order_by(Goal.priority.desc(), Goal.created_at.desc())
        .limit(50)
        .all()
    )

    progress_map = get_bulk_goal_progress(goals, db)
    items = [_serialize_goal(g, db, precalculated_progress=progress_map.get(g.id)) for g in goals]

    return {
        "context": resolved_context.value,
        "generated_at": datetime.now(UTC).isoformat(),
        "items": items,
    }


# ─── Weekly goal review (#1817) ────────────────────────────────────────────
# Review scheduling state is persisted in the ``user_settings:goal-review``
# blob (see services/goal_service.py). These routes must stay declared BEFORE
# ``/{goal_id}`` or "review" would be parsed as a goal id.


class GoalReviewSettingsUpdate(BaseModel):
    """Configurable review schedule. ``review_weekday`` follows the
    ``date.weekday()`` convention (0 = Monday … 6 = Sunday)."""

    review_weekday: int | None = None
    ritual_active_goal_cap: int | None = None

    @field_validator("review_weekday")
    @classmethod
    def weekday_range(cls, v: int | None) -> int | None:
        if v is not None and not 0 <= v <= 6:
            raise ValueError("review_weekday must be between 0 (Monday) and 6 (Sunday)")
        return v

    @field_validator("ritual_active_goal_cap")
    @classmethod
    def cap_range(cls, v: int | None) -> int | None:
        if v is not None and not 1 <= v <= MAX_ACTIVE_GOAL_CAP:
            raise ValueError(f"ritual_active_goal_cap must be between 1 and {MAX_ACTIVE_GOAL_CAP}")
        return v


class GoalReviewDecision(BaseModel):
    goal_id: int


class GoalReviewComplete(BaseModel):
    # Skipping is a first-class outcome: it clears the weekly due flag with
    # no penalty, so the user is never forced through the walk (#1817).
    skipped: bool = False


@router.get("/review/status")
def goal_review_status(user_id: int = Depends(get_current_user), db: Session = Depends(get_db)) -> Any:
    return get_goal_review_status(db, user_id)


@router.put("/review/settings")
def goal_review_settings(
    data: GoalReviewSettingsUpdate,
    user_id: int = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Any:
    status = update_goal_review_settings(
        db,
        review_weekday=data.review_weekday,
        ritual_active_goal_cap=data.ritual_active_goal_cap,
        user_id=user_id,
    )
    db.commit()
    return status


@router.post("/review/decision")
def goal_review_decision(
    data: GoalReviewDecision,
    user_id: int = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Any:
    status = record_goal_review_decision(db, data.goal_id, user_id)
    db.commit()
    return status


@router.post("/review/complete")
def goal_review_complete(
    data: GoalReviewComplete,
    user_id: int = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Any:
    status = mark_goal_review_done(db, skipped=data.skipped, user_id=user_id)
    db.commit()
    return status


# ─── Daily goal check-off (#2518) ──────────────────────────────────────────
# A per-goal, per-day "done for today" marker — the daily-acknowledgment twin
# of the streak check-in (POST /personal-streaks/{id}/checkin). Deliberately
# orthogonal to goal measurement: checking off never mutates ``progress_pct``,
# ``current_value`` or ``state``, and awards no XP in v1 (#1828). The day key
# is the client-sent localDayKey (#1306), defaulting server-side to the
# logical (cutoff-aware) today (#1818).
#
# ``GET /day-checks`` must stay declared BEFORE ``/{goal_id}`` routes or
# "day-checks" would be parsed as a goal id.

MAX_DAY_CHECK_HISTORY_DAYS = 5 * 366  # ~5 years — same window as streak check-ins (#1321)
MAX_DAY_CHECK_FUTURE_DAYS = 1  # +1d tolerance: browser-local date may lead server tz (#864)


def _validate_day_check_window(v: date | None) -> date | None:
    """Reject day keys outside [today - ~5y, today + 1d] (streak bounds)."""
    if v is None:
        return v
    today = get_logical_today()
    if v < today - timedelta(days=MAX_DAY_CHECK_HISTORY_DAYS):
        raise ValueError("check_date cannot be more than ~5 years in the past")
    if v > today + timedelta(days=MAX_DAY_CHECK_FUTURE_DAYS):
        raise ValueError("check_date cannot be in the future")
    return v


def _check_day_window_422(v: date) -> date:
    """HTTP 422 wrapper for day keys arriving as query params."""
    try:
        _validate_day_check_window(v)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return v


class GoalDayCheckIn(BaseModel):
    # extra="forbid" turns mass-assignment attempts (e.g. user_id,
    # checked_at — server-computed fields) into a loud 422 (#1321).
    model_config = ConfigDict(extra="forbid")

    check_date: date | None = None
    source: Literal["manual", "ritual", "system"] = "manual"

    @field_validator("check_date")
    @classmethod
    def check_date_in_window(cls, v: date | None) -> date | None:
        return _validate_day_check_window(v)


def _serialize_day_check(check: GoalDayCheck) -> dict:
    return {
        "id": check.id,
        "goal_id": check.goal_id,
        "check_date": check.check_date.isoformat(),
        "checked_at": check.checked_at.isoformat() if check.checked_at else None,
        "source": check.source,
    }


def _get_goal_or_404(db: Session, goal_id: int, user_id: int) -> Goal:
    goal = db.query(Goal).filter(Goal.id == goal_id, Goal.user_id == user_id).first()
    if not goal:
        raise HTTPException(status_code=404, detail="Goal not found")
    return goal


def _get_day_check(db: Session, goal_id: int, day: date, user_id: int) -> GoalDayCheck | None:
    return (
        db.query(GoalDayCheck)
        .filter(
            GoalDayCheck.goal_id == goal_id,
            GoalDayCheck.check_date == day,
            GoalDayCheck.user_id == user_id,
        )
        .first()
    )


@router.get("/day-checks")
def list_day_checks(
    check_date: date | None = Query(None),
    user_id: int = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Any:
    """All goal day-checks for one local day (#2518).

    The /today page pulls this once to render the n/m done state instead of
    one request per goal (no N+1). Defaults to the logical today.
    """
    day = check_date or get_logical_today()
    _check_day_window_422(day)
    checks = (
        db.query(GoalDayCheck)
        .filter(
            GoalDayCheck.user_id == user_id,
            GoalDayCheck.check_date == day,
        )
        .order_by(GoalDayCheck.goal_id)
        .all()
    )
    return {
        "date": day.isoformat(),
        "goal_ids": [c.goal_id for c in checks],
        "total": len(checks),
        "checks": [_serialize_day_check(c) for c in checks],
    }


@router.post("/{goal_id}/checkin")
def checkin_goal_day(
    goal_id: int,
    data: GoalDayCheckIn | None = None,
    user_id: int = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Any:
    """Mark a goal as done for the given local day (idempotent per goal+day)."""
    if data is None:
        data = GoalDayCheckIn()

    goal = _get_goal_or_404(db, goal_id, user_id)
    day = data.check_date or get_logical_today()
    check = _get_day_check(db, goal_id, day, user_id)
    already_checked = check is not None
    if check is None:
        check = GoalDayCheck(
            goal_id=goal_id,
            user_id=user_id,
            check_date=day,
            source=data.source,
        )
        db.add(check)
        try:
            db.commit()
        except IntegrityError:
            # A concurrent POST won the (goal_id, check_date) race — its row is
            # the canonical check; idempotent semantics hold either way.
            db.rollback()
            check = _get_day_check(db, goal_id, day, user_id)
            already_checked = True
        else:
            db.refresh(check)

    return {
        "goal": _serialize_goal(goal, db),
        "day_check": _serialize_day_check(check) if check is not None else None,
        "check_date": day.isoformat(),
        "checked_today": True,
        "already_checked": already_checked,
    }


@router.delete("/{goal_id}/checkin")
def uncheck_goal_day(
    goal_id: int,
    check_date: date | None = Query(None),
    user_id: int = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Any:
    """Remove a day's check-off (mis-tap). Idempotent — unchecking a day with
    no check is a no-op, mirroring DELETE /personal-streaks/{id}/checkin."""
    goal = _get_goal_or_404(db, goal_id, user_id)
    day = check_date or get_logical_today()
    _check_day_window_422(day)

    check = _get_day_check(db, goal_id, day, user_id)
    removed = False
    if check is not None:
        db.delete(check)
        db.commit()
        removed = True

    return {
        "goal": _serialize_goal(goal, db),
        "day_check": None,
        "check_date": day.isoformat(),
        "checked_today": False,
        "removed": removed,
    }


# Non-terminal state transitions with side-effect symmetry to /fail:
# allowed only between ACTIVE and PAUSED — terminal states still require
# their dedicated endpoints (or PUT for un-complete, per #1319 semantics).
_GOAL_PAUSE_SOURCES = frozenset({GoalState.ACTIVE, GoalState.PAUSED})


def _set_goal_pause_state(db: Session, goal_id: int, target: GoalState, user_id: int) -> Goal:
    goal = db.query(Goal).filter(Goal.id == goal_id, Goal.user_id == user_id).first()
    if not goal:
        raise HTTPException(status_code=404, detail="Goal not found")
    if goal.state == target:
        return goal  # Idempotent — replaying pause/resume is a no-op.
    if goal.state not in _GOAL_PAUSE_SOURCES:
        raise HTTPException(
            status_code=409,
            detail=f"Cannot {target.value.lower()} a goal in state {goal.state.value}",
        )
    goal.state = target
    goal.current_value = get_goal_progress(goal, db)
    db.commit()
    db.refresh(goal)

    # #1478 — goal-file sync is best-effort (same guard as fail_goal).
    try:
        obj_dir = get_objectives_dir(user_id)
        if obj_dir:
            write_goal_file(db, goal, obj_dir, user_id=user_id)
            db.commit()
    except Exception:
        db.rollback()
        logger.exception("Failed to write goal file")

    return goal


@router.post("/{goal_id}/pause")
def pause_goal(goal_id: int, user_id: int = Depends(get_current_user), db: Session = Depends(get_db)) -> Any:
    """ACTIVE → PAUSED: drops the goal out of the execution queue and every
    active listing without cancelling it (#1817)."""
    return _serialize_goal(_set_goal_pause_state(db, goal_id, GoalState.PAUSED, user_id), db)


@router.post("/{goal_id}/resume")
def resume_goal(goal_id: int, user_id: int = Depends(get_current_user), db: Session = Depends(get_db)) -> Any:
    """PAUSED → ACTIVE (#1817)."""
    return _serialize_goal(_set_goal_pause_state(db, goal_id, GoalState.ACTIVE, user_id), db)


@router.get("/{goal_id}")
def get_goal(goal_id: int, user_id: int = Depends(get_current_user), db: Session = Depends(get_db)) -> Any:
    goal = db.query(Goal).filter(Goal.id == goal_id, Goal.user_id == user_id).first()
    if not goal:
        raise HTTPException(status_code=404, detail="Goal not found")
    return _serialize_goal(goal, db)


@router.get("/{goal_id}/content")
def get_goal_content(goal_id: int, user_id: int = Depends(get_current_user), db: Session = Depends(get_db)) -> Any:
    goal = db.query(Goal).filter(Goal.id == goal_id, Goal.user_id == user_id).first()
    if not goal:
        raise HTTPException(status_code=404, detail="Goal not found")

    # #1141 — when the goal is linked to a real note, the note is the source
    # of truth for its content; the editor reads/writes the note, not the
    # auto-generated goal file.
    if goal.note_id is not None:
        linked_note = db.query(Note).filter(Note.id == goal.note_id).first()
        if linked_note is not None:
            return {
                "title": goal.title,
                "content": linked_note.content or "",
                "temporality": goal.temporality,
                "measurement_type": goal.measurement_type,
                "target_value": goal.target_value,
                "state": goal.state,
                "fail_config": goal.fail_config,
                "fail_emoji": goal.fail_emoji,
                "color": goal.color,
                "theme": goal.theme,
                "note_id": goal.note_id,
                "tag_id": goal.tag_id,
                "max_assignment_days": goal.max_assignment_days,
            }

    # ``read_goal_file`` reaches the vault via ``get_objectives_dir``'s
    # mkdir — an unwritable vault must not 500 a read that has a DB
    # fallback (#1478).
    try:
        file_data = read_goal_file(goal_id, user_id)
    except Exception:
        logger.exception("Failed to read goal file")
        file_data = None
    if file_data:
        return file_data

    return {
        "title": goal.title,
        "content": goal.description or "",
        "temporality": goal.temporality,
        "measurement_type": goal.measurement_type,
        "target_value": goal.target_value,
        "state": goal.state,
        "fail_config": goal.fail_config,
        "fail_emoji": goal.fail_emoji,
        "color": goal.color,
        "theme": goal.theme,
        "note_id": goal.note_id,
        "tag_id": goal.tag_id,
        "max_assignment_days": goal.max_assignment_days,
    }


@router.post("/{goal_id}/content")
def save_goal_content(
    goal_id: int,
    data: GoalContent,
    user_id: int = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Any:
    goal = db.query(Goal).filter(Goal.id == goal_id, Goal.user_id == user_id).first()
    if not goal:
        raise HTTPException(status_code=404, detail="Goal not found")

    # FK targets must exist before linking — a bogus note_id used to 500 on
    # commit and let clients aim the linked-note overwrite below at any
    # note they chose (#1319). ``None`` unlinks, which is allowed. The
    # checks are owner-scoped so re-parsing a foreign note_id/tag_id here
    # gets the same 404 as create/update (#2592).
    if data.note_id is not None:
        _validate_note_exists(db, data.note_id, user_id)
    if data.tag_id is not None:
        _validate_tag_exists(db, data.tag_id, user_id)

    goal.title = data.title
    goal.description = data.content
    goal.temporality = data.temporality
    goal.measurement_type = data.measurement_type
    goal.target_value = data.target_value
    # #1319 — data.state is deliberately NOT applied: the editor echoes the
    # current state back in every save, and mass-assigning it let clients
    # fabricate COMPLETED goals bypassing /complete (XP, completed_at,
    # snowball). Transitions: PUT /goals/{id} or /complete|/fail.
    goal.fail_config = data.fail_config
    goal.fail_emoji = data.fail_emoji
    goal.color = data.color
    goal.theme = data.theme
    goal.note_id = data.note_id
    goal.tag_id = data.tag_id
    validate_goal_parent(db, goal_id=goal.id, parent_id=data.parent_id, user_id=user_id)
    goal.parent_id = data.parent_id
    goal.max_assignment_days = data.max_assignment_days

    # #1141 — if the goal is linked to a real note, the written content must
    # land in that note instead of only the goal note file. Update directly
    # (not via update_note) so sync_goals_from_note does not flag this goal
    # as pending_removal when the note content lacks goal markers.
    linked_note = None
    if goal.note_id is not None:
        linked_note = db.query(Note).filter(Note.id == goal.note_id).first()
        if linked_note is not None:
            linked_note.content = sanitize_content(data.content)

    db.commit()

    # #1478 — goal-file sync is best-effort (same guard as create_goal).
    try:
        obj_dir = get_objectives_dir(user_id)
        if obj_dir:
            metadata = {
                "temporality": goal.temporality,
                "context": goal.context,
                "measurement_type": goal.measurement_type,
                "target_value": goal.target_value,
                "current_value": goal.current_value,
                "state": goal.state,
                "fail_config": goal.fail_config,
                "fail_emoji": goal.fail_emoji,
                "color": goal.color,
                "theme": goal.theme,
                "note_id": goal.note_id,
                "tag_id": goal.tag_id,
                "parent_id": goal.parent_id,
                "max_assignment_days": goal.max_assignment_days,
                "is_completed": goal.is_completed,
                "completed_at": goal.completed_at.isoformat() if goal.completed_at else None,
            }
            written = update_goal_file(goal_id, data.title, data.content, metadata, user_id=user_id)
            # #1583 — same in-request source_path persistence as update_goal.
            if written is not None:
                goal.source_path = goal_file_source_path(written, user_id)
                db.commit()
    except Exception:
        db.rollback()
        logger.exception("Failed to write goal file")

    if linked_note is not None:
        write_to_vault(linked_note)
        update_local_mtime(db, linked_note.id, user_id=linked_note.user_id)
        db.commit()

    return _serialize_goal(goal, db)


@router.post("/{goal_id}/complete")
def complete_goal(
    goal_id: int,
    background_tasks: BackgroundTasks,
    user_id: int = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Any:
    goal = db.query(Goal).filter(Goal.id == goal_id, Goal.user_id == user_id).first()
    if not goal:
        raise HTTPException(status_code=404, detail="Goal not found")

    # #1320 — completing is terminal and idempotent: replaying /complete on an
    # already-completed goal is a no-op, not another +50 XP mint.
    if goal.is_completed or goal.state == GoalState.COMPLETED:
        gami = no_award_result(db, "Goal already completed", user_id=user_id)
        return {"goal": _serialize_goal(goal, db), "gamification": vars(gami), "already_completed": True}

    was_failed = goal.state == GoalState.FAILED
    old_current = goal.current_value

    goal.is_completed = True
    goal.state = GoalState.COMPLETED
    goal.completed_at = datetime.now(UTC)
    goal.current_value = get_goal_progress(goal, db)

    # Adjust descendant goals if this was a late completion of a failed goal
    child = None
    if was_failed:
        child = (
            db.query(Goal)
            .filter(
                Goal.user_id == user_id,
                Goal.title == goal.title,
                Goal.state == GoalState.ACTIVE,
                Goal.created_at > goal.created_at,
            )
            .order_by(Goal.created_at.asc())
            .first()
        )
        if child and goal.fail_config == GoalFailConfig.SNOWBALL:
            shortfall = max(0.0, goal.target_value - old_current)
            child.target_value = max(goal.target_value, child.target_value - shortfall)
            db.add(child)

    gami = process_event(
        db,
        "goal_completed",
        {"goal_id": goal_id, "title": goal.title},
        dedup_key=f"goal:{goal_id}",
        user_id=user_id,
    )
    db.commit()
    # Realtime fan-out (#2738): the Android companion maps this broadcast to a
    # native notification. Best-effort — a dropped frame never fails the
    # completion itself (matches the xp_gained broadcast inside process_event).
    try:
        from routers.websocket import broadcast_goal_completed

        broadcast_goal_completed(goal.id, goal.title, user_id=user_id)
    except Exception:
        logger.warning("Failed to broadcast goal_completed", exc_info=True)
    # Ritual wiring (#1816): if this goal is the primary of today's completed
    # Startup plan, pay ``ritual_primary_completed`` (dedup-keyed per ritual day).
    ritual_service.award_primary_completion(db, goal_id=goal_id, user_id=user_id)
    try:
        from services.joidy_vault_writer import write_daily

        write_daily(db, user_id=user_id)
    except Exception:
        logger.warning("Failed to refresh daily note after goal completion", exc_info=True)
    db.refresh(goal)
    if child:
        db.refresh(child)

    # Sync updates back to the vault — best-effort (#1478).
    try:
        obj_dir = get_objectives_dir(user_id)
        if obj_dir:
            write_goal_file(db, goal, obj_dir, user_id=user_id)
            if child:
                write_goal_file(db, child, obj_dir, user_id=user_id)
            # #1583 — persist the source_path assignments in-request (see
            # create_goal); the snowball child's path is committed too.
            db.commit()
    except Exception:
        db.rollback()
        logger.exception("Failed to write goal file")

    return {"goal": _serialize_goal(goal, db), "gamification": vars(gami)}


@router.post("/{goal_id}/fail")
def fail_goal(
    goal_id: int,
    user_id: int = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Any:
    goal = db.query(Goal).filter(Goal.id == goal_id, Goal.user_id == user_id).first()
    if not goal:
        raise HTTPException(status_code=404, detail="Goal not found")

    goal.state = GoalState.FAILED
    goal.current_value = get_goal_progress(goal, db)
    db.commit()
    db.refresh(goal)

    # #1478 — goal-file sync is best-effort (same guard as create_goal).
    try:
        obj_dir = get_objectives_dir(user_id)
        if obj_dir:
            write_goal_file(db, goal, obj_dir, user_id=user_id)
            # #1583 — persist source_path in-request (see create_goal).
            db.commit()
    except Exception:
        db.rollback()
        logger.exception("Failed to write goal file")

    return _serialize_goal(goal, db)


@router.delete("/{goal_id}", status_code=204)
def delete_goal(goal_id: int, user_id: int = Depends(get_current_user), db: Session = Depends(get_db)) -> None:
    goal = db.query(Goal).filter(Goal.id == goal_id, Goal.user_id == user_id).first()
    if not goal:
        raise HTTPException(status_code=404, detail="Goal not found")

    # Removing the vault file is best-effort too — the DB row must go away
    # even when the vault is unwritable (#1478).
    try:
        delete_goal_file(goal_id, user_id)
    except Exception:
        logger.exception("Failed to delete goal file")

    # Goal-linked calendar tasks own mirrored Google events. Remove the remote
    # copy first, then either delete pristine planning mirrors or orphan
    # customized tasks so Google never keeps a duplicate of the deleted goal.
    linked_tasks = db.query(CalendarTask).filter(CalendarTask.goal_id == goal.id).all()
    for task in linked_tasks:
        task_google_sync.unpublish_task(db, task)
        if (
            task.title == goal.title
            and task.start_time is None
            and task.end_time is None
            and task.recurrence.value == "NONE"
            and task.reminder_minutes is None
            and task.color is None
            and not task.done
        ):
            db.delete(task)
        else:
            task.goal_id = None
            task.google_event_id = None
    # Tombstone for client-sync pulls (#2793) — same transaction as the row.
    from services.client_sync import ENTITY_GOAL, record_tombstone

    record_tombstone(db, entity_type=ENTITY_GOAL, entity_id=goal.id, user_id=user_id)
    db.delete(goal)
    db.commit()


class ResolveRemoval(BaseModel):
    # Whitelisted (#1332): an arbitrary string used to reach the service and
    # silently clear pending_removal without applying any resolution.
    action: Literal["delete", "manual", "cancel"]


@router.post("/{goal_id}/resolve-removal")
def resolve_removal(
    goal_id: int,
    data: ResolveRemoval,
    user_id: int = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Any:
    goal = resolve_pending_removal(db, goal_id, data.action, user_id)
    db.commit()
    if goal is None and data.action == "delete":
        return {"status": "deleted"}
    if goal is None:
        raise HTTPException(status_code=404, detail="Goal not found")
    return _serialize_goal(goal, db)
