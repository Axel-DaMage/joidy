"""Personal Streaks Service — extracted from routers for better separation of concerns."""

from datetime import date, timedelta

from models.personal_streaks import PersonalStreak, StreakCheckIn
from services.timezone_utils import get_logical_today, utc_to_logical_day
from sqlalchemy import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

# ── System streaks (#1815) ──────────────────────────────────────────────────────
#
# A "system" streak (``is_system=True``, unique ``system_key``) is managed by
# product flows rather than by the user: it cannot be deleted, archived,
# manually checked in, undone or frozen (the router enforces all of this), and
# only cosmetic fields (emoji/icon, color, theme, description) stay editable.
#
# The first and currently only system streak is ``daily_ritual``: completing
# the Daily Ritual check-in flow writes a StreakCheckIn here via
# ``record_system_checkin`` — that is the *only* write path for check-ins.
#
# Reset semantics: like every other streak, ``current_streak`` is *derived*
# from check-in dates (there is no stored counter), so the reset does not
# need a stored write at all — ``compute_system_streak`` applies strict
# daily semantics and a missed day simply yields 0. ``best_streak`` and
# ``total_checkins`` are stored and are never reset. This deliberately fits
# the existing streak logic: user streaks share the same derivation, only
# with the lenient "most recent check-in" fallback that would hide breaks —
# system streaks must not inherit it.
DAILY_RITUAL_SYSTEM_KEY = "daily_ritual"

# Defaults used when the seeded system streak has to be (re)created outside
# the Alembic migration — e.g. the test suite (which builds the schema with
# create_all and never runs migrations) or a future vault import path.
_SYSTEM_STREAK_DEFAULTS: dict[str, dict] = {
    DAILY_RITUAL_SYSTEM_KEY: {
        "name": "Ritual Diario",
        "emoji": "🌅",
        "color": "#f59e0b",
        "theme": "glow",
        "category": "habito",
        "description": ("Racha permanente del ritual diario. Se reinicia si un día ritual termina sin completarse."),
    },
}

# Per-request cap on the auto-backfill window (#1321). Without it, a streak
# whose start_date is absurdly old (e.g. 0001-01-01 — previously accepted, or
# already stored in pre-validation databases) iterated day-by-day and inserted
# ~740k StreakCheckIn rows inside a single create/update request — a DoS plus
# DB bloat. Only the most recent MAX_BACKFILL_DAYS days are auto-generated;
# older history is simply left empty rather than rejecting the request.
MAX_BACKFILL_DAYS = 400


def backfill_streak_history(db: Session, streak: PersonalStreak) -> None:
    """Generates missing check-ins from start_date up to yesterday."""
    if not streak.start_date:
        return

    today = get_logical_today()
    end_date = min(utc_to_logical_day(streak.created_at), today) if streak.created_at is not None else today
    # Clamp the fill start so a single call never iterates more than
    # MAX_BACKFILL_DAYS days; the every_n anchor below still uses the real
    # start_date so day-0 alignment is preserved.
    current = max(streak.start_date, end_date - timedelta(days=MAX_BACKFILL_DAYS))

    existing_dates = {c.check_date for c in streak.checkins}

    new_dates: list[date] = []
    while current < end_date:
        if current not in existing_dates:
            should_add = False
            if streak.frequency == "daily" or not streak.frequency:
                should_add = True
            elif streak.frequency == "every_n":
                days_since_start = (current - streak.start_date).days
                if days_since_start % (streak.frequency_days or 1) == 0:
                    should_add = True

            if should_add:
                new_dates.append(current)

        current += timedelta(days=1)

    if new_dates:
        # One executemany INSERT for the whole backfill — the per-row
        # repository add() used to flush()+refresh() every inserted day, ~2
        # round trips × up to MAX_BACKFILL_DAYS rows in a single request, and
        # even a plain add_all() can't batch because created_at defaults to a
        # SQL expression (func.now()) (#1526). Rows are committed below and the
        # expired streak.checkins reloads with them.
        def _bulk_insert(days: list[date]) -> None:
            db.execute(
                insert(StreakCheckIn),
                [
                    {
                        "streak_id": streak.id,
                        "user_id": streak.user_id,
                        "check_date": check_date,
                        "note": "Auto-generado (Migración)",
                    }
                    for check_date in days
                ],
            )
            # Instrumented Column attribute: declared Column[int] but stores a
            # plain int at runtime.
            streak.total_checkins = (streak.total_checkins or 0) + len(days)

        try:
            _bulk_insert(new_dates)
            db.commit()
        except IntegrityError:
            # Lost a bulk-insert race under uq_streak_checkin_date (#2139):
            # reload the check-ins and retry once with only the days that
            # are still missing — a second conflict is a real error.
            db.rollback()
            db.refresh(streak)
            remaining = [d for d in new_dates if d not in {c.check_date for c in streak.checkins}]
            if remaining:
                _bulk_insert(remaining)
            db.commit()
        db.refresh(streak)


def compute_streak(
    checkin_dates: list[date],
    frequency: str = "daily",
    frequency_days: int = 1,
    snowball_mode: bool = False,
) -> tuple[int, int]:
    """Returns (current_streak, longest_streak) considering frequency settings.

    In snowball_mode (persistent streak), missed days never break or reset
    the counter — the streak continues accumulating continuously like a
    snowball.

    Uses the most recent check-in date as the reference point when today is
    not in the check-in set, instead of relying solely on get_logical_today().
    This avoids timezone mismatches between the frontend (which sends local
    browser dates) and the backend (which defaults to UTC). See issue #864.
    """
    if not checkin_dates:
        return 0, 0

    dates_set = set(checkin_dates)

    if snowball_mode:
        count = len(dates_set)
        return count, count
    today = get_logical_today()
    # Use the most recent check-in date as the reference "today" when the
    # server's today is not in the check-in set. This handles the case where
    # the user's local date differs from the server's UTC date.
    most_recent = max(dates_set)

    if frequency == "every_n" and frequency_days > 1:
        sorted_dates = sorted(dates_set, reverse=True)
        current = 0
        for i, d in enumerate(sorted_dates):
            if i == 0:
                # Allow the most recent check-in to be within frequency_days
                # of either server-today or the most recent check-in date.
                reference = today if today in dates_set else most_recent
                if (reference - d).days > frequency_days:
                    break
                current = 1
            else:
                gap = (sorted_dates[i - 1] - d).days
                if gap <= frequency_days:
                    current += 1
                else:
                    break

        sorted_asc = sorted(dates_set)
        longest = 1
        run = 1
        for i in range(1, len(sorted_asc)):
            gap = (sorted_asc[i] - sorted_asc[i - 1]).days
            if gap <= frequency_days:
                run += 1
                longest = max(longest, run)
            else:
                run = 1
        return current, max(longest, run) if sorted_asc else 0
    else:
        current = 0
        # Start from server-today; if not checked in, try yesterday; if
        # neither is in the set, fall back to the most recent check-in date
        # to avoid showing 0 when the timezone offset causes a date mismatch.
        cursor = today
        if cursor not in dates_set:
            cursor -= timedelta(days=1)
        if cursor not in dates_set:
            cursor = most_recent

        while cursor in dates_set:
            current += 1
            cursor -= timedelta(days=1)

        sorted_dates = sorted(dates_set)
        longest = 1
        run = 1
        for i in range(1, len(sorted_dates)):
            if (sorted_dates[i] - sorted_dates[i - 1]).days == 1:
                run += 1
                longest = max(longest, run)
            else:
                run = 1

        return current, longest


def compute_system_streak(
    checkin_dates: list[date],
    today: date | None = None,
) -> tuple[int, int]:
    """Strict (current, longest) streak math for system streaks (#1815).

    Unlike ``compute_streak``, there is no lenient "most recent check-in"
    fallback: the current run must end today or yesterday, so a day that
    passes without a check-in resets the counter to 0 — the required "missed
    ritual day breaks the streak" semantics. ``longest`` is the best
    consecutive-day run ever recorded in the check-in dates.
    """
    if not checkin_dates:
        return 0, 0

    dates_set = set(checkin_dates)
    # Logical (cutoff-aware) day (#1818): the ritual streak lives and dies by
    # the same day boundary as the ritual itself — before the cutoff the
    # logical day is still yesterday, so the streak is alive until the cutoff
    # passes, exactly like the ritual session it mirrors.
    today = today or get_logical_today()

    # Current run: consecutive days ending today (already checked in) or
    # yesterday (still alive until today's cutoff passes).
    cursor = today if today in dates_set else today - timedelta(days=1)
    current = 0
    while cursor in dates_set:
        current += 1
        cursor -= timedelta(days=1)

    sorted_dates = sorted(dates_set)
    longest = 1
    run = 1
    for i in range(1, len(sorted_dates)):
        if (sorted_dates[i] - sorted_dates[i - 1]).days == 1:
            run += 1
            longest = max(longest, run)
        else:
            run = 1

    return current, longest


def get_system_streak(db: Session, system_key: str, user_id: int = 1) -> PersonalStreak | None:
    """Look up a system streak by its ``(user_id, system_key)`` identity (#2593)."""
    return (
        db.query(PersonalStreak)
        .filter(PersonalStreak.user_id == user_id, PersonalStreak.system_key == system_key)
        .first()
    )


def ensure_system_streak(db: Session, system_key: str, user_id: int = 1) -> PersonalStreak:
    """Get-or-create a system streak for the user (idempotent).

    The Alembic migration seeds ``daily_ritual`` for the bootstrap admin on
    real databases; this exists so that environments without migrations
    (test create_all schema), later-created users (#2593) and future
    import/restore paths can safely recreate the row, and so the unique
    ``(user_id, system_key)`` contract holds even if the seed was lost.
    """
    streak = get_system_streak(db, system_key, user_id)
    if streak is not None:
        return streak

    defaults = _SYSTEM_STREAK_DEFAULTS.get(system_key, {})
    streak = PersonalStreak(
        user_id=user_id,
        name=defaults.get("name", system_key),
        emoji=defaults.get("emoji", "🔥"),
        icon=defaults.get("icon", ""),
        description=defaults.get("description", ""),
        color=defaults.get("color", ""),
        theme=defaults.get("theme", "solid"),
        category=defaults.get("category", "general"),
        start_date=get_logical_today(),
        frequency="daily",
        frequency_days=1,
        snowball_mode=False,
        is_system=True,
        system_key=system_key,
    )
    db.add(streak)
    try:
        db.commit()
    except IntegrityError:
        # Lost a create race under uq_personal_streaks_user_system_key
        # (#2139) — re-read the winner's row.
        db.rollback()
        winner = get_system_streak(db, system_key, user_id)
        if winner is None:
            raise
        return winner
    db.refresh(streak)
    return streak


def record_system_checkin(
    db: Session,
    system_key: str,
    day: date,
    note: str = "",
    mood: int | None = None,
    user_id: int = 1,
) -> PersonalStreak:
    """Write a check-in for a system streak — the ONLY check-in write path.

    Called by the ritual-completion flow (``POST /ritual/startup/complete``
    must call this with the logical ritual day once the ritual completes —
    including after "Skip today"), never by user-facing endpoints.

    Idempotent per (streak, day): a repeated completion for the same day
    updates note/mood instead of inserting a second row. ``total_checkins``
    and ``best_streak`` are maintained and are never reset.
    """
    streak = ensure_system_streak(db, system_key, user_id)

    existing = (
        db.query(StreakCheckIn)
        .filter(
            StreakCheckIn.streak_id == streak.id,
            StreakCheckIn.check_date == day,
        )
        .first()
    )
    if existing:
        if note:
            existing.note = note
        if mood is not None:
            existing.mood = mood
        db.commit()
    else:
        db.add(
            StreakCheckIn(
                streak_id=streak.id,
                user_id=user_id,
                check_date=day,
                note=note,
                mood=mood,
            )
        )
        # Instrumented Column attribute: stores a plain int at runtime.
        streak.total_checkins = (streak.total_checkins or 0) + 1
        try:
            db.commit()
        except IntegrityError:
            # Lost a check-in race under uq_streak_checkin_date (#2139):
            # fold note/mood into the winner's row like the pre-existing
            # path — the raced insert is rolled back, so total_checkins
            # must not be incremented again.
            db.rollback()
            db.refresh(streak)
            winner = (
                db.query(StreakCheckIn)
                .filter(
                    StreakCheckIn.streak_id == streak.id,
                    StreakCheckIn.check_date == day,
                )
                .first()
            )
            if winner is None:
                raise
            if note:
                winner.note = note
            if mood is not None:
                winner.mood = mood
            db.commit()

    db.refresh(streak)

    # best_streak only ever grows (#1815: resets never touch it). Tracking
    # ``longest`` — not ``current`` — also covers a late check-in that
    # extends a historical run no longer ending today/yesterday.
    _current, longest = compute_system_streak([c.check_date for c in streak.checkins])
    if longest > (streak.best_streak or 0):
        streak.best_streak = longest
        db.commit()
        db.refresh(streak)

    return streak
