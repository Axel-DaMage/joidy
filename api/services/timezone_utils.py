"""Timezone-aware day-boundary helpers for streak and gamification logic.

The Docker container runs in UTC by default, but the user's local calendar day
may differ. These helpers compute "today" and "now" in the configured user
timezone (``settings.user_timezone``, an IANA zone name) so that streaks, daily
activity, XP timestamps, and mood entries use the user-local day rather than the
server UTC day.

Two definitions of "today" exist, deliberately (#1818):

- :func:`get_logical_today` — THE canonical day for user-activity attribution
  (XP, streaks, mood, ritual, daily note). The day rolls over at the
  configurable cutoff hour (``settings.ritual_day_cutoff_hour``, default
  04:00) instead of midnight, so late-night work counts for the evening it
  belongs to.
- :func:`get_local_today` — the plain user-local calendar date (midnight
  rollover). Only for calendar/deadline semantics: goal expiry, planning
  assignments mirrored to external calendars, statistical windows.

Timestamps stored in the DB should still be UTC; only the "what day is it for
the user" logic should use these helpers. See issue #650.
"""

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from config import settings

# Cache the ZoneInfo object — constructing it on every call is wasteful and the
# setting rarely changes at runtime.
_tz_cache: ZoneInfo | None = None
_tz_cache_key: str | None = None


def get_user_tz() -> ZoneInfo:
    """Return the configured user timezone as a ``ZoneInfo`` instance.

    Falls back to UTC if the configured zone name is invalid.
    """
    global _tz_cache, _tz_cache_key
    key = settings.user_timezone or "UTC"
    if _tz_cache is None or _tz_cache_key != key:
        try:
            _tz_cache = ZoneInfo(key)
        except ZoneInfoNotFoundError:
            _tz_cache = ZoneInfo("UTC")
        _tz_cache_key = key
    return _tz_cache


def get_local_now() -> datetime:
    """Return the current moment as a timezone-aware datetime in the user tz."""
    return datetime.now(get_user_tz())


def get_local_today() -> date:
    """Return today's date in the configured user timezone.

    .. deprecated::
        For day-boundary *attribution* (streaks, daily activity, XP
        idempotency, mood entries) use :func:`get_logical_today` — the
        canonical cutoff-aware "today" (#1818). ``get_local_today`` remains
        for plain calendar-date uses (deadlines, calendar mirroring, audit
        windows) where local midnight is the correct boundary.
    """
    return get_local_now().date()


# Default local hour at which the ritual day rolls over (#1808). Mirrors the
# ``ritual_day_cutoff_hour`` default in config.Settings — a malformed env
# value falls back to this rather than breaking the ritual.
DEFAULT_RITUAL_CUTOFF_HOUR = 4


def get_ritual_cutoff_hour() -> int:
    """Return the local hour (0-23) at which the ritual day rolls over.

    Reads ``settings.ritual_day_cutoff_hour``; a missing or malformed value
    falls back to ``DEFAULT_RITUAL_CUTOFF_HOUR`` (04:00) and out-of-range
    values are clamped, so a broken env can never wedge the ritual.
    """
    try:
        hour = int(settings.ritual_day_cutoff_hour)
    except (TypeError, ValueError):
        return DEFAULT_RITUAL_CUTOFF_HOUR
    return min(max(hour, 0), 23)


def get_logical_today(now: datetime | None = None, cutoff_hour: int | None = None) -> date:
    """Return the canonical logical day for ``now`` (default: the current moment).

    THE one definition of "today" across gamification (XP dedup, global
    streak, ``daily_activity``), personal streaks, mood entries, the daily
    ritual and the daily note (#1818): the user-local calendar day shifted by
    the configured cutoff hour. Before ``cutoff_hour``:00 local time the
    logical day is still the previous calendar date, so activity at 02:00
    counts for the day that evening belonged to and the day only rolls over
    at 04:00 (default). With ``ritual_day_cutoff_hour = 0`` the logical day
    degrades to plain local midnight.

    ``now`` must be a timezone-aware datetime; it is converted into the user
    timezone. ``cutoff_hour`` overrides the configured value (used by tests).

    Historical rows are NOT migrated: dates already stored keep their
    midnight-boundary meaning, only new attribution uses the logical day. The
    gamification engine additionally treats a future-dated
    ``last_activity_date`` (possible only during the switch-over window or
    after a cutoff increase) as same-day so the transition can neither
    duplicate the daily XP nor break the streak.
    """
    local_now = (now if now is not None else get_local_now()).astimezone(get_user_tz())
    hour = get_ritual_cutoff_hour() if cutoff_hour is None else min(max(int(cutoff_hour), 0), 23)
    day = local_now.date()
    if local_now.hour < hour:
        day -= timedelta(days=1)
    return day


def get_ritual_day(now: datetime | None = None, cutoff_hour: int | None = None) -> date:
    """Return the ritual day for ``now`` — an alias of :func:`get_logical_today`.

    Kept under the ritual name for the daily-ritual path (#1808); since #1818
    the ritual day and the global logical day are the same definition.
    """
    return get_logical_today(now, cutoff_hour)


def to_utc_datetime(local_day: date) -> datetime:
    """Convert a user-local calendar day to a UTC-aware datetime at midnight.

    Useful when querying DB columns that store UTC timestamps but the query
    boundary should be the user-local day (e.g. "notes created today").
    The returned datetime is the start of ``local_day`` expressed in UTC.
    """
    # Midnight in the user tz, then convert to UTC.
    local_midnight = datetime.combine(local_day, datetime.min.time(), tzinfo=get_user_tz())
    return local_midnight.astimezone(UTC)
