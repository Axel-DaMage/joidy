"""Runtime AI availability gate (#1697).

``settings.ai_service_enabled`` only reflects deployment intent — it is a
static env flag. When no usable provider exists (no API key / model
installed, or every provider unreachable) the AI module must deactivate
completely: routers answer with the ``disabled`` contract, no embedding
tasks are spawned, and no retry storm is allowed to hold DB pool
connections. The module re-enables automatically once a provider becomes
available — the probe below is cached for a short TTL, so installing a key
or fixing a base URL takes effect without a restart.
"""

import asyncio
import logging
import time

from config import settings
from services.http_client import http_client, internal_headers

logger = logging.getLogger(__name__)

_HEALTH_TTL_SECONDS = 60.0
_health_cache: tuple[dict | None, float] | None = None
# In-flight coalescing (#2276): concurrent TTL misses must share a single
# /health probe instead of each firing a duplicate request. The task is
# paired with its owning loop because asyncio tasks are loop-bound — an
# entry left by a closed loop (``asyncio.run`` callers, tests) must never
# be awaited from another loop.
_health_in_flight: tuple[asyncio.AbstractEventLoop, asyncio.Task[dict]] | None = None


def reset_ai_health_cache() -> None:
    """Drop the cached ai-service /health body — testing hook."""
    global _health_cache, _health_in_flight
    _health_cache = None
    _health_in_flight = None


async def ai_service_health() -> dict:
    """Fetch (cached) the ai-service /health body; ``{}`` when unreachable."""
    global _health_in_flight
    now = time.monotonic()
    if _health_cache is not None and now - _health_cache[1] < _HEALTH_TTL_SECONDS:
        return _health_cache[0] or {}
    loop = asyncio.get_running_loop()
    if _health_in_flight is not None and _health_in_flight[0] is loop:
        # A probe is already running on this loop — share its result rather
        # than firing a duplicate /health request. shield() keeps one
        # caller's cancellation from killing the shared probe.
        return await asyncio.shield(_health_in_flight[1])
    task = asyncio.create_task(_probe_health())
    _health_in_flight = (loop, task)
    try:
        return await asyncio.shield(task)
    finally:
        if _health_in_flight is not None and _health_in_flight[1] is task:
            _health_in_flight = None


async def _probe_health() -> dict:
    """Single upstream /health probe behind ``ai_service_health``'s gate."""
    global _health_cache
    body: dict | None = None
    try:
        async with http_client(timeout=3.0) as client:
            r = await client.get(f"{settings.ai_service_url}/health", headers=internal_headers())
            if r.status_code == 200:
                body = r.json()
    except Exception:
        logger.warning("[ai] ai-service health check failed, assuming unavailable", exc_info=True)
    _health_cache = (body, time.monotonic())
    return body or {}


async def ai_module_available() -> bool:
    """True only when the AI module can actually serve requests.

    Requires both the env flag and a reachable provider — the ai-service
    reports ``ai_enabled`` only when the configured LLM *and* embedding
    providers are available, so installing a key or model flips this back
    to True on the next probe.
    """
    if not settings.ai_service_enabled:
        return False
    body = await ai_service_health()
    return bool(body.get("ai_enabled") or body.get("llm_available"))
