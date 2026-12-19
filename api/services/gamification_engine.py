"""
Gamification Engine — the heart of Joidy's dopamine loop.

Every mutation in the system calls process_event(), which:
1. Awards XP
2. Updates the streak
3. Recalculates the plant stage
4. Returns a GamificationResult for the frontend to animate
"""

import json
import logging
from dataclasses import dataclass
from datetime import date
from time import monotonic

from config import settings
from models.gamification import StreakRecord, UserStats, XPEvent
from repositories import ConfigRepository, StreakRecordRepository, UserStatsRepository, XPEventRepository
from services.response_cache import invalidate_cache_groups
from services.timezone_utils import get_logical_today
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

DEFAULT_XP_TABLE = {
    "note_created": 10,
    "note_edited": 5,
    "tag_added": 3,
    "tag_accepted_ai": 4,
    "topic_connected": 8,
    "pomodoro_completed": 15,
    "goal_completed": 50,
    "daily_activity": 15,
    "streak_milestone_7": 100,
    "streak_milestone_30": 100,
    "streak_milestone_100": 100,
    "note_imported_obsidian": 2,
    "calendar_task_completed": 5,
    "calendar_task_completed_no_time": 3,
    # Despite the name, day_fully_planned fires on *execution* — completing
    # the last open task of the day — not on planning (#1235). #1816 keeps
    # the key and value for backwards compat: xp_events rows are historical
    # and the `xp_day_fully_planned` config key is already deployable.
    "day_fully_planned": 15,
    # Strava integration (#44): +5 XP per synced activity, +25 once per ISO
    # week. Both are dedup-keyed so re-syncs/replays never double-award.
    "strava_activity": 5,
    "strava_weekly_bonus": 25,
    # Daily ritual (#1816): rewards favour execution over planning. Every
    # event is dedup-keyed per ritual day via award_ritual_event(), so
    # retries, device switches and auto-close replays can never double-award.
    "ritual_startup_completed": 10,
    "ritual_startup_fast": 5,
    "ritual_primary_completed": 40,
    "ritual_day_closed": 10,
    "ritual_streak_milestone_7": 100,
    "ritual_streak_milestone_30": 100,
    "ritual_streak_milestone_100": 100,
    # Focus Mode v2 (#1912): bonus for a session completed with zero
    # distractions, dedup-keyed per session id so replays never double-award.
    "focus_clean_session": 25,
}

DEFAULT_PLANT_STAGES = [
    (0, "semilla"),
    (300, "brote"),
    (1200, "plantón"),
    (4000, "joven"),
    (10000, "madura"),
    (25000, "floreciendo"),
    (60000, "árbol"),
]


# system_config is re-read on every gamified event (xp table + plant stages +
# stage recompute = up to 4 full-table scans per process_event call). The only
# writers are user_settings:* blobs and the Gmail watch key — neither touches
# the xp_*/plant_stage_* keys this module reads — so a short TTL is safe (#1515).
_CONFIG_CACHE_TTL_SECONDS = 30.0
_db_config_cache: tuple[float, dict[str, str]] | None = None


def load_config_from_db(db: Session) -> dict[str, str]:
    """Load config from database, returns key-value dict."""
    global _db_config_cache
    now = monotonic()
    if _db_config_cache is not None and now - _db_config_cache[0] < _CONFIG_CACHE_TTL_SECONDS:
        return _db_config_cache[1]
    try:
        config = ConfigRepository(db).get_all_as_dict()
    except Exception:
        logger.warning("Failed to load system_config from DB, using defaults")
        return {}
    _db_config_cache = (now, config)
    return config


def get_xp_table_from_db(db: Session) -> dict[str, int]:
    """Get XP table from database config."""
    config = load_config_from_db(db)
    result = {}
    for key, default_value in DEFAULT_XP_TABLE.items():
        db_key = f"xp_{key}"
        try:
            result[key] = int(config.get(db_key, default_value))
        except (ValueError, TypeError):
            result[key] = default_value
    return result


def get_plant_stages_from_db(db: Session) -> list[tuple[int, str]]:
    """Get plant stages from database config."""
    config = load_config_from_db(db)
    stages = []
    for i in range(7):
        key = f"plant_stage_{i}"
        try:
            threshold = int(config.get(key, DEFAULT_PLANT_STAGES[i][0]))
            name = config.get(f"plant_stage_{i}_name", DEFAULT_PLANT_STAGES[i][1])
            stages.append((threshold, name))
        except (ValueError, TypeError, IndexError):
            stages.append(DEFAULT_PLANT_STAGES[i])
    return sorted(stages, key=lambda x: x[0])


_xp_table_cache: dict[str, int] | None = None
_plant_stages_cache: list[tuple[int, str]] | None = None


def get_xp_table(db: Session | None = None) -> dict[str, int]:
    """Get XP table - from DB if available, else env var, else defaults."""
    global _xp_table_cache

    # Try env var override first (for quick testing)
    if settings.xp_table_json:
        try:
            parsed = json.loads(settings.xp_table_json)
            if isinstance(parsed, dict):
                merged = dict(DEFAULT_XP_TABLE)
                for key, value in parsed.items():
                    if isinstance(key, str) and isinstance(value, int):
                        merged[key] = value
                _xp_table_cache = merged
                return merged
        except Exception:  # noqa: S110 — optional config source; fall through to the next fallback
            pass

    # Try database config
    if db:
        try:
            config = get_xp_table_from_db(db)
            _xp_table_cache = config
            return config
        except Exception:  # noqa: S110 — optional config source; fall through to the next fallback
            pass

    # Fallback to cached defaults
    if _xp_table_cache is None:
        _xp_table_cache = dict(DEFAULT_XP_TABLE)
    return _xp_table_cache


def get_plant_stages(db: Session | None = None) -> list[tuple[int, str]]:
    """Get plant stages - from DB if available, else defaults."""
    global _plant_stages_cache

    if db:
        try:
            stages = get_plant_stages_from_db(db)
            _plant_stages_cache = stages
            return stages
        except Exception:  # noqa: S110 — optional config source; fall through to the next fallback
            pass

    if _plant_stages_cache is None:
        _plant_stages_cache = list(DEFAULT_PLANT_STAGES)
    return _plant_stages_cache


def xp_for(event_type: str, db: Session | None = None, fallback: int = 0) -> int:
    return get_xp_table(db).get(event_type, fallback)


PLANT_STAGES = DEFAULT_PLANT_STAGES  # Default fallback

STREAK_MILESTONES = {7, 30, 100, 365}
GRACE_PERIOD_DAYS = 1  # One missed day forgiven per week

# Daily ritual XP events (#1816). award_ritual_event() rejects anything
# outside this set so callers cannot smuggle non-ritual events under the
# per-ritual-day dedup scheme.
RITUAL_EVENT_TYPES = frozenset(
    {
        "ritual_startup_completed",
        "ritual_startup_fast",
        "ritual_primary_completed",
        "ritual_day_closed",
        "ritual_streak_milestone_7",
        "ritual_streak_milestone_30",
        "ritual_streak_milestone_100",
    }
)

# Planning/administrative-side awards of a ritual day. The issue-1816
# invariant is: sum(planning XP for a day) <= ritual_primary_completed —
# executing the primary goal must always pay at least as much as the whole
# planning loop combined. Encoded as a test in
# api/tests/test_ritual_xp_events.py.
RITUAL_PLANNING_EVENT_TYPES = frozenset(
    {
        "day_fully_planned",
        "ritual_startup_completed",
        "ritual_startup_fast",
        "ritual_day_closed",
    }
)


def _today_utc() -> date:
    """Return the current logical day (cutoff-aware) for XP/streak attribution.

    Despite the legacy name, this is the canonical logical day since #1818:
    it respects both ``settings.user_timezone`` (#650) and the configurable
    day cutoff (``settings.ritual_day_cutoff_hour``, default 04:00), so
    activity between midnight and the cutoff still counts for the previous
    logical day. See ``services.timezone_utils.get_logical_today``.
    """
    return get_logical_today()


@dataclass
class GamificationResult:
    xp_awarded: int = 0
    total_xp: int = 0
    current_streak: int = 0
    plant_stage: int = 0
    plant_stage_name: str = "seed"
    plant_stage_changed: bool = False
    streak_changed: bool = False
    milestone_reached: int | None = None
    new_skill_unlocked: str | None = None
    message: str = ""


def _get_or_create_stats(db: Session) -> UserStats:
    return UserStatsRepository(db).get_or_create()


def _result_from_stats(stats: UserStats | None, message: str, db: Session | None = None) -> GamificationResult:
    """Zero-award result populated from persisted stats (deduped/guarded events)."""
    if stats is None:
        return GamificationResult(message=message)
    stage_idx, stage_name = _compute_plant_stage(stats.total_xp, db)
    return GamificationResult(
        xp_awarded=0,
        total_xp=stats.total_xp,
        current_streak=stats.current_streak,
        plant_stage=stage_idx,
        plant_stage_name=stage_name,
        message=message,
    )


def no_award_result(db: Session, message: str = "") -> GamificationResult:
    """Zero-XP result for events that are replayed or not eligible (#1320)."""
    return _result_from_stats(db.query(UserStats).first(), message, db)


def _compute_plant_stage(total_xp: int, db: Session | None = None) -> tuple[int, str]:
    stages = get_plant_stages(db)
    stage_idx = 0
    for i, (threshold, _name) in enumerate(stages):
        if total_xp >= threshold:
            stage_idx = i
    return stage_idx, stages[stage_idx][1]


def _compute_streak(db: Session, stats: UserStats) -> tuple[int, bool]:
    today = _today_utc()
    last = stats.last_activity_date

    if last is None:
        return 1, True  # First-ever activity: start streak at 1

    if last >= today:
        # ``last == today``: already active on this logical day — no-op.
        # ``last > today`` can only happen across the #1818 switch-over (a
        # row written by the midnight boundary inside the 00:00–cutoff window)
        # or after the cutoff hour is increased — the stored date then sits in
        # the logical "future". Treating it as same-day keeps the transition
        # data-safe: no duplicate daily_activity XP, no streak reset.
        return stats.current_streak, False

    days_since = (today - last).days
    if days_since == 1:
        # Consecutive day — streak continues
        new_streak = stats.current_streak + 1
    elif days_since <= GRACE_PERIOD_DAYS + 1:
        # Grace period — don't break streak, but don't increment
        new_streak = stats.current_streak
    else:
        # Streak broken
        new_streak = 1

    return new_streak, new_streak != stats.current_streak


def process_event(
    db: Session,
    event_type: str,
    metadata: dict | None = None,
    dedup_key: str | None = None,
) -> GamificationResult:
    xp = xp_for(event_type, db, 0)
    if metadata is None:
        metadata = {}

    stats = _get_or_create_stats(db)
    today = _today_utc()

    # Idempotent awards (#1320): when the caller supplies a dedup key, an
    # already-recorded (event_type, dedup_key) row means the XP was granted
    # before — replaying the mutation must be a no-op, not another award.
    xp_events = XPEventRepository(db)
    if dedup_key is not None and xp_events.find_by_dedup_key(event_type, dedup_key) is not None:
        return _result_from_stats(stats, "Evento ya registrado", db)

    # Check if already at max XP
    stages = get_plant_stages(db)
    max_xp = stages[-1][0] if stages else DEFAULT_PLANT_STAGES[-1][0]

    if stats.total_xp >= max_xp:
        stage_idx, stage_name = _compute_plant_stage(stats.total_xp, db)
        return GamificationResult(
            xp_awarded=0,
            total_xp=stats.total_xp,
            current_streak=stats.current_streak,
            plant_stage=stage_idx,
            plant_stage_name=stage_name,
            plant_stage_changed=False,
            streak_changed=False,
            milestone_reached=None,
            message="¡Ya has alcanzado el máximo de XP! 🌟",
        )

    # daily_activity is idempotent — only award XP once per logical day. The
    # ``>=`` covers the switch-over/cutoff-increase window where the stored
    # date can sit ahead of the logical today (#1818, see _compute_streak).
    if event_type == "daily_activity" and stats.last_activity_date is not None and stats.last_activity_date >= today:
        # Heal: if active today but streak is 0, it was written by the old buggy engine
        if stats.current_streak == 0:
            stats.current_streak = 1
            if stats.longest_streak < 1:
                stats.longest_streak = 1
            db.commit()
            db.refresh(stats)
        stage_idx, stage_name = _compute_plant_stage(stats.total_xp, db)
        return GamificationResult(
            xp_awarded=0,
            total_xp=stats.total_xp,
            current_streak=stats.current_streak,
            plant_stage=stage_idx,
            plant_stage_name=stage_name,
            message="",
        )

    # Record XP event. The partial unique index on (event_type, dedup_key) is
    # the hard backstop for the pre-check above: a racing insert flips the
    # flush into IntegrityError, which we translate into the same no-op.
    event = XPEvent(event_type=event_type, xp=xp, metadata_json=json.dumps(metadata), dedup_key=dedup_key)
    try:
        xp_events.add(event)
    except IntegrityError:
        db.rollback()
        return no_award_result(db, "Evento ya registrado")

    old_plant_stage = stats.plant_stage

    # Add XP
    stats.total_xp += xp

    # Update streak. A future-dated last_activity_date (switch-over window or
    # cutoff increase, #1818) is NOT a new day — otherwise the transition
    # would re-award the daily bonus and rewrite the streak.
    new_streak, streak_changed = _compute_streak(db, stats)
    is_new_day = stats.last_activity_date is None or stats.last_activity_date < today

    if is_new_day:
        stats.current_streak = new_streak
        stats.last_activity_date = today
        # Record activity for this day
        existing = StreakRecordRepository(db).get_today()
        if not existing:
            StreakRecordRepository(db).add(StreakRecord(activity_date=today, xp_earned=xp))
            # Award daily activity bonus only if not already the daily_activity event
            if event_type != "daily_activity":
                daily_xp = xp_for("daily_activity", db, 15)
                stats.total_xp += daily_xp
                xp += daily_xp
                xp_events.add(XPEvent(event_type="daily_activity", xp=daily_xp))
        if new_streak > stats.longest_streak:
            stats.longest_streak = new_streak
    else:
        existing_streak_record = StreakRecordRepository(db).get_today()
        if existing_streak_record:
            existing_streak_record.xp_earned += xp

    # Check streak milestones
    milestone_reached = None
    if is_new_day and new_streak in STREAK_MILESTONES:
        milestone_xp = xp_for(f"streak_milestone_{new_streak}", db, 100)
        stats.total_xp += milestone_xp
        xp += milestone_xp
        xp_events.add(XPEvent(event_type=f"streak_milestone_{new_streak}", xp=milestone_xp))
        milestone_reached = new_streak

    # Update plant stage
    new_stage, new_stage_name = _compute_plant_stage(stats.total_xp, db)
    stats.plant_stage = new_stage
    plant_stage_changed = new_stage != old_plant_stage

    db.commit()
    db.refresh(stats)
    # XP events only affect gamification-derived caches; scoping this keeps
    # note writes (which call process_event) from nuking the tag graph and
    # other read caches on every keystroke (#1522).
    invalidate_cache_groups("gamification")

    # Centralized WebSocket broadcasts for gamification
    try:
        from routers.websocket import broadcast_streak_updated, broadcast_xp_gained

        if xp > 0:
            broadcast_xp_gained(xp, stats.total_xp)
        if streak_changed:
            broadcast_streak_updated(new_streak)
    except Exception as e:
        logger.error(f"Failed to broadcast gamification event: {e}")

    return GamificationResult(
        xp_awarded=xp,
        total_xp=stats.total_xp,
        current_streak=stats.current_streak,
        plant_stage=new_stage,
        plant_stage_name=new_stage_name,
        plant_stage_changed=plant_stage_changed,
        streak_changed=streak_changed,
        milestone_reached=milestone_reached,
        message=_build_message(event_type, xp, new_stage_name, milestone_reached, plant_stage_changed),
    )


def _build_message(event_type: str, xp: int, stage_name: str, milestone: int | None, stage_changed: bool) -> str:
    parts = [f"+{xp} XP"]
    if stage_changed:
        parts.append(f"Tu planta creció: {stage_name}!")
    if milestone:
        parts.append(f"{milestone} días de racha!")
    return " · ".join(parts)


def _ritual_day_str(ritual_day: date | str) -> str:
    """Normalize a ritual day to its ISO ``YYYY-MM-DD`` string form."""
    if isinstance(ritual_day, date):
        return ritual_day.isoformat()
    return str(ritual_day)


def ritual_dedup_key(event_type: str, ritual_day: date | str) -> str:
    """Idempotency key for a ritual XP event: one award per event per ritual day."""
    return f"ritual:{_ritual_day_str(ritual_day)}:{event_type}"


def award_ritual_event(
    db: Session,
    event_type: str,
    ritual_day: date | str,
    metadata: dict | None = None,
) -> GamificationResult:
    """Award a daily-ritual XP event — at most once per ritual day (#1816).

    ``ritual_day`` is the session's ``daily_sessions.day`` (the user-local day
    that rolls over at the configurable cutoff, see #1808), NOT the wall-clock
    date — callers must pass the day of the session they are acting on so a
    Startup completed after midnight still counts for its own ritual day.

    Idempotency is enforced by the (event_type, dedup_key) unique index on
    xp_events: retried requests, replays and second devices acting on the same
    ritual day collapse into a single award and return a zero-award result.
    """
    if event_type not in RITUAL_EVENT_TYPES:
        raise ValueError(f"Not a ritual XP event: {event_type!r}")
    day = _ritual_day_str(ritual_day)
    return process_event(
        db,
        event_type,
        {**(metadata or {}), "ritual_day": day},
        dedup_key=ritual_dedup_key(event_type, day),
    )
