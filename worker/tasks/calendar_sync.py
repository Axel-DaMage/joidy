"""
Periodic Google Calendar sync (#1134).

Triggers the API's POST /integrations/google/calendar/sync every
CALENDAR_SYNC_INTERVAL seconds so the local event cache stays fresh even
when the frontend is closed. The actual Google API calls (tokens, sync
tokens, upserts) live in the API — the worker only pulls the trigger.
"""

import asyncio
import logging
import uuid

import httpx
import task_status
from config import settings
from logging_config import set_correlation_id

from tasks import joidy_daily_writer

logger = logging.getLogger(__name__)

# Bounded retry for transient API/network failures inside calendar_sync_loop (#2048).
SYNC_MAX_ATTEMPTS = 3
SYNC_INITIAL_BACKOFF = 2.0  # seconds; exponential backoff: 2s, 4s


def _is_transient_error(exc: Exception) -> bool:
    """Return True for network/transport errors, 429s, and 5xx responses."""
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        return code == 429 or code >= 500
    return isinstance(exc, (httpx.HTTPError, OSError))


async def trigger_calendar_sync() -> bool:
    """Ask the API to sync Google Calendars once. Returns True on success."""
    cid = set_correlation_id(f"cal-sync-{uuid.uuid4().hex[:12]}")
    async with httpx.AsyncClient(timeout=60.0) as client:
        token = await joidy_daily_writer._get_auth_token(client)
        headers = {"X-Request-ID": cid}
        if token:
            headers["Authorization"] = f"Bearer {token}"

        resp = await client.post(f"{settings.api_url}/integrations/google/calendar/sync", headers=headers)

        if resp.status_code == 401:
            # Service token rejected — re-fetch and retry once.
            logger.warning("[calendar] Auth token rejected, retrying...")
            token = await joidy_daily_writer._get_auth_token(client)
            if token:
                headers["Authorization"] = f"Bearer {token}"
                resp = await client.post(f"{settings.api_url}/integrations/google/calendar/sync", headers=headers)

        if resp.status_code == 401:
            logger.info("[calendar] Google no está conectado — sync omitido")
            return False
        resp.raise_for_status()

        data = resp.json()
        calendars = data.get("calendars", [])
        synced = sum(1 for c in calendars if "error" not in c)
        logger.info("[calendar] Sync OK: %d/%d calendars", synced, len(calendars))
        return True


async def _run_sync_with_retry(
    max_attempts: int = SYNC_MAX_ATTEMPTS,
    initial_backoff: float = SYNC_INITIAL_BACKOFF,
) -> bool:
    """Run ``trigger_calendar_sync`` with bounded exponential backoff on transient failures."""
    for attempt in range(1, max_attempts + 1):
        try:
            return await trigger_calendar_sync()
        except Exception as exc:
            # Exception type only — str(exc) on httpx.HTTPStatusError embeds
            # the request URL, which can carry sensitive params (#1299, #2307).
            if not _is_transient_error(exc):
                logger.error("[calendar] Sync failed (non-retryable): %s", type(exc).__name__)
                return False
            if attempt >= max_attempts:
                logger.error("[calendar] Sync failed after %d attempts: %s", max_attempts, type(exc).__name__)
                return False
            backoff = initial_backoff * (2 ** (attempt - 1))
            logger.warning(
                "[calendar] Sync attempt %d/%d failed: %s — retrying in %.1fs",
                attempt,
                max_attempts,
                type(exc).__name__,
                backoff,
            )
            await asyncio.sleep(backoff)
    return False


async def calendar_sync_loop() -> None:
    """Trigger a Google Calendar sync periodically (first run after one interval)."""
    while True:
        await asyncio.sleep(settings.calendar_sync_interval)
        task_status.record_activity("calendar_sync")  # #2306 — loop progress
        await _run_sync_with_retry()
