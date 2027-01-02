import json
import logging
import re
from datetime import UTC, date, datetime, timedelta
from typing import Any

from models.goal import (
    Goal,
    GoalFailConfig,
    GoalMeasurement,
    GoalState,
    GoalTemporality,
)
from models.note import Note, NoteTag
from repositories import GoalRepository
from services import kv_settings
from services.exceptions import (
    GoalNotFound,
    GoalParentCycleError,
    GoalParentNotFoundError,
    GoalSelfParentError,
)
from services.timezone_utils import get_local_now, get_local_today
from sqlalchemy import func
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)


def validate_goal_parent(db: Session, goal_id: int | None, parent_id: int | None, user_id: int = 1) -> None:
    """Ensure setting ``parent_id`` on a goal does not create a cycle.

    A goal cannot be its own parent, and the parent chain starting from
    ``parent_id`` must not lead back to ``goal_id``. Also verifies the parent
    exists *and belongs to the same user* — parenting onto another tenant's
    goal is rejected like a missing goal (#2592). Without this, recursive
    hierarchy queries can loop indefinitely (#412).
    """
    if parent_id is None:
        return
    if goal_id is not None and parent_id == goal_id:
        raise GoalSelfParentError()

    visited: set[int] = set()
    if goal_id is not None:
        visited.add(goal_id)
    current: int | None = parent_id
    while current is not None:
        if current in visited:
            raise GoalParentCycleError()
        visited.add(current)
        parent = db.query(Goal).filter(Goal.id == current, Goal.user_id == user_id).first()
        if not parent:
            raise GoalParentNotFoundError()
        current = parent.parent_id


def _parse_temporality(text: str) -> GoalTemporality:
    if not text:
        return GoalTemporality.ONEOFF
    text = text.lower()
    if text in ["diario", "daily"]:
        return GoalTemporality.DAILY
    if text in ["semanal", "weekly"]:
        return GoalTemporality.WEEKLY
    if text in ["mensual", "monthly"]:
        return GoalTemporality.MONTHLY
    if text in ["anual", "annual"]:
        return GoalTemporality.ANNUAL
    if text in ["oneoff", "one-off", "unica", "única", "once", "indefinido", "indefinida"]:
        return GoalTemporality.ONEOFF
    return GoalTemporality.ONEOFF


def _parse_fail_config(text: str) -> GoalFailConfig:
    if not text:
        return GoalFailConfig.STATIC
    text = text.lower()
    if text in ["rollover", "traspaso"]:
        return GoalFailConfig.ROLLOVER
    if text in ["snowball", "acumulativo"]:
        return GoalFailConfig.SNOWBALL
    return GoalFailConfig.STATIC


def _is_word_token(token: str) -> bool:
    return bool(token) and all(ch.isalnum() or ch == "_" for ch in token)


def _extract_goal_line_parts(line: str) -> tuple[str, str | None, str | None] | None:
    """Extract ``(title, period, fail_mode)`` from a ``# Objetivo:`` line in O(n) time."""
    n = len(line)
    pos = 0
    while pos < n:
        idx = line.find("#", pos)
        if idx == -1:
            return None
        j = idx + 1
        while j < n and line[j] in (" ", "\t"):
            j += 1
        if line[j : j + 9].lower() == "objetivo:":
            raw_rest = line[j + 9 :]
            fail_mode: str | None = None
            period: str | None = None

            if raw_rest and not raw_rest[-1].isspace():
                parts = raw_rest.rsplit(None, 1)
                if len(parts) == 2 and parts[1].startswith("%") and _is_word_token(parts[1][1:]):
                    fail_mode = parts[1][1:]
                    raw_rest = parts[0].rstrip(" \t")
                elif (
                    len(parts) == 1
                    and raw_rest[:1] in (" ", "\t")
                    and parts[0].startswith("%")
                    and _is_word_token(parts[0][1:])
                ):
                    fail_mode = parts[0][1:]
                    raw_rest = ""

            if raw_rest and not raw_rest[-1].isspace():
                parts = raw_rest.rsplit(None, 1)
                if len(parts) == 2 and parts[1].startswith("@") and _is_word_token(parts[1][1:]):
                    period = parts[1][1:]
                    raw_rest = parts[0].rstrip(" \t")
                elif (
                    len(parts) == 1
                    and raw_rest[:1] in (" ", "\t")
                    and parts[0].startswith("@")
                    and _is_word_token(parts[0][1:])
                ):
                    period = parts[0][1:]
                    raw_rest = ""

            title = raw_rest.strip() or "Unnamed Goal"
            return title, period, fail_mode
        pos = idx + 1
    return None


def parse_goals_from_content(content: str) -> list[dict]:
    """
    Parses lines like: # Objetivo: [Meta] [Unidad] @Periodo %Modo_Falla
    Returns a list of dicts with extracted data.
    """
    goals = []
    for line in content.splitlines():
        extracted = _extract_goal_line_parts(line)
        if extracted is None:
            continue
        title, period, fail_mode = extracted

        # Simple heuristic to extract numbers from title for target_value
        # Example: "5 notas", target = 5. "10 pages", target = 10.
        target_value = 1.0
        measurement_type = GoalMeasurement.BOOLEAN

        num_match = re.search(r"\b(\d+(?:\.\d+)?)\b", title)
        if num_match:
            target_value = float(num_match.group(1))
            measurement_type = GoalMeasurement.COUNT

        goals.append(
            {
                "title": title,
                "temporality": _parse_temporality(period or ""),
                "has_explicit_temporality": period is not None,
                "fail_config": _parse_fail_config(fail_mode or ""),
                "target_value": target_value,
                "measurement_type": measurement_type,
                "state": GoalState.ACTIVE,
            }
        )
    return goals


_GOAL_FILE_FRONTMATTER = re.compile(r"\A---[ \t]*\r?\n(.*?)\r?\n---", re.DOTALL)
_JOIDY_MANAGED_FRONTMATTER = re.compile(r"^joidy_managed:[ \t]*true[ \t]*$", re.MULTILINE | re.IGNORECASE)


def _is_joidy_goal_file(content: str) -> bool:
    """True when ``content`` is a joidy-managed goal file (``joidy_managed: true``
    frontmatter).

    Those files are machine-owned artifacts: the ``# Objetivo:`` line inside
    them is joidy's own note template (``create_goal`` seeds the linked note
    with it and ``write_goal_file`` copies it into ``Objetivos/``), not a user
    goal declaration. Parsing them through ``sync_goals_from_note`` spawned
    duplicate ghost goals — the note a goal file indexes is not the note the
    goal is linked to, so the title match never hit and every vault
    (re)import or file move created a fresh all-defaults goal. The real goal
    is tracked via the file's ``goal_id`` frontmatter
    (``restore_goals_from_vault``), never via marker parsing.
    """
    m = _GOAL_FILE_FRONTMATTER.match(content or "")
    return m is not None and bool(_JOIDY_MANAGED_FRONTMATTER.search(m.group(1)))


def sync_goals_from_note(db: Session, note_id: int, content: str) -> None:
    """
    Syncs the parsed goals into the database for a specific note.
    - Creates new ones if not found.
    - Deactivates or drops old ones? For safety, we just add missing ones.
    (Bidirectional implies keeping them in sync, for now we will recreate or update based on title)
    """
    if _is_joidy_goal_file(content):
        return
    parsed_goals = parse_goals_from_content(content)

    # The goals a note spawns belong to the note's owner (#2592). ``user_id``
    # lands on notes in the parallel #2591 slice, so fall back to the
    # bootstrap admin while the column does not exist yet.
    note = db.get(Note, note_id)
    owner_id = getattr(note, "user_id", 1) if note is not None else 1

    # Get existing goals linked to this note — scoped to the note owner so a
    # sync can never rewrite another tenant's goal rows (#2592).
    existing_goals = GoalRepository(db).get_by_note(note_id, user_id=owner_id)
    existing_by_title = {g.title.strip().lower(): g for g in existing_goals}

    # Update or Create
    processed_titles = set()
    for pdata in parsed_goals:
        raw_title = pdata["title"]
        norm_title = raw_title.strip().lower()
        processed_titles.add(norm_title)

        if norm_title in existing_by_title:
            g = existing_by_title[norm_title]
            if pdata.get("has_explicit_temporality"):
                g.temporality = pdata["temporality"]
            g.fail_config = pdata["fail_config"]
            # Only update target if not already completed? We can overwrite.
            if g.state == GoalState.ACTIVE:
                g.target_value = pdata["target_value"]
                g.measurement_type = pdata["measurement_type"]
        else:
            new_goal = Goal(
                title=raw_title,
                temporality=pdata["temporality"],
                fail_config=pdata["fail_config"],
                target_value=pdata["target_value"],
                measurement_type=pdata["measurement_type"],
                state=GoalState.ACTIVE,
                note_id=note_id,
                user_id=owner_id,
            )
            GoalRepository(db).add(new_goal)

    # Flag goals that were removed from the note content as pending_removal
    # instead of silently cancelling — the user decides via the Modal de Consistencia
    for g in existing_goals:
        if g.title.strip().lower() not in processed_titles and g.state in (GoalState.ACTIVE, GoalState.PAUSED):
            g.pending_removal = True

    db.flush()


def resolve_pending_removal(db: Session, goal_id: int, action: str, user_id: int = 1) -> Goal | None:
    """
    Resolve a pending_removal goal.
    action: 'delete' — remove the goal entirely
            'manual' — keep the goal but unlink it from the note (convert to manual tracking)
            'cancel' — cancel the goal (archive without penalty)
    ``user_id`` scopes the lookup to the caller's tenant (#2592).
    """
    goal = db.query(Goal).filter(Goal.id == goal_id, Goal.user_id == user_id).first()
    if not goal:
        return None

    goal.pending_removal = False

    if action == "delete":
        # Tombstone for client-sync pulls (#2793) — flushed with the row
        # delete, committed by the caller.
        from services.client_sync import ENTITY_GOAL, record_tombstone

        record_tombstone(db, entity_type=ENTITY_GOAL, entity_id=goal.id, user_id=user_id)
        GoalRepository(db).delete(goal)
        db.flush()
        return None
    elif action == "cancel":
        goal.state = GoalState.CANCELLED
    elif action == "manual":
        goal.note_id = None  # Unlink from note, keep as manual goal

    db.flush()
    return goal


def get_goal_progress(goal: Goal, db: Session) -> float:
    if goal.tag_id and goal.measurement_type == GoalMeasurement.COUNT:
        query = db.query(NoteTag).join(NoteTag.note).filter(NoteTag.tag_id == goal.tag_id)
        # Filter notes based on the goal's created_at (representing the start of the period)
        query = query.filter(Note.created_at >= goal.created_at)
        return float(query.count())
    return goal.current_value


def get_bulk_goal_progress(goals: list[Goal], db: Session) -> dict[int, float]:
    """Bulk retrieve goal progress to prevent N+1 queries."""
    result = {}
    count_goals = [g for g in goals if g.tag_id and g.measurement_type == GoalMeasurement.COUNT]

    if count_goals:
        goal_ids = [g.id for g in count_goals]
        from models.note import Note, NoteTag
        from sqlalchemy import func

        stmt = (
            db.query(Goal.id, func.count(Note.id))
            .outerjoin(NoteTag, NoteTag.tag_id == Goal.tag_id)
            .outerjoin(Note, (Note.id == NoteTag.note_id) & (Note.created_at >= Goal.created_at))
            .filter(Goal.id.in_(goal_ids))
            .group_by(Goal.id)
        )
        for goal_id, count in stmt.all():
            result[goal_id] = float(count)

    for g in goals:
        if g.id not in result:
            result[g.id] = g.current_value

    return result


def evaluate_active_goals(db: Session) -> None:
    """Apply time-based goal state transitions for every active goal.

    Side effects: marks expired goals COMPLETED/FAILED, rolls ROLLOVER
    goals into a new period, spawns SNOWBALL successors, syncs goal files
    into the vault and commits the session. It therefore runs on the
    periodic background pass (``run_goal_evaluation_pass``, #1519) —
    never inside a GET endpoint.
    """
    now = datetime.now(UTC)
    # Local midnight is deliberate (#1818 audit): goal expiry/rot/weekly review are calendar-deadline semantics.
    today = get_local_today()
    active_goals = GoalRepository(db).get_active()

    # Bulk-load progress for all active goals once to avoid N+1 queries
    # inside the expiration loop below.
    progress_by_goal = get_bulk_goal_progress(active_goals, db)

    for goal in active_goals:
        expired = False
        if goal.temporality == GoalTemporality.DAILY:
            # We assume it expires at the end of the created_at day
            if today > goal.created_at.date():
                expired = True
        elif goal.temporality == GoalTemporality.WEEKLY:
            if (today - goal.created_at.date()).days >= 7:
                expired = True
        elif goal.temporality == GoalTemporality.MONTHLY:
            # Expire after ~30 days rather than on month boundary, so a goal
            # created on the 31st doesn't expire on the 1st of the next month.
            if (today - goal.created_at.date()).days >= 30:
                expired = True
        elif goal.temporality == GoalTemporality.ANNUAL:
            if today.year != goal.created_at.year:
                expired = True

        if goal.temporality == GoalTemporality.ONEOFF:
            progress = progress_by_goal.get(goal.id, 0.0)
            if progress >= goal.target_value:
                goal.state = GoalState.COMPLETED
                goal.is_completed = True
                goal.completed_at = now
                goal.current_value = progress
            continue

        if expired:
            _process_goal_failure(db, goal, now, progress_by_goal.get(goal.id))

    db.commit()


def run_goal_evaluation_pass() -> None:
    """Run one ``evaluate_active_goals`` pass on its own session.

    Called by the API's periodic evaluator task (#1519). Keeping session
    ownership here lets the async loop stay a dumb scheduler: a failure
    mid-pass rolls back on session close and is retried on the next tick.

    The same cadence drives the once-a-day event-table retention prune
    (#2279). It runs after the eval commit and is failure-isolated — a
    retention bug must never mark the goal pass itself as failed.
    """
    from database import SessionLocal
    from services.event_retention import run_daily_retention_prune

    with SessionLocal() as db:
        evaluate_active_goals(db)
        try:
            run_daily_retention_prune(db)
        except Exception:
            db.rollback()
            logger.exception("Event retention prune failed; retrying next pass")


def _process_goal_failure(db: Session, goal: Goal, now: datetime, progress: float | None = None) -> None:
    if progress is None:
        progress = get_goal_progress(goal, db)

    if progress >= goal.target_value:
        goal.state = GoalState.COMPLETED
        goal.is_completed = True
        goal.completed_at = now
        goal.current_value = progress
        return

    new_goal = None
    if goal.fail_config == GoalFailConfig.ROLLOVER:
        # Rollover goals carry over seamlessly without generating a FAILED entry in history.
        goal.state = GoalState.ACTIVE
        goal.created_at = now
        goal.current_value = 0.0
    elif goal.fail_config == GoalFailConfig.SNOWBALL:
        # Snowball goals mark the expired period's goal as FAILED (recording 1 failed goal in history for that day),
        # then spawn the accumulated goal for the new period.
        shortfall = max(0.0, goal.target_value - progress)
        new_target = goal.target_value + shortfall

        goal.state = GoalState.FAILED
        goal.current_value = progress

        new_goal = Goal(
            title=goal.title,
            description=goal.description,
            temporality=goal.temporality,
            measurement_type=goal.measurement_type,
            target_value=new_target,
            current_value=0.0,
            state=GoalState.ACTIVE,
            fail_config=goal.fail_config,
            fail_emoji=goal.fail_emoji,
            color=goal.color,
            theme=goal.theme,
            note_id=goal.note_id,
            tag_id=goal.tag_id,
            parent_id=goal.parent_id or goal.id,
            priority=goal.priority,
            # The evaluator is a background pass over every tenant's goals —
            # the snowball successor must stay in the same tenant (#2592).
            user_id=goal.user_id,
        )
        GoalRepository(db).add(new_goal)
    else:
        goal.state = GoalState.FAILED
        goal.current_value = progress

    if new_goal:
        db.flush()

    try:
        from services.joidy_vault_writer import get_objectives_dir, write_goal_file

        # The evaluator sweeps every tenant's goals — the vault write must
        # land in the goal owner's root, not the bootstrap vault (#2595).
        obj_dir = get_objectives_dir(goal.user_id)
        if obj_dir:
            write_goal_file(db, goal, obj_dir, user_id=goal.user_id)
            if new_goal:
                write_goal_file(db, new_goal, obj_dir, user_id=goal.user_id)
    except Exception:
        logger.exception("Failed to write updated goal file")


def get_goal_streak(db: Session, user_id: int = 1) -> dict:
    """
    Calculate the current streak of consecutive days with at least one
    completed daily goal, counting backwards from today — scoped to the
    authenticated user's goals (#2592).
    Also returns the best (longest) streak ever.
    """
    # Fetch only the distinct completion dates instead of hydrating every
    # completed daily Goal row (#2019). ``func.date`` on the naive DateTime
    # column matches ``completed_at.date()`` exactly on both dialects;
    # Postgres returns ``date`` objects, sqlite returns ISO strings.
    rows = (
        db.query(func.date(Goal.completed_at))
        .filter(
            Goal.user_id == user_id,
            Goal.temporality == GoalTemporality.DAILY,
            Goal.state == GoalState.COMPLETED,
            Goal.completed_at.isnot(None),
        )
        .distinct()
        .all()
    )
    completion_dates = {row[0] if isinstance(row[0], date) else date.fromisoformat(str(row[0])) for row in rows}

    if not completion_dates:
        return {"current_streak": 0, "best_streak": 0}

    # Current streak: count backwards from today
    today = get_local_today()
    current_streak = 0
    day = today
    while day in completion_dates:
        current_streak += 1
        day -= timedelta(days=1)

    # Best streak: sort all dates and find longest consecutive run
    sorted_dates = sorted(completion_dates)
    best_streak = 1
    run = 1
    for i in range(1, len(sorted_dates)):
        if (sorted_dates[i] - sorted_dates[i - 1]).days == 1:
            run += 1
            best_streak = max(best_streak, run)
        else:
            run = 1

    return {"current_streak": current_streak, "best_streak": best_streak}


# ─── Weekly goal review (#1817) ────────────────────────────────────────────
#
# Scheduling state lives in the generic per-user settings store
# (``system_config`` namespaced under ``user_settings:``, the same mechanism
# ``routers/user_settings.py`` exposes) under the ``goal-review`` key, so the
# standalone /goals/review page — and later the daily-startup ritual step
# (#1807) — share one source of truth. The blob carries its own defaults, so
# no migration is needed.

GOAL_REVIEW_SETTINGS_KEY = "user_settings:goal-review"
# ``date.weekday()`` convention: 0 = Monday … 6 = Sunday.
DEFAULT_REVIEW_WEEKDAY = 0
DEFAULT_ACTIVE_GOAL_CAP = 7
MAX_ACTIVE_GOAL_CAP = 99

_DEFAULT_REVIEW_STATE: dict[str, Any] = {
    "last_weekly_review_at": None,
    "review_weekday": DEFAULT_REVIEW_WEEKDAY,
    "ritual_active_goal_cap": DEFAULT_ACTIVE_GOAL_CAP,
    # ``review_cycle`` is the scheduled date (ISO) the ``decided_ids`` belong
    # to; ids already decided this cycle let an interrupted review resume
    # where it left off. A stale cycle resets on the next status read/write.
    "review_cycle": None,
    "decided_ids": [],
}


def get_goal_review_state(db: Session, user_id: int = 1) -> dict[str, Any]:
    """Return the persisted review blob merged over the defaults."""
    raw = kv_settings.get(db, user_id, kv_settings.legacy_key(GOAL_REVIEW_SETTINGS_KEY))
    state = dict(_DEFAULT_REVIEW_STATE)
    if raw:
        try:
            stored = json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            stored = None
        if isinstance(stored, dict):
            for key in _DEFAULT_REVIEW_STATE:
                if key in stored:
                    state[key] = stored[key]
    # Sanitize types a hand-edited blob could break.
    if not isinstance(state["decided_ids"], list):
        state["decided_ids"] = []
    return state


def _save_goal_review_state(db: Session, state: dict[str, Any], user_id: int = 1) -> None:
    kv_settings.set(db, user_id, kv_settings.legacy_key(GOAL_REVIEW_SETTINGS_KEY), json.dumps(state))


def _scheduled_review_date(review_weekday: int, today: date) -> date:
    """Most recent date <= ``today`` matching the configured weekday."""
    return today - timedelta(days=(today.weekday() - review_weekday) % 7)


def _parse_review_ts(raw: Any) -> datetime | None:
    if not isinstance(raw, str) or not raw:
        return None
    try:
        return datetime.fromisoformat(raw)
    except ValueError:
        return None


def get_goal_review_status(db: Session, user_id: int = 1) -> dict[str, Any]:
    """Computed review status: due-ness, schedule and active-vs-cap counts.

    The goal counts are scoped to ``user_id`` (#2592) and the scheduling
    blob rides the per-user ``user_settings:`` KV keying (#2594).
    """
    state = get_goal_review_state(db, user_id)
    today = get_local_today()
    scheduled = _scheduled_review_date(state["review_weekday"], today)

    last = _parse_review_ts(state["last_weekly_review_at"])
    # Due once the configured weekday of the current week has been reached
    # and no completion/skip has been recorded on or after that date.
    due = last is None or last.date() < scheduled

    # Decisions only carry over within the same cycle (resumability); a new
    # scheduled week starts with a clean slate.
    decided_ids = state["decided_ids"] if state["review_cycle"] == scheduled.isoformat() else []

    active_count = (
        db.query(Goal)
        .filter(Goal.user_id == user_id, Goal.state == GoalState.ACTIVE, Goal.is_completed.is_(False))
        .count()
    )
    paused_count = db.query(Goal).filter(Goal.user_id == user_id, Goal.state == GoalState.PAUSED).count()
    cap = state["ritual_active_goal_cap"]

    return {
        "due": due,
        "scheduled_for": scheduled.isoformat(),
        "last_weekly_review_at": state["last_weekly_review_at"],
        "review_weekday": state["review_weekday"],
        "ritual_active_goal_cap": cap,
        "active_count": active_count,
        "paused_count": paused_count,
        "over_cap": active_count > cap,
        "decided_ids": decided_ids,
    }


def record_goal_review_decision(db: Session, goal_id: int, user_id: int = 1) -> dict[str, Any]:
    """Mark ``goal_id`` as decided in the current cycle (resumability).

    The goal must belong to the caller's tenant (#2592) — deciding another
    user's goal is rejected like a missing goal.
    """
    goal = db.query(Goal).filter(Goal.id == goal_id, Goal.user_id == user_id).first()
    if goal is None:
        raise GoalNotFound()

    state = get_goal_review_state(db, user_id)
    scheduled = _scheduled_review_date(state["review_weekday"], get_local_today())
    if state["review_cycle"] != scheduled.isoformat():
        state["review_cycle"] = scheduled.isoformat()
        state["decided_ids"] = []
    if goal_id not in state["decided_ids"]:
        state["decided_ids"].append(goal_id)
    _save_goal_review_state(db, state, user_id)
    return get_goal_review_status(db, user_id)


def mark_goal_review_done(db: Session, skipped: bool = False, user_id: int = 1) -> dict[str, Any]:
    """Record the weekly review as completed (or skipped) for this cycle.

    Skipping is a first-class outcome — it clears ``due`` exactly like a
    completed review and carries no penalty (#1817 acceptance criteria).
    """
    state = get_goal_review_state(db, user_id)
    state["last_weekly_review_at"] = get_local_now().isoformat()
    state["decided_ids"] = []
    _save_goal_review_state(db, state, user_id)
    status = get_goal_review_status(db, user_id)
    status["skipped"] = skipped
    return status


def update_goal_review_settings(
    db: Session,
    *,
    review_weekday: int | None = None,
    ritual_active_goal_cap: int | None = None,
    user_id: int = 1,
) -> dict[str, Any]:
    """Update the configurable parts of the review schedule."""
    state = get_goal_review_state(db, user_id)
    if review_weekday is not None:
        state["review_weekday"] = review_weekday
    if ritual_active_goal_cap is not None:
        state["ritual_active_goal_cap"] = ritual_active_goal_cap
    _save_goal_review_state(db, state, user_id)
    return get_goal_review_status(db, user_id)
