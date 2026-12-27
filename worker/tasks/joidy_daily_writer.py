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
from config import settings
from logging_config import set_correlation_id

logger = logging.getLogger(__name__)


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


async def write_generated_files() -> None:
    """Call the API to trigger writing of all generated files."""
    cid = set_correlation_id(f"writer-{uuid.uuid4().hex[:12]}")
    async with httpx.AsyncClient(timeout=30.0) as client:
        try:
            token = await _get_auth_token(client)
            headers = {"X-Request-ID": cid}
            if token:
                headers["Authorization"] = f"Bearer {token}"

            await asyncio.gather(
                client.post(f"{settings.api_url}/vault/write-daily", headers=headers),
                client.post(f"{settings.api_url}/vault/write-objectives", headers=headers),
                client.post(f"{settings.api_url}/vault/write-skills", headers=headers),
                return_exceptions=True,
            )

            logger.info("[writer] generated vault files updated at %s", datetime.now().astimezone().isoformat())
        except Exception as e:
            logger.exception("[writer] Failed to write generated vault files: %s", e)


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
    """Run writes at startup and then at each user-local ritual-day cutoff."""
    # Run immediately on startup as a fallback for event-driven writes missed
    # while the stack was down.
    await write_generated_files()

    while True:
        seconds_until_cutoff = _seconds_until_next_cutoff()
        logger.info("[writer] Next generated-files update in %.0fs", seconds_until_cutoff)
        await asyncio.sleep(seconds_until_cutoff)
        await write_generated_files()
