"""
Writes generated vault files daily.
Runs once at startup, then at the user-local ritual-day cutoff.
"""

import asyncio
import logging
import uuid
from datetime import datetime, time, timedelta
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


async def write_generated_files() -> bool:
    """Call the API to trigger writing of all generated files.

    Returns True when every endpoint succeeded, False if any endpoint failed
    (HTTP 4xx/5xx or exception).
    """
    cid = set_correlation_id(f"writer-{uuid.uuid4().hex[:12]}")
    async with httpx.AsyncClient(timeout=30.0) as client:
        try:
            token = await _get_auth_token(client)
            headers = {"X-Request-ID": cid}
            if token:
                headers["Authorization"] = f"Bearer {token}"

            results = await asyncio.gather(
                *(client.post(f"{settings.api_url}{endpoint}", headers=headers) for endpoint in _WRITE_ENDPOINTS),
                return_exceptions=True,
            )

            failed = 0
            for endpoint, result in zip(_WRITE_ENDPOINTS, results, strict=True):
                if isinstance(result, asyncio.CancelledError):
                    raise result
                if isinstance(result, BaseException):
                    failed += 1
                    logger.error("[writer] Endpoint %s failed (%s)", endpoint, type(result).__name__)
                elif result.is_error:
                    failed += 1
                    logger.error("[writer] Endpoint %s failed with HTTP %d", endpoint, result.status_code)

            if failed:
                logger.warning("[writer] %d/%d vault write endpoints failed", failed, len(_WRITE_ENDPOINTS))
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


def _seconds_until_next_cutoff() -> float:
    """Seconds until the next user-local ritual-day rollover."""
    tz = _user_zone()
    now = datetime.now(tz)
    hour = min(max(int(settings.ritual_day_cutoff_hour), 0), 23)
    cutoff = datetime.combine(now.date(), time(hour=hour), tzinfo=tz)
    if cutoff <= now:
        cutoff += timedelta(days=1)
    return (cutoff - now).total_seconds()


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
