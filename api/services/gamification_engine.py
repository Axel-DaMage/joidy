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
from datetime import UTC, date, datetime, time, timedelta
from time import monotonic
from typing import Any

from config import settings
from models.gamification import UserStats, XPEvent
from repositories import ConfigRepository, StreakRecordRepository, UserStatsRepository, XPEventRepository
from services.response_cache import invalidate_cache_groups
from services.timezone_utils import get_logical_today, get_ritual_cutoff_hour, get_user_tz
from services.xp_curve import (
    DEFAULT_CURVE_BASE_XP,
    DEFAULT_CURVE_GROWTH,
    DEFAULT_DECAY_FACTOR,
    DEFAULT_DECAY_FREE_AFTER,
    DEFAULT_MIN_EDIT_DELTA_CHARS,
    DEFAULT_MIN_NOTE_CHARS,
    MAX_LEVEL,
    cumulative_xp_for_level,
    level_for_xp,
    level_progress,
    weighted_xp,
    xp_to_next_level,
)
from sqlalchemy import func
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
    # Streak milestones scale with the magnitude of the feat (#1828): a week
    # is a nudge, a full year is a quarter of the early endgame.
    "streak_milestone_7": 75,
    "streak_milestone_30": 300,
    "streak_milestone_100": 1000,
    "streak_milestone_365": 4000,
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
    "ritual_streak_milestone_365": 100,
    # Freeze instrumentation rows (#1828) — 0-XP ledger entries that make
    # earned/consumed shields auditable through the same event log.
    "streak_freeze_earned": 0,
    "streak_freeze_consumed": 0,
    # Focus Mode v2 (#1912): bonus for a session completed with zero
    # distractions, dedup-keyed per session id so replays never double-award.
    "focus_clean_session": 25,
    # Learning Paths (#2720, epic #2713): mastery XP is evidence-scaled —
    # completing a concept is always allowed, but the award scales with
    # server-verifiable study evidence (persisted checklist, concept-linked
    # focus sessions, managed-note edits), coordinated with this economy
    # rather than parallel to it. The three concept_mastered_* tiers are the
    # same logical award at different prices — dedup-keyed per concept so a
    # reset → re-master cycle can never re-pay. concept_study_session is the
    # repeatable one (decays within the day like all repeat work).
    "concept_study_session": 10,
    "concept_mastered_t1": 5,
    "concept_mastered_t2": 50,
    "concept_mastered_t3": 100,
    "learning_path_completed": 150,
}

# Plant growth is re-keyed onto the 1–100 level curve (#1828): the seven
# stages spread across the whole journey instead of stalling at the old 60k
# hard cap. ``plant_stage_*`` / ``plant_stage_*_name`` system_config keys
# keep their exact meaning (XP threshold + label) — only the defaults moved.
_PLANT_STAGE_LEVELS = (1, 15, 30, 50, 70, 88, 100)
_PLANT_STAGE_NAMES = ("semilla", "brote", "plantón", "joven", "madura", "floreciendo", "árbol")


def _default_plant_stages(cfg: "EconomyConfig | None" = None) -> list[tuple[int, str]]:
    """Default stage thresholds derived from the (possibly configured) curve."""
    cfg = cfg or DEFAULT_ECONOMY_CONFIG
    return [
        (round(cumulative_xp_for_level(level, cfg.curve_base, cfg.curve_growth)), name)
        for level, name in zip(_PLANT_STAGE_LEVELS, _PLANT_STAGE_NAMES, strict=True)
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
        logger.warning("Failed to load system_config from DB, using defaults", exc_info=True)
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
    # Unset keys fall back to thresholds derived from the *effective* curve,
    # so an overridden xp_curve_* keeps plant growth coherent (#1828).
    defaults = _default_plant_stages(get_economy_config(db))
    stages = []
    for i in range(7):
        key = f"plant_stage_{i}"
        try:
            threshold = int(config.get(key, defaults[i][0]))
            name = config.get(f"plant_stage_{i}_name", defaults[i][1])
            stages.append((threshold, name))
        except (ValueError, TypeError, IndexError):
            stages.append(defaults[i])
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


# ── XP economy (#1828) ──────────────────────────────────────────────────────
#
# All economy constants resolve through system_config (same pattern as the
# ``xp_*`` table): a key set in the DB wins, defaults live here. The math
# itself is pure and lives in ``services.xp_curve`` so the simulator
# (``scripts/xp_economy_sim.py``) runs the identical code.


@dataclass(frozen=True)
class EconomyConfig:
    """Effective economy constants for one process_event call."""

    curve_base: float = DEFAULT_CURVE_BASE_XP
    curve_growth: float = DEFAULT_CURVE_GROWTH
    max_level: int = MAX_LEVEL
    decay_factor: float = DEFAULT_DECAY_FACTOR
    decay_free_after: int = DEFAULT_DECAY_FREE_AFTER
    min_note_chars: int = DEFAULT_MIN_NOTE_CHARS
    min_edit_delta_chars: int = DEFAULT_MIN_EDIT_DELTA_CHARS
    freeze_max_stock: int = 3
    freeze_per_milestone: int = 1


DEFAULT_ECONOMY_CONFIG = EconomyConfig()

_ECONOMY_FLOAT_KEYS = {
    "curve_base": "xp_curve_base_xp",
    "curve_growth": "xp_curve_growth",
    "decay_factor": "xp_decay_factor",
}
_ECONOMY_INT_KEYS = {
    "decay_free_after": "xp_decay_free_after",
    "min_note_chars": "xp_min_note_chars",
    "min_edit_delta_chars": "xp_min_edit_delta_chars",
    "freeze_max_stock": "streak_freeze_max_stock",
    "freeze_per_milestone": "streak_freeze_per_milestone",
}

# Event types that count as a "meaningful action": only these advance the
# global streak, mark the logical day active and pay the first-of-day
# daily_activity bonus (#1828). Passive/system traffic — the app-open ping,
# imports, milestone and ledger-adjustment rows — can no longer keep a
# streak alive on its own. Overridable via the ``streak_advancing_events``
# system_config key (comma-separated).
DEFAULT_STREAK_ADVANCING_EVENTS = frozenset(
    {
        "note_created",
        "note_edited",
        "tag_added",
        "tag_accepted_ai",
        "topic_connected",
        "pomodoro_completed",
        "goal_completed",
        "calendar_task_completed",
        "calendar_task_completed_no_time",
        "day_fully_planned",
        "strava_activity",
        "strava_weekly_bonus",
        "ritual_startup_completed",
        "ritual_startup_fast",
        "ritual_primary_completed",
        "ritual_day_closed",
        # Learning Paths (#2720): a linked study session counts as the day's
        # meaningful action — a distinct event type, not a literal
        # daily_activity row (the daily bonus stays engine-derived). Mastery
        # and path completion are real accomplishments on par with
        # goal_completed.
        "concept_study_session",
        "concept_mastered_t1",
        "concept_mastered_t2",
        "concept_mastered_t3",
        "learning_path_completed",
    }
)

# Event types exempt from within-day effort weighting: awards that are
# already deduped once-per-day/week/ritual-day (they can't repeat), plus
# milestone and ledger-adjustment/instrumentation rows.
WEIGHTING_EXEMPT_EVENTS = frozenset(
    {
        "daily_activity",
        "note_imported_obsidian",
        "note_deleted",
        "day_fully_planned",
        "strava_weekly_bonus",
        "streak_freeze_earned",
        "streak_freeze_consumed",
        "streak_milestone_7",
        "streak_milestone_30",
        "streak_milestone_100",
        "streak_milestone_365",
        "ritual_startup_completed",
        "ritual_startup_fast",
        "ritual_primary_completed",
        "ritual_day_closed",
        "ritual_streak_milestone_7",
        "ritual_streak_milestone_30",
        "ritual_streak_milestone_100",
        # Learning Paths (#2720): mastery/path awards are dedup-keyed
        # one-shots per concept/path — they can never repeat within a day,
        # same contract as the other once-per-period rows above.
        "concept_mastered_t1",
        "concept_mastered_t2",
        "concept_mastered_t3",
        "learning_path_completed",
    }
)


def _config_float(config: dict[str, str], key: str, default: float) -> float:
    try:
        return float(config.get(key, default))
    except (ValueError, TypeError):
        return default


def _config_int(config: dict[str, str], key: str, default: int) -> int:
    try:
        return int(config.get(key, default))
    except (ValueError, TypeError):
        return default


def get_economy_config(db: Session | None = None) -> EconomyConfig:
    """Resolve the effective economy constants (system_config → defaults)."""
    if db is None:
        return DEFAULT_ECONOMY_CONFIG
    config = load_config_from_db(db)
    resolved: dict[str, Any] = {
        field: _config_float(config, key, getattr(DEFAULT_ECONOMY_CONFIG, field))
        for field, key in _ECONOMY_FLOAT_KEYS.items()
    }
    resolved.update(
        {
            field: _config_int(config, key, getattr(DEFAULT_ECONOMY_CONFIG, field))
            for field, key in _ECONOMY_INT_KEYS.items()
        }
    )
    return EconomyConfig(**resolved)


def get_streak_advancing_events(db: Session | None = None) -> frozenset:
    """Event types that advance the global streak (config-overridable)."""
    if db is None:
        return DEFAULT_STREAK_ADVANCING_EVENTS
    raw = load_config_from_db(db).get("streak_advancing_events", "")
    parsed = frozenset(part.strip() for part in raw.split(",") if part.strip())
    return parsed or DEFAULT_STREAK_ADVANCING_EVENTS


DEFAULT_PLANT_STAGES = _default_plant_stages()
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
        "ritual_streak_milestone_365",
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
    # Level curve fields (#1828): the denormalized level plus progress
    # towards the next one, so clients never recompute the curve.
    level: int = 1
    level_changed: bool = False
    xp_to_next_level: int | None = None
    level_progress: float = 0.0
    # Global streak-freeze stock after this event.
    streak_freezes: int = 0
    message: str = ""


def _get_or_create_stats(db: Session, user_id: int = 1) -> UserStats:
    # Row lock (#2138): every mutation of the user's UserStats row goes
    # through this read, so concurrent process_event / consume_streak_freeze
    # calls serialize on SELECT ... FOR UPDATE instead of silently losing
    # each other's deltas. All ledger writes (total_xp, streak fields,
    # freeze counters, StreakRecord rows) commit inside the same
    # transaction while the lock is held, so they are covered transitively.
    # The row is per-user since #2593 — the lock only serializes writers of
    # the same economy.
    return UserStatsRepository(db).get_or_create(for_update=True, user_id=user_id)


def level_snapshot(total_xp: int, db: Session | None = None) -> tuple[int, int | None, float]:
    """(level, xp_to_next_level, level_progress) for a total_xp value."""
    cfg = get_economy_config(db)
    return (
        level_for_xp(total_xp, cfg.curve_base, cfg.curve_growth, cfg.max_level),
        xp_to_next_level(total_xp, cfg.curve_base, cfg.curve_growth, cfg.max_level),
        level_progress(total_xp, cfg.curve_base, cfg.curve_growth, cfg.max_level),
    )


def _result_from_stats(stats: UserStats | None, message: str, db: Session | None = None) -> GamificationResult:
    """Zero-award result populated from persisted stats (deduped/guarded events)."""
    if stats is None:
        return GamificationResult(message=message)
    stage_idx, stage_name = _compute_plant_stage(stats.total_xp, db)
    level, to_next, progress = level_snapshot(stats.total_xp, db)
    return GamificationResult(
        xp_awarded=0,
        total_xp=stats.total_xp,
        current_streak=stats.current_streak,
        plant_stage=stage_idx,
        plant_stage_name=stage_name,
        level=level,
        xp_to_next_level=to_next,
        level_progress=progress,
        streak_freezes=stats.streak_freezes or 0,
        message=message,
    )


def no_award_result(db: Session, message: str = "", user_id: int = 1) -> GamificationResult:
    """Zero-XP result for events that are replayed or not eligible (#1320)."""
    stats = db.query(UserStats).filter(UserStats.user_id == user_id).first()
    return _result_from_stats(stats, message, db)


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


def _logical_day_bounds_utc(day: date) -> tuple[datetime, datetime]:
    """Naive-UTC ``[start, end)`` instants of a logical (cutoff-aware) day.

    The logical day ``day`` runs from ``cutoff_hour``:00 user-local on ``day``
    to the same local hour on ``day + 1``. Bounds are returned as naive UTC
    datetimes to compare against ``XPEvent.created_at`` (``func.now()`` UTC,
    stored naive).
    """
    tz = get_user_tz()
    start_local = datetime.combine(day, time.min, tzinfo=tz) + timedelta(hours=get_ritual_cutoff_hour())
    end_local = start_local + timedelta(days=1)
    return (
        start_local.astimezone(UTC).replace(tzinfo=None),
        end_local.astimezone(UTC).replace(tzinfo=None),
    )


def _same_type_count_today(db: Session, event_type: str, today: date, user_id: int = 1) -> int:
    """Positive-XP awards of ``event_type`` already granted this logical day.

    Drives the within-day diminishing-returns weight (#1828). Zero-XP rows
    (substance-floored writes are not recorded, but a legitimate 0 award or
    an old-format row may exist) never consume decay budget.

    Scoped per owner (#2593): one user's repeated activity never decays
    another user's awards — each economy gets its own daily budget.
    """
    start_utc, end_utc = _logical_day_bounds_utc(today)
    return (
        db.query(func.count(XPEvent.id))
        .filter(
            XPEvent.user_id == user_id,
            XPEvent.event_type == event_type,
            XPEvent.xp > 0,
            XPEvent.created_at >= start_utc,
            XPEvent.created_at < end_utc,
        )
        .scalar()
        or 0
    )


def _below_substance_floor(event_type: str, metadata: dict, cfg: EconomyConfig) -> bool:
    """True when the event carries substance metadata below the floor (#1828).

    - ``note_created`` / creation-time ``tag_added``: ``content_length`` of
      the note. Trivial notes mint nothing — and neither do their tags.
    - ``note_edited``: ``delta_chars`` (``abs`` content-length change). Enforced
      here so every caller shares one threshold.

    Events that do not carry the metadata (e.g. ``tag_added`` from the tags
    router) are not floored — substance only applies where it was measured.
    """
    try:
        if event_type in ("note_created", "tag_added"):
            content_length = metadata.get("content_length")
            if content_length is not None:
                return int(content_length) < cfg.min_note_chars
        if event_type == "note_edited":
            delta = metadata.get("delta_chars")
            if delta is not None:
                return int(delta) < cfg.min_edit_delta_chars
    except (TypeError, ValueError):
        return False
    return False


def _advance_streak_for_gap(
    stats: UserStats,
    today: date,
    xp_events: XPEventRepository,
) -> tuple[int, bool]:
    """New streak value when the first meaningful event of a logical day lands.

    - gap of 1 day → ``streak + 1`` (consecutive);
    - within the grace window (``GRACE_PERIOD_DAYS`` missed days) → preserved;
    - beyond grace, stocked streak freezes cover the uncovered missed days:
      consumed one per day, streak preserved but NOT grown (#1828);
    - otherwise the streak resets to 1.
    """
    last = stats.last_activity_date
    if last is None:
        return 1, True
    gap_days = (today - last).days
    if gap_days <= 1:
        return stats.current_streak + 1, True
    missed = gap_days - 1
    uncovered = missed - GRACE_PERIOD_DAYS
    if uncovered <= 0:
        return stats.current_streak, False
    stock = stats.streak_freezes or 0
    if stock >= uncovered:
        stats.streak_freezes = stock - uncovered
        stats.streak_freezes_used = (stats.streak_freezes_used or 0) + uncovered
        xp_events.add(
            XPEvent(
                event_type="streak_freeze_consumed",
                xp=0,
                user_id=stats.user_id,
                metadata_json=json.dumps({"days_covered": uncovered, "gap_days": gap_days}),
            )
        )
        return stats.current_streak, False
    return 1, True


def _earn_streak_freezes(
    stats: UserStats,
    cfg: EconomyConfig,
    xp_events: XPEventRepository,
    note_id: int | None = None,
) -> int:
    """Stock freeze shields earned at a global streak milestone (#1828).

    The grant row is note-attributed when the milestone's triggering event
    was, so deleting the note revokes the grant (same reconciliation rule as
    the milestone XP itself).
    """
    stock = stats.streak_freezes or 0
    granted = min(cfg.freeze_per_milestone, max(0, cfg.freeze_max_stock - stock))
    if granted <= 0:
        return 0
    stats.streak_freezes = stock + granted
    stats.streak_freezes_earned = (stats.streak_freezes_earned or 0) + granted
    meta = {"granted": granted, **({"note_id": note_id} if note_id is not None else {})}
    xp_events.add(
        XPEvent(
            event_type="streak_freeze_earned",
            xp=0,
            user_id=stats.user_id,
            metadata_json=json.dumps(meta),
        )
    )
    return granted


def process_event(
    db: Session,
    event_type: str,
    metadata: dict | None = None,
    dedup_key: str | None = None,
    user_id: int = 1,
) -> GamificationResult:
    """Award XP / advance streaks for the given owner's economy (#2593).

    ``user_id`` is the account the event belongs to: every ledger row,
    the per-user stats row and the daily decay budget are scoped by it —
    two users run fully independent economies. Internal/background callers
    that cannot resolve an owner fall back to the bootstrap admin (1).
    """
    if metadata is None:
        metadata = {}

    stats = _get_or_create_stats(db, user_id)
    today = _today_utc()
    cfg = get_economy_config(db)
    xp_events = XPEventRepository(db)

    # The app-open ping never mints XP on its own (#1828): the daily bonus
    # is paid once per logical day *alongside* the first meaningful event
    # below — passive opens can neither farm XP nor keep a streak alive.
    # The ``>=`` covers the #1818 switch-over/cutoff-increase window where
    # the stored date sits ahead of the logical today.
    if event_type == "daily_activity":
        if stats.last_activity_date is not None and stats.last_activity_date >= today and stats.current_streak == 0:
            # Heal: active today but streak is 0 — written by the old buggy engine.
            stats.current_streak = 1
            if stats.longest_streak < 1:
                stats.longest_streak = 1
            db.commit()
            db.refresh(stats)
        return _result_from_stats(stats, "", db)

    # Idempotent awards (#1320): when the caller supplies a dedup key, an
    # already-recorded (event_type, dedup_key) row means the XP was granted
    # before — replaying the mutation must be a no-op, not another award.
    if dedup_key is not None and xp_events.find_by_dedup_key(event_type, dedup_key, user_id) is not None:
        return _result_from_stats(stats, "Evento ya registrado", db)

    # Endgame cap (#1828): progression is bounded by the level curve; only
    # reaching max_level stops further awards.
    if level_snapshot(stats.total_xp, db)[0] >= cfg.max_level:
        return _result_from_stats(stats, "¡Nivel máximo alcanzado! 🌟", db)

    # Substance floor: trivial writes mint nothing, don't count as a
    # meaningful action and leave no ledger row.
    if _below_substance_floor(event_type, metadata, cfg):
        return _result_from_stats(stats, "Contenido demasiado ligero para XP", db)

    # Effort weighting: within-day diminishing returns per action type. The
    # first award of each type is always full price — decay rewards variety,
    # it never penalizes volume below the configured floor. Events that are
    # inherently once-per-period (ritual, weekly, milestones, ledger rows)
    # are exempt.
    xp = xp_for(event_type, db, 0)
    if event_type not in WEIGHTING_EXEMPT_EVENTS:
        occurrence = _same_type_count_today(db, event_type, today, user_id) + 1
        xp = weighted_xp(xp, occurrence, cfg.decay_factor, cfg.decay_free_after)
    if xp <= 0:
        return _result_from_stats(stats, "", db)

    # Record XP event. The partial unique index on (user_id, event_type,
    # dedup_key) is the hard backstop for the pre-check above: a racing
    # insert flips the flush into IntegrityError, which we translate into
    # the same no-op.
    event = XPEvent(
        event_type=event_type, xp=xp, user_id=user_id, metadata_json=json.dumps(metadata), dedup_key=dedup_key
    )
    try:
        xp_events.add(event)
    except IntegrityError:
        db.rollback()
        return no_award_result(db, "Evento ya registrado", user_id=user_id)

    old_plant_stage = stats.plant_stage
    old_level = stats.level or 1

    # Add XP
    stats.total_xp += xp

    # Streak only advances on meaningful actions (#1828) — a positive-XP
    # event of a streak-advancing type. Passive, imported, milestone and
    # ledger traffic never touches the day counters.
    meaningful = event_type in get_streak_advancing_events(db)
    new_streak, streak_changed = stats.current_streak, False
    milestone_reached = None
    is_new_day = stats.last_activity_date is None or stats.last_activity_date < today

    if meaningful:
        if is_new_day:
            new_streak, streak_changed = _advance_streak_for_gap(stats, today, xp_events)
            stats.current_streak = new_streak
            stats.last_activity_date = today
            # Note-attribution for the follow-on rows (#1828): when the day's
            # first meaningful event is note-scoped, the bonus/milestone/grant
            # it unlocked belongs to that note's lifetime award, so deleting
            # the note reconciles them too (create→delete churn cannot bank
            # the daily bonus or a milestone).
            trigger_note_id = metadata.get("note_id")
            attributed_meta = {"note_id": trigger_note_id} if trigger_note_id is not None else {}
            # Record activity for this day; the first-of-day daily bonus is
            # the "first meaningful event" reward. get_or_create_today is
            # race-safe (#2139): a concurrent insert under the unique
            # activity_date constraint yields the winner's row and skips
            # the bonus instead of raising IntegrityError.
            _record, created_today = StreakRecordRepository(db).get_or_create_today(xp_earned=xp, user_id=user_id)
            if created_today:
                daily_xp = xp_for("daily_activity", db, 15)
                stats.total_xp += daily_xp
                xp += daily_xp
                xp_events.add(
                    XPEvent(
                        event_type="daily_activity",
                        xp=daily_xp,
                        user_id=user_id,
                        metadata_json=json.dumps(attributed_meta),
                    )
                )
            if new_streak > stats.longest_streak:
                stats.longest_streak = new_streak
            # Streak milestones pay scaled XP and stock freeze shields.
            if new_streak in STREAK_MILESTONES:
                milestone_xp = xp_for(f"streak_milestone_{new_streak}", db, 100)
                stats.total_xp += milestone_xp
                xp += milestone_xp
                xp_events.add(
                    XPEvent(
                        event_type=f"streak_milestone_{new_streak}",
                        xp=milestone_xp,
                        user_id=user_id,
                        metadata_json=json.dumps({"streak": new_streak, **attributed_meta}),
                    )
                )
                milestone_reached = new_streak
                _earn_streak_freezes(stats, cfg, xp_events, trigger_note_id)
        else:
            existing_streak_record = StreakRecordRepository(db).get_today(user_id)
            if existing_streak_record:
                existing_streak_record.xp_earned += xp

    # Update plant stage and level (#1828)
    new_stage, new_stage_name = _compute_plant_stage(stats.total_xp, db)
    stats.plant_stage = new_stage
    plant_stage_changed = new_stage != old_plant_stage
    new_level, to_next, progress = level_snapshot(stats.total_xp, db)
    stats.level = new_level
    level_changed = new_level != old_level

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
            broadcast_xp_gained(xp, stats.total_xp, level=new_level, user_id=user_id)
        if streak_changed:
            broadcast_streak_updated(new_streak, user_id=user_id)
    except Exception:
        logger.exception("Failed to broadcast gamification event")

    return GamificationResult(
        xp_awarded=xp,
        total_xp=stats.total_xp,
        current_streak=stats.current_streak,
        plant_stage=new_stage,
        plant_stage_name=new_stage_name,
        plant_stage_changed=plant_stage_changed,
        streak_changed=streak_changed,
        milestone_reached=milestone_reached,
        level=new_level,
        level_changed=level_changed,
        xp_to_next_level=to_next,
        level_progress=progress,
        streak_freezes=stats.streak_freezes or 0,
        message=_build_message(
            event_type, xp, new_stage_name, milestone_reached, plant_stage_changed, level_changed, new_level
        ),
    )


def _build_message(
    event_type: str,
    xp: int,
    stage_name: str,
    milestone: int | None,
    stage_changed: bool,
    level_changed: bool = False,
    level: int = 1,
) -> str:
    parts = [f"+{xp} XP"]
    if level_changed:
        parts.append(f"Nivel {level}!")
    if stage_changed:
        parts.append(f"Tu planta creció: {stage_name}!")
    if milestone:
        parts.append(f"{milestone} días de racha!")
    return " · ".join(parts)


def consume_streak_freeze(db: Session, user_id: int = 1) -> dict:
    """Spend one stocked streak freeze to cover the current logical day.

    Mirrors the per-streak freeze semantics (#1828, global scope): the day
    becomes "covered" — ``last_activity_date`` moves to today and the streak
    is preserved (not grown). The next real activity continues the streak
    normally. A covered day does not pay the daily_activity bonus (the day
    was protected, not worked). Refuses when there is no stock or the day is
    already covered/active — consuming in that case would burn a shield for
    nothing.
    """
    stats = _get_or_create_stats(db, user_id)
    today = _today_utc()

    stock = stats.streak_freezes or 0
    if stock <= 0:
        return {"ok": False, "streak_freezes": 0, "message": "No tienes freezes disponibles"}
    if stats.last_activity_date is not None and stats.last_activity_date >= today:
        return {
            "ok": False,
            "streak_freezes": stock,
            "message": "El día de hoy ya está cubierto — no hace falta un freeze",
        }

    stats.streak_freezes = stock - 1
    stats.streak_freezes_used = (stats.streak_freezes_used or 0) + 1
    stats.last_activity_date = today
    # Race-safe under the (user_id, activity_date) unique constraint (#2139).
    StreakRecordRepository(db).get_or_create_today(xp_earned=0, user_id=user_id)
    XPEventRepository(db).add(
        XPEvent(
            event_type="streak_freeze_consumed",
            xp=0,
            user_id=user_id,
            metadata_json=json.dumps({"day": today.isoformat(), "manual": True}),
        )
    )
    db.commit()
    db.refresh(stats)
    invalidate_cache_groups("gamification")
    return {
        "ok": True,
        "streak_freezes": stats.streak_freezes,
        "message": f"Freeze usado — tu racha de {stats.current_streak} días está protegida hoy",
    }


def _ritual_day_str(ritual_day: date | str) -> str:
    """Normalize a ritual day to its ISO ``YYYY-MM-DD`` string form."""
    if isinstance(ritual_day, date):
        return ritual_day.isoformat()
    return str(ritual_day)


def ritual_dedup_key(event_type: str, ritual_day: date | str, user_id: int | None = None) -> str:
    """Idempotency key for a ritual XP event: one award per event per ritual day.

    Per tenant (#2592): passing ``user_id`` scopes the key so two users
    completing the same ritual day no longer starve each other's award.
    ``None`` keeps the legacy global key for callers without user context.
    """
    day = _ritual_day_str(ritual_day)
    if user_id is not None:
        return f"ritual:{user_id}:{day}:{event_type}"
    return f"ritual:{day}:{event_type}"


def award_ritual_event(
    db: Session,
    event_type: str,
    ritual_day: date | str,
    metadata: dict | None = None,
    user_id: int | None = None,
) -> GamificationResult:
    """Award a daily-ritual XP event — at most once per ritual day (#1816).

    ``ritual_day`` is the session's ``daily_sessions.day`` (the user-local day
    that rolls over at the configurable cutoff, see #1808), NOT the wall-clock
    date — callers must pass the day of the session they are acting on so a
    Startup completed after midnight still counts for its own ritual day.

    Idempotency is enforced by the (user_id, event_type, dedup_key) unique
    index on xp_events: retried requests, replays and second devices acting on
    the same ritual day collapse into a single award and return a zero-award
    result. ``user_id`` embeds the tenant in the dedup key (#2592) and scopes
    the ledger row itself (#2593) — the dedup is per (user, ritual day), not
    global. Callers without user context (``user_id=None``) keep the legacy
    global key — dedup-compatible with rows written before user scoping —
    and the row falls back to the bootstrap admin (1).
    """
    if event_type not in RITUAL_EVENT_TYPES:
        raise ValueError(f"Not a ritual XP event: {event_type!r}")
    day = _ritual_day_str(ritual_day)
    return process_event(
        db,
        event_type,
        {**(metadata or {}), "ritual_day": day},
        dedup_key=ritual_dedup_key(event_type, day, user_id),
        user_id=user_id if user_id is not None else 1,
    )
