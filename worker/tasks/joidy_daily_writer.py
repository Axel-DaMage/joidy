"""
Writes generated vault files daily.
Runs once at startup, then at the user-local ritual-day cutoff.
"""

import asyncio
import logging
import uuid
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import auth as shared_auth
import httpx
import task_status
from config import settings
from logging_config import set_correlation_id

logger = logging.getLogger(__name__)

_WRITE_ENDPOINTS: tuple[str, ...] = (
    "/vault/write-daily",
    "/vault/write-objectives",
    "/vault/write-skills",
)

# Bounded retry when one or more vault-write endpoints fail (#2145).
# Retries on the next loop iteration with exponential backoff (1m, 2m, 4m)
# before falling back to the daily ritual-day cutoff schedule.
RETRY_MAX_ATTEMPTS = 3
RETRY_INITIAL_BACKOFF = 60.0  # seconds


async def _get_auth_token(client: httpx.AsyncClient) -> str | None:
    """Return the INTERNAL_API_TOKEN service credential (#1275).

    Delegates to the lock-guarded single-flight refresher shared by every
    worker task (#1302): the vault watcher, this writer and the calendar
    sync all funnel through one ``asyncio.Lock``, so a wave of concurrent
    401s triggers exactly one fetch instead of a token-refresh stampede.
    """
    token = await shared_auth.get_auth_token(client)
    if not token:
        logger.warning("[writer] No INTERNAL_API_TOKEN configured — vault writes will fail")
        return None
    return token


def _tenancy_user_ids() -> list[int]:
    """User ids with a materialized ``{vault}/.users/{id}`` root (#2595).

    The bootstrap owner (1) always writes; each discovered numeric ``.users``
    directory gets its own write pass scoped by the ``X-User-Id`` header —
    the same tenancy attribution the vault watcher uses.
    """
    root = Path(settings.vault_path) / ".users"
    ids: list[int] = [1]
    try:
        for entry in root.iterdir():
            if entry.is_dir() and entry.name.isascii() and entry.name.isdigit() and int(entry.name) >= 1:
                ids.append(int(entry.name))
    except OSError:
        pass
    return sorted(set(ids))


async def write_generated_files() -> bool:
    """Call the API to trigger writing of all generated files.

    Returns True when every endpoint succeeded, False if any endpoint failed
    (HTTP 4xx/5xx or exception).
    """
    cid = set_correlation_id(f"writer-{uuid.uuid4().hex[:12]}")
    async with httpx.AsyncClient(timeout=30.0) as client:
        try:
            token = await _get_auth_token(client)
            base_headers = {"X-Request-ID": cid}
            if token:
                base_headers["Authorization"] = f"Bearer {token}"

            calls = []
            labels = []
            for user_id in _tenancy_user_ids():
                headers = dict(base_headers)
                if user_id > 1:
                    headers["X-User-Id"] = str(user_id)
                for endpoint in _WRITE_ENDPOINTS:
                    calls.append(client.post(f"{settings.api_url}{endpoint}", headers=headers))
                    labels.append(endpoint if user_id == 1 else f"{endpoint} (user {user_id})")

            results = await asyncio.gather(*calls, return_exceptions=True)

            failed = 0
            for endpoint, result in zip(labels, results, strict=True):
                if isinstance(result, asyncio.CancelledError):
                    raise result
                if isinstance(result, BaseException):
                    failed += 1
                    logger.error("[writer] Endpoint %s failed (%s)", endpoint, type(result).__name__)
                elif result.is_error:
                    failed += 1
                    logger.error("[writer] Endpoint %s failed with HTTP %d", endpoint, result.status_code)

            if failed:
                logger.warning("[writer] %d/%d vault write endpoints failed", failed, len(calls))
                return False

            logger.info("[writer] generated vault files updated at %s", datetime.now().astimezone().isoformat())
            return True
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("[writer] Failed to write generated vault files (%s)", type(exc).__name__)
            return False


def _user_zone() -> ZoneInfo:
    try:
        return ZoneInfo(settings.user_timezone or "UTC")
    except ZoneInfoNotFoundError:
        return ZoneInfo("UTC")


def _localize_cutoff(day: date, hour: int, tz: ZoneInfo) -> datetime:
    """Attach ``tz`` to a wall-clock cutoff, resolving DST gaps (#2307).

    ``datetime.combine(day, time(hour), tzinfo=tz)`` happily builds local
    times that do not exist — e.g. 02:00 on a spring-forward day in
    America/* — silently interpreting them with the pre-gap offset and
    shifting that day's write by an undefined amount. Round-tripping
    through UTC maps a nonexistent wall time to the first real instant
    after the gap, so the cutoff fires deterministically just after the
    skipped hour; existing local times round-trip to themselves.
    """
    naive = datetime.combine(day, time(hour=hour))
    return naive.replace(tzinfo=tz).astimezone(UTC).astimezone(tz)


def _seconds_until_next_cutoff() -> float:
    """Seconds until the next user-local ritual-day rollover."""
    tz = _user_zone()
    # Work in UTC so the result is real elapsed seconds — subtracting two
    # aware datetimes that share one tzinfo ignores the offsets and yields
    # a wall-clock difference, mismeasuring across a DST transition (#2307).
    now_utc = datetime.now(UTC)
    hour = min(max(int(settings.ritual_day_cutoff_hour), 0), 23)
    day = now_utc.astimezone(tz).date()
    cutoff_utc = _localize_cutoff(day, hour, tz).astimezone(UTC)
    if cutoff_utc <= now_utc:
        cutoff_utc = _localize_cutoff(day + timedelta(days=1), hour, tz).astimezone(UTC)
    return (cutoff_utc - now_utc).total_seconds()


async def schedule_daily_writes() -> None:
    """Run writes at startup and then at each user-local ritual-day cutoff.

    When a write pass fails, schedules a bounded retry on the next loop
    iteration with exponential backoff instead of waiting up to 24h for the
    next cutoff (#2145).
    """
    consecutive_failures = 0

    while True:
        task_status.record_activity("daily_writer")  # #2306 — loop progress
        succeeded = await write_generated_files()
        if succeeded:
            consecutive_failures = 0
            delay = _seconds_until_next_cutoff()
            logger.info("[writer] Next generated-files update in %.0fs", delay)
        elif consecutive_failures < RETRY_MAX_ATTEMPTS:
            backoff = RETRY_INITIAL_BACKOFF * (2**consecutive_failures)
            cutoff_delay = _seconds_until_next_cutoff()
            if cutoff_delay <= backoff:
                consecutive_failures = 0
                delay = cutoff_delay
                logger.info("[writer] Next generated-files update in %.0fs", delay)
            else:
                consecutive_failures += 1
                delay = backoff
                logger.warning(
                    "[writer] Scheduling retry %d/%d in %.0fs",
                    consecutive_failures,
                    RETRY_MAX_ATTEMPTS,
                    delay,
                )
        else:
            logger.error(
                "[writer] Exhausted %d retries; next attempt at ritual-day cutoff",
                RETRY_MAX_ATTEMPTS,
            )
            consecutive_failures = 0
            delay = _seconds_until_next_cutoff()
            logger.info("[writer] Next generated-files update in %.0fs", delay)

        await asyncio.sleep(delay)
