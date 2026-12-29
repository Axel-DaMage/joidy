"""Shared httpx.AsyncClient pool — one client per timeout profile (#998).

Creating a fresh AsyncClient per request pays a new TCP+TLS handshake and
skips connection reuse/keep-alive on hot paths (embeddings, AI calls,
integrations). This module hands out pooled clients keyed by timeout so
call sites keep their `async with` shape without closing shared state.

Usage:
    async with http_client(timeout=30.0) as client:
        resp = await client.get(...)

Register `aclose_http_clients` on app shutdown (main.py lifespan).
"""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from config import settings
from middleware.correlation_id import get_correlation_id

# Pooled connections belong to the event loop that opened them, so each client
# is remembered with its loop.
_clients: dict[float, tuple[asyncio.AbstractEventLoop, httpx.AsyncClient]] = {}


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
        client = httpx.AsyncClient(timeout=timeout)
        _clients[timeout] = (loop, client)
    yield client


async def aclose_http_clients() -> None:
    loop = asyncio.get_running_loop()
    for owner, client in _clients.values():
        if owner is loop and not client.is_closed:
            await client.aclose()
    _clients.clear()
