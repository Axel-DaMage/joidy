"""Shared httpx.AsyncClient pool — one client per timeout profile (#998).

Creating a fresh AsyncClient per request pays a new TCP+TLS handshake and
skips connection reuse/keep-alive on hot paths (embeddings, AI calls,
integrations). This module hands out pooled clients keyed by timeout so
call sites keep their `async with` shape without closing shared state.

The pool is bounded (#2276): the dict is keyed by the raw timeout float, so
callers passing computed/unbounded values would grow it — and its open
sockets — forever. Profiles beyond ``_MAX_POOLED_CLIENTS`` get a private,
self-closing client instead of a pooled one.

Usage:
    async with http_client(timeout=30.0) as client:
        resp = await client.get(...)

Register `aclose_http_clients` on app shutdown (main.py lifespan).
"""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from config import settings
from middleware.correlation_id import get_correlation_id

logger = logging.getLogger(__name__)

# Pooled connections belong to the event loop that opened them, so each client
# is remembered with its loop.
_clients: dict[float, tuple[asyncio.AbstractEventLoop, httpx.AsyncClient]] = {}

# Hard cap on distinct pooled timeout profiles (#2276). Today's call sites
# pass fixed literals, but nothing enforced that — the cap does.
_MAX_POOLED_CLIENTS = 16


def internal_headers() -> dict[str, str]:
    """Build headers for internal service calls (API → ai-service / worker).

    Always forwards the current correlation ID as ``X-Request-ID`` and attaches
    ``X-Internal-Secret`` when ``settings.internal_secret`` is configured.
    """
    headers: dict[str, str] = {"X-Request-ID": get_correlation_id()}
    if settings.internal_secret:
        headers["X-Internal-Secret"] = settings.internal_secret
    return headers


@asynccontextmanager
async def http_client(timeout: float = 30.0) -> AsyncIterator[httpx.AsyncClient]:
    loop = asyncio.get_running_loop()
    owner, client = _clients.get(timeout, (None, None))
    if owner is not None and owner is not loop and not owner.is_closed():
        # ``asyncio.run`` from a worker thread: reusing the main loop's sockets
        # fails with "Event loop is closed", so this call gets its own client.
        async with httpx.AsyncClient(timeout=timeout) as own:
            yield own
        return
    if client is None or client.is_closed or owner is not loop:
        if timeout not in _clients:
            # Reap dead entries before enforcing the cap so a closed pooled
            # client cannot occupy a slot forever.
            for key, (_owner, pooled) in list(_clients.items()):
                if pooled.is_closed:
                    del _clients[key]
            if len(_clients) >= _MAX_POOLED_CLIENTS:
                # Pool is full of live profiles: hand out a private client so
                # ``_clients`` can never grow unboundedly (#2276).
                async with httpx.AsyncClient(timeout=timeout) as own:
                    yield own
                return
        client = httpx.AsyncClient(timeout=timeout)
        _clients[timeout] = (loop, client)
    yield client


async def aclose_http_clients() -> None:
    """Close every pooled client on the loop that owns its sockets (#2276).

    - Same loop: awaited directly.
    - Another still-running loop (e.g. a worker thread's ``asyncio.run``):
      the close is scheduled there via ``run_coroutine_threadsafe`` and
      awaited with a bound so a stopped-but-unclosed loop cannot hang
      shutdown.
    - A closed loop: nothing can run ``aclose`` on it anymore, so the client
      is closed on a throwaway loop in a worker thread — closing an idle
      transport's sockets is loop-agnostic.

    The previous implementation simply dropped clients owned by other loops,
    leaking their sockets until GC.
    """
    loop = asyncio.get_running_loop()
    for owner, client in list(_clients.values()):
        if client.is_closed:
            continue
        try:
            if owner is loop:
                await client.aclose()
            elif owner is not None and not owner.is_closed():
                await asyncio.wait_for(
                    asyncio.wrap_future(asyncio.run_coroutine_threadsafe(client.aclose(), owner)),
                    timeout=5.0,
                )
            else:
                await asyncio.to_thread(asyncio.run, client.aclose())
        except Exception:
            logger.warning(
                "Failed to aclose a pooled httpx client; its sockets are left to GC",
                exc_info=True,
            )
    _clients.clear()
