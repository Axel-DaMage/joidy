"""Mood Tracker Service — daily mood recording and analytics."""

from datetime import date, datetime, timedelta

from models.mood_entry import MoodEntry
from services.timezone_utils import get_logical_today
from sqlalchemy import case, func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

# Streak scan bound (#2275): the streak ends at the first missing day near
# today, so ``get_mood_stats`` walks backwards in ~1-year windows of indexed
# ``entry_date`` reads and stops at the first gap instead of hydrating every
# entry ever recorded. ``_STREAK_MAX_WINDOWS`` bounds even unbroken
# multi-year histories; the reported streak is exact up to
# ``_STREAK_WINDOW_DAYS * _STREAK_MAX_WINDOWS`` days back.
_STREAK_WINDOW_DAYS = 370
_STREAK_MAX_WINDOWS = 4


def _today() -> date:
    # Mood entries are user-activity attribution — the cutoff-aware logical
    # day (#1818), so a check-in at 02:00 belongs to the evening's day.
    return get_logical_today()


def _mood_for_day(db: Session, user_id: int, day: date) -> MoodEntry | None:
    return db.query(MoodEntry).filter(MoodEntry.user_id == user_id, MoodEntry.entry_date == day).first()


def create_or_update_mood(db: Session, user_id: int, score: int, note: str | None = None) -> MoodEntry:
    """Create or update today's mood entry for a user (upsert by date).

    Exactly-once under concurrency (#2139): ``uq_mood_entry_user_date`` is
    the backstop for the select-then-insert — a concurrent double-submit
    that loses the race rolls back, re-reads the winner's row and applies
    this call's values instead of surfacing an IntegrityError 500.
    """
    today = _today()
    entry = _mood_for_day(db, user_id, today)
    if entry:
        entry.score = score
        entry.note = note
        db.commit()
    else:
        entry = MoodEntry(
            user_id=user_id,
            score=score,
            note=note,
            entry_date=today,
        )
        db.add(entry)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            entry = _mood_for_day(db, user_id, today)
            if entry is None:
                # Constraint fired but no row — not a duplicate-day
                # conflict; surface the real error.
                raise
            entry.score = score
            entry.note = note
            db.commit()
    db.refresh(entry)
    return entry


def get_today_mood(db: Session, user_id: int) -> MoodEntry | None:
    """Get today's mood entry for a user, or None if not yet recorded."""
    return db.query(MoodEntry).filter(MoodEntry.user_id == user_id, MoodEntry.entry_date == _today()).first()


def get_mood_history(
    db: Session, user_id: int, days: int = 30, updated_since: datetime | None = None
) -> list[MoodEntry]:
    """Get mood entries for the last N days, ordered oldest → newest.

    ``updated_since`` (naive UTC, inclusive) turns this into the incremental
    sync pull (#2793): the ``days`` window is dropped and every entry whose
    ``updated_at`` changed since the cursor is returned, oldest→newest by
    ``updated_at`` so the client can store the last seen timestamp as its
    next cursor.
    """
    if updated_since is not None:
        return (
            db.query(MoodEntry)
            .filter(
                MoodEntry.user_id == user_id,
                MoodEntry.updated_at >= updated_since,
            )
            .order_by(MoodEntry.updated_at.asc(), MoodEntry.id.asc())
            .all()
        )
    if days < 1:
        days = 1
    if days > 366:
        days = 366
    since = _today() - timedelta(days=days)
    return (
        db.query(MoodEntry)
        .filter(
            MoodEntry.user_id == user_id,
            MoodEntry.entry_date >= since,
        )
        .order_by(MoodEntry.entry_date.asc())
        .all()
    )


def get_mood_stats(db: Session, user_id: int) -> dict:
    """Compute mood statistics: average score, current streak, and note correlation.

    - ``average``: mean score across all entries (rounded to 2 decimals).
    - ``streak``: consecutive days (ending today or yesterday) with a mood entry.
    - ``total_entries``: total number of recorded mood entries.
    - ``notes_correlation``: how many mood entries include a note vs. total.
    """
    # Aggregate in SQL instead of hydrating every entry ever recorded (#1523):
    # one row for count/avg/notes stats, plus a single-column projection of
    # entry_date for the consecutive-day streak walk.
    agg = (
        db.query(
            func.count(MoodEntry.id).label("total"),
            func.avg(MoodEntry.score).label("avg_score"),
            func.coalesce(
                func.sum(case((func.trim(MoodEntry.note) != "", 1), else_=0)),
                0,
            ).label("with_note"),
        )
        .filter(MoodEntry.user_id == user_id)
        .one()
    )
    total = int(agg.total)

    if total == 0:
        return {
            "average": 0.0,
            "streak": 0,
            "total_entries": 0,
            "notes_correlation": 0.0,
        }

    # Average score (rounded in Python to keep half-even semantics identical
    # across PostgreSQL/SQLite backends)
    avg = round(float(agg.avg_score), 2)

    # Current streak — consecutive days ending today or yesterday. The scan
    # walks backwards in bounded windows (#2275): each pass is one indexed
    # range query, and the loop only continues into an older window while
    # the streak is still unbroken at the window edge.
    today = _today()
    cursor = today
    streak = 0
    for _ in range(_STREAK_MAX_WINDOWS):
        window_start = cursor - timedelta(days=_STREAK_WINDOW_DAYS)
        dates_set = {
            row[0]
            for row in db.query(MoodEntry.entry_date)
            .filter(
                MoodEntry.user_id == user_id,
                MoodEntry.entry_date >= window_start,
                MoodEntry.entry_date <= cursor,
            )
            .all()
        }
        gap = False
        while cursor >= window_start:
            if cursor in dates_set:
                streak += 1
            elif cursor == today:
                # No check-in today yet — the streak may still anchor at
                # yesterday; any later gap ends the scan.
                pass
            else:
                gap = True
                break
            cursor -= timedelta(days=1)
        if gap:
            break

    # Correlation: fraction of entries that include a non-blank note
    notes_correlation = round(int(agg.with_note) / total, 2)

    return {
        "average": avg,
        "streak": streak,
        "total_entries": total,
        "notes_correlation": notes_correlation,
    }
