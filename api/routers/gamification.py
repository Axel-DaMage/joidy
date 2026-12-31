import logging
from typing import Any

from database import get_db
from fastapi import APIRouter, BackgroundTasks, Depends
from models.gamification import StreakRecord, UserStats, XPEvent
from pydantic import BaseModel, Field
from repositories import UserStatsRepository, XPEventRepository
from services.auth_service import get_current_user
from services.gamification_engine import (
    PLANT_STAGES,
    GamificationResult,
    consume_streak_freeze,
    level_snapshot,
    no_award_result,
    process_event,
)
from services.response_cache import invalidate_cache_groups, register_cache_clearer, ttl_cache
from services.timezone_utils import get_logical_today
from sqlalchemy.orm import Session

router = APIRouter(prefix="/gamification", tags=["gamification"])
logger = logging.getLogger(__name__)

MIN_POMODORO_XP_MINUTES = 20


@ttl_cache(ignore_params={"db"})
def _cached_stats(db: Session, user_id: int) -> Any:
    stats = db.query(UserStats).filter(UserStats.user_id == user_id).first()
    if not stats:
        # Auto-create on first access — race-safe via the repository's
        # get_or_create (#2139): a concurrent creator's unique violation is
        # translated into re-reading the winner instead of a 500.
        stats = UserStatsRepository(db).get_or_create(user_id=user_id)
        db.commit()
        db.refresh(stats)

    stage_name = PLANT_STAGES[stats.plant_stage][1] if stats.plant_stage < len(PLANT_STAGES) else PLANT_STAGES[-1][1]
    next_stage_xp = PLANT_STAGES[stats.plant_stage + 1][0] if stats.plant_stage + 1 < len(PLANT_STAGES) else None
    level, xp_to_next_level, level_progress = level_snapshot(stats.total_xp, db)

    # Heal: active today but streak still at 0 (written by old buggy engine).
    # ``>=`` covers the #1818 switch-over window, same as the engine itself.
    if (
        stats.current_streak == 0
        and stats.last_activity_date is not None
        and stats.last_activity_date >= get_logical_today()
    ):
        stats.current_streak = 1
        if stats.longest_streak < 1:
            stats.longest_streak = 1
        db.commit()
        db.refresh(stats)

    return {
        "total_xp": stats.total_xp,
        "current_streak": stats.current_streak,
        "longest_streak": stats.longest_streak,
        "plant_stage": stats.plant_stage,
        "plant_stage_name": stage_name,
        "next_stage_xp": next_stage_xp,
        "xp_to_next_stage": (next_stage_xp - stats.total_xp) if next_stage_xp else None,
        # Level economy (#1828)
        "level": level,
        "xp_to_next_level": xp_to_next_level,
        "level_progress": level_progress,
        "streak_freezes": stats.streak_freezes or 0,
        "streak_freezes_earned": stats.streak_freezes_earned or 0,
        "streak_freezes_used": stats.streak_freezes_used or 0,
        "last_activity_date": stats.last_activity_date.isoformat() if stats.last_activity_date else None,
    }


register_cache_clearer(_cached_stats.cache_clear, groups={"gamification"})


@router.get("/stats")
def get_stats(db: Session = Depends(get_db), user_id: int = Depends(get_current_user)) -> Any:
    return _cached_stats(db, user_id)


@router.get("/streak-history")
def get_streak_history(
    days: int = 30,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Any:
    records = (
        db.query(StreakRecord)
        .filter(StreakRecord.user_id == user_id)
        .order_by(StreakRecord.activity_date.desc())
        .limit(days)
        .all()
    )
    return [{"date": r.activity_date.isoformat(), "xp": r.xp_earned} for r in records]


@ttl_cache(ignore_params={"db"})
def _cached_recent_events(limit: int = 20, user_id: int = 1, db: Session = Depends(get_db)) -> Any:
    events = db.query(XPEvent).filter(XPEvent.user_id == user_id).order_by(XPEvent.created_at.desc()).limit(limit).all()
    return [
        {
            "type": e.event_type,
            "xp": e.xp,
            "at": e.created_at.isoformat(),
        }
        for e in events
    ]


def get_recent_events(limit: int = 20, user_id: int = 1, db: Session = Depends(get_db)) -> Any:
    return _cached_recent_events(limit=limit, user_id=user_id, db=db)


register_cache_clearer(_cached_recent_events.cache_clear, groups={"gamification"})


@router.get("/recent-events")
def get_recent_events_route(
    limit: int = 20,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Any:
    if limit < 1:
        limit = 1
    if limit > 500:
        limit = 500
    return get_recent_events(limit=limit, user_id=user_id, db=db)


@router.post("/ping")
def ping_activity(
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Any:
    """Called when user opens the app — awards daily XP if not already done today."""
    gami = process_event(db, "daily_activity", user_id=user_id)
    invalidate_cache_groups("gamification")

    # Reload full stats so the response includes next_stage_xp, xp_to_next_stage, etc.
    stats = db.query(UserStats).filter_by(user_id=user_id).first()
    next_stage_xp = PLANT_STAGES[gami.plant_stage + 1][0] if gami.plant_stage + 1 < len(PLANT_STAGES) else None
    return {
        **vars(gami),
        "longest_streak": stats.longest_streak if stats else 0,
        "next_stage_xp": next_stage_xp,
        "xp_to_next_stage": (next_stage_xp - gami.total_xp) if next_stage_xp else None,
        "last_activity_date": stats.last_activity_date.isoformat() if stats and stats.last_activity_date else None,
    }


class PomodoroCompleteRequest(BaseModel):
    duration_minutes: int = Field(gt=0, le=600)
    # Required since #1320: the client-generated id is the idempotency key —
    # without it every call minted fresh XP.
    pomodoro_id: str = Field(min_length=1, max_length=100)


def _pomodoro_dedup_key(pomodoro_id: str) -> str:
    return f"pomodoro:{pomodoro_id}"


def _enriched_stats_response(gami: GamificationResult, stats: UserStats | None) -> dict:
    next_stage_xp = PLANT_STAGES[gami.plant_stage + 1][0] if gami.plant_stage + 1 < len(PLANT_STAGES) else None
    return {
        **vars(gami),
        "longest_streak": stats.longest_streak if stats else 0,
        "next_stage_xp": next_stage_xp,
        "xp_to_next_stage": (next_stage_xp - gami.total_xp) if next_stage_xp else None,
        "streak_freezes_earned": stats.streak_freezes_earned if stats else 0,
        "streak_freezes_used": stats.streak_freezes_used if stats else 0,
        "last_activity_date": stats.last_activity_date.isoformat() if stats and stats.last_activity_date else None,
    }


@router.post("/pomodoro")
def complete_pomodoro(
    data: PomodoroCompleteRequest,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Any:
    """Awards XP for a COMPLETED focus session.

    Anti-farm: only sessions of at least MIN_POMODORO_XP_MINUTES earn XP, and
    replaying the same pomodoro_id never awards twice — the (event_type,
    dedup_key) unique index on xp_events is the hard guarantee (#1320).
    Multiple pomodoros per day are legitimate, so there is no daily cap
    (unlike daily_activity).
    """
    dedup_key = _pomodoro_dedup_key(data.pomodoro_id)
    if XPEventRepository(db).find_by_dedup_key("pomodoro_completed", dedup_key, user_id):
        gami = no_award_result(db, "Sesión ya registrada", user_id=user_id)
        status = "duplicate"
    elif data.duration_minutes < MIN_POMODORO_XP_MINUTES:
        gami = no_award_result(db, "Sesión demasiado corta para XP", user_id=user_id)
        status = "too_short"
    else:
        gami = process_event(
            db,
            "pomodoro_completed",
            {"pomodoro_id": data.pomodoro_id, "duration_minutes": data.duration_minutes},
            dedup_key=dedup_key,
            user_id=user_id,
        )
        status = "awarded" if gami.xp_awarded > 0 else "duplicate"
    invalidate_cache_groups("gamification")
    if status == "awarded":
        try:
            from services.joidy_vault_writer import write_daily

            write_daily(db, user_id=user_id)
        except Exception:
            logger.warning("Failed to refresh daily note after pomodoro", exc_info=True)

    stats = db.query(UserStats).filter_by(user_id=user_id).first()
    return {"status": status, **_enriched_stats_response(gami, stats)}


@router.post("/streak/freeze")
def freeze_global_streak(db: Session = Depends(get_db), user_id: int = Depends(get_current_user)) -> Any:
    """Spend one stocked streak freeze to cover the current logical day (#1828).

    Global-scope counterpart of ``POST /personal-streaks/{id}/freeze`` — the
    shields are earned at global streak milestones and auto-consumed when a
    gap would break the streak; this endpoint spends one proactively. The
    covered day preserves the streak (it does not grow) and does not pay
    the daily-activity bonus.
    """
    return consume_streak_freeze(db, user_id=user_id)
