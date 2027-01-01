"""Unit tests for ``services.http_client.internal_headers`` (#2043)."""

import asyncio
import threading

import httpx
from middleware.correlation_id import correlation_id_var, set_correlation_id
from services import http_client as hc
from services.http_client import aclose_http_clients, http_client, internal_headers


def test_internal_headers_includes_correlation_id_without_secret(monkeypatch):
    monkeypatch.setattr("services.http_client.settings.internal_secret", "")
    token = correlation_id_var.set("")
    try:
        set_correlation_id("req-abc-123")
        headers = internal_headers()
        assert headers == {"X-Request-ID": "req-abc-123"}
        assert "X-Internal-Secret" not in headers
    finally:
        correlation_id_var.reset(token)


def test_internal_headers_includes_secret_when_configured(monkeypatch):
    monkeypatch.setattr("services.http_client.settings.internal_secret", "s3cr3t-token")
    token = correlation_id_var.set("")
    try:
        set_correlation_id("req-xyz-999")
        headers = internal_headers()
        assert headers == {
            "X-Request-ID": "req-xyz-999",
            "X-Internal-Secret": "s3cr3t-token",
        }
    finally:
        correlation_id_var.reset(token)


def test_internal_headers_outside_request_context_defaults_empty_cid(monkeypatch):
    monkeypatch.setattr("services.http_client.settings.internal_secret", "")
    token = correlation_id_var.set("")
    try:
        headers = internal_headers()
        assert headers == {"X-Request-ID": ""}
    finally:
        correlation_id_var.reset(token)


def test_internal_headers_returns_fresh_dict_each_call(monkeypatch):
    monkeypatch.setattr("services.http_client.settings.internal_secret", "s3cr3t")
    token = correlation_id_var.set("cid-1")
    try:
        first = internal_headers()
        first["X-Custom"] = "mutated"
        second = internal_headers()
        assert "X-Custom" not in second
    finally:
        correlation_id_var.reset(token)


def test_client_is_never_shared_between_event_loops(monkeypatch):
    """asyncio.run() in a worker thread must not touch the main loop's sockets."""
    monkeypatch.setattr(hc, "_clients", {})

    async def _use():
        async with http_client(timeout=5.0) as client:
            return client

    async def _main():
        pooled = await _use()
        other = await asyncio.to_thread(lambda: asyncio.run(_use()))
        assert other is not pooled
        assert other.is_closed
        assert await _use() is pooled
        assert not pooled.is_closed
        return pooled

    first = asyncio.run(_main())
    # That loop is closed now, so its client must not be handed out again.
    assert asyncio.run(_use()) is not first


def test_pool_is_bounded_by_max_pooled_clients(monkeypatch):
    """Distinct timeout floats beyond the cap get private clients (#2276)."""
    monkeypatch.setattr(hc, "_clients", {})

    async def _fill():
        for i in range(hc._MAX_POOLED_CLIENTS + 5):
            async with http_client(timeout=float(i + 1)):
                pass
        assert len(hc._clients) == hc._MAX_POOLED_CLIENTS

    asyncio.run(_fill())


def test_pooled_client_replaced_when_closed(monkeypatch):
    """Closed entries are reaped before the cap, so a new profile still pools."""
    monkeypatch.setattr(hc, "_clients", {})

    async def _run():
        for i in range(hc._MAX_POOLED_CLIENTS):
            dead = httpx.AsyncClient(timeout=99.0)
            await dead.aclose()
            hc._clients[float(i + 1)] = (asyncio.get_running_loop(), dead)
        async with http_client(timeout=500.0) as client:
            pass
        assert hc._clients[500.0][1] is client
        assert len(hc._clients) == 1

    asyncio.run(_run())


def test_aclose_closes_client_whose_owner_loop_is_dead(monkeypatch):
    """A client pooled on a closed loop must still be closed, not dropped (#2276)."""
    dead_loop = asyncio.new_event_loop()
    dead_loop.close()
    client = httpx.AsyncClient(timeout=7.0)
    monkeypatch.setattr(hc, "_clients", {7.0: (dead_loop, client)})
    asyncio.run(aclose_http_clients())
    assert client.is_closed
    assert hc._clients == {}


def test_aclose_closes_client_on_its_own_live_loop(monkeypatch):
    """A client pooled on another running loop is closed there (#2276)."""
    other_loop = asyncio.new_event_loop()
    ready = threading.Event()

    def _run_loop():
        asyncio.set_event_loop(other_loop)
        ready.set()
        other_loop.run_forever()
        other_loop.close()

    worker = threading.Thread(target=_run_loop)
    worker.start()
    assert ready.wait(5)
    try:
        client = httpx.AsyncClient(timeout=8.0)
        monkeypatch.setattr(hc, "_clients", {8.0: (other_loop, client)})
        asyncio.run(aclose_http_clients())
        assert client.is_closed
        assert hc._clients == {}
    finally:
        other_loop.call_soon_threadsafe(other_loop.stop)
        worker.join(5)
