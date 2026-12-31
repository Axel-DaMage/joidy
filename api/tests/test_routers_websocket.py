"""Tests for the /ws WebSocket endpoint and ConnectionManager (#13).

Covers:
- WebSocket connection in development mode (auth bypassed).
- WebSocket connection with a valid JWT token when auth is configured.
- WebSocket rejection when no token is provided and auth is configured.
- Ping/pong message handling.
- ConnectionManager.broadcast delivering messages to connected clients.
"""

import asyncio
import json
import logging
import threading
import time
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from config import settings
from fastapi.testclient import TestClient
from main import app
from routers.websocket import ConnectionManager
from services.auth_service import create_access_token
from starlette.websockets import WebSocketDisconnect

# --- Connection (dev mode, auth bypassed) ------------------------------------
#
# The shared ``client`` fixture presents a loopback peer (127.0.0.1) — the
# #1282 dev bypass is loopback-only, so these tests still exercise it.


def test_ws_connect_dev_mode(client: TestClient, monkeypatch):
    """In development without AUTH_PASSWORD, the /ws endpoint accepts connections."""
    monkeypatch.setattr(settings, "auth_password", "")
    monkeypatch.setattr(settings, "app_env", "development")

    with client.websocket_connect("/ws") as websocket:
        websocket.send_text(json.dumps({"type": "ping"}))
        data = websocket.receive_json()
        assert data == {"type": "pong"}


def test_ws_connect_desktop_mode(client: TestClient, monkeypatch):
    """APP_ENV=desktop (#2315): the bundled app's frontend has no
    AUTH_PASSWORD by design — the loopback bypass must stay, exactly like
    development. (It must NOT fail closed like production.)"""
    monkeypatch.setattr(settings, "auth_password", "")
    monkeypatch.setattr(settings, "app_env", "desktop")

    with client.websocket_connect("/ws") as websocket:
        websocket.send_text(json.dumps({"type": "ping"}))
        data = websocket.receive_json()
        assert data == {"type": "pong"}


def test_ws_ping_pong(client: TestClient, monkeypatch):
    monkeypatch.setattr(settings, "auth_password", "")
    monkeypatch.setattr(settings, "app_env", "development")

    with client.websocket_connect("/ws") as websocket:
        websocket.send_text(json.dumps({"type": "ping"}))
        assert websocket.receive_json() == {"type": "pong"}


def test_ws_ignores_non_json(client: TestClient, monkeypatch):
    """Malformed (non-JSON) messages are silently ignored, not crashing the socket."""
    monkeypatch.setattr(settings, "auth_password", "")
    monkeypatch.setattr(settings, "app_env", "development")

    with client.websocket_connect("/ws") as websocket:
        websocket.send_text("not-json-at-all")
        # A subsequent valid ping should still work.
        websocket.send_text(json.dumps({"type": "ping"}))
        assert websocket.receive_json() == {"type": "pong"}


# --- Authentication ----------------------------------------------------------


def test_ws_rejected_without_token(client: TestClient, monkeypatch):
    """When AUTH_PASSWORD is set, connecting without a token is rejected (4001)."""
    monkeypatch.setattr(settings, "auth_password", "test-secret")
    monkeypatch.setattr(settings, "app_env", "development")

    with pytest.raises(WebSocketDisconnect) as exc_info:
        with client.websocket_connect("/ws"):
            pass

    assert exc_info.value.code == 4001


def test_ws_rejected_with_invalid_token(client: TestClient, monkeypatch):
    """An invalid token offered via Sec-WebSocket-Protocol is rejected (4001)."""
    monkeypatch.setattr(settings, "auth_password", "test-secret")
    monkeypatch.setattr(settings, "secret_key", "test-secret-key")
    monkeypatch.setattr(settings, "app_env", "development")

    with pytest.raises(WebSocketDisconnect) as exc_info:
        with client.websocket_connect("/ws", subprotocols=["bearer", "invalid-token"]):
            pass

    assert exc_info.value.code == 4001


def test_ws_connect_with_valid_token(client: TestClient, monkeypatch):
    """A valid JWT offered via Sec-WebSocket-Protocol connects; ping/pong works."""
    monkeypatch.setattr(settings, "auth_password", "test-secret")
    monkeypatch.setattr(settings, "secret_key", "test-secret-key-32bytes-long-aaaa")
    monkeypatch.setattr(settings, "app_env", "development")

    token = create_access_token(user_id=1)
    with client.websocket_connect("/ws", subprotocols=["bearer", token]) as websocket:
        websocket.send_text(json.dumps({"type": "ping"}))
        assert websocket.receive_json() == {"type": "pong"}


def test_ws_query_param_token_no_longer_authenticates(client: TestClient, monkeypatch):
    """A *valid* JWT in ?token= must NOT authenticate (#1285).

    Query-string credentials leak into proxy access logs and browser history;
    the only accepted transport is the Sec-WebSocket-Protocol handshake header.
    """
    monkeypatch.setattr(settings, "auth_password", "test-secret")
    monkeypatch.setattr(settings, "secret_key", "test-secret-key-32bytes-long-aaaa")
    monkeypatch.setattr(settings, "app_env", "development")

    token = create_access_token(user_id=1)
    with pytest.raises(WebSocketDisconnect) as exc_info:
        with client.websocket_connect(f"/ws?token={token}"):
            pass

    assert exc_info.value.code == 4001


def test_ws_rejects_refresh_token(client: TestClient, monkeypatch):
    """A refresh token (typ=refresh) cannot open a WS connection (#1285)."""
    from services.auth_service import create_refresh_token

    monkeypatch.setattr(settings, "auth_password", "test-secret")
    monkeypatch.setattr(settings, "secret_key", "test-secret-key-32bytes-long-aaaa")
    monkeypatch.setattr(settings, "app_env", "development")

    refresh = create_refresh_token(user_id=1)
    with pytest.raises(WebSocketDisconnect) as exc_info:
        with client.websocket_connect("/ws", subprotocols=["bearer", refresh]):
            pass

    assert exc_info.value.code == 4001


def test_ws_token_only_subprotocol_authenticates(client: TestClient, monkeypatch):
    """Offering the JWT alone (without the 'bearer' marker) still works —
    the server simply answers with no negotiated subprotocol."""
    monkeypatch.setattr(settings, "auth_password", "test-secret")
    monkeypatch.setattr(settings, "secret_key", "test-secret-key-32bytes-long-aaaa")
    monkeypatch.setattr(settings, "app_env", "development")

    token = create_access_token(user_id=1)
    with client.websocket_connect("/ws", subprotocols=[token]) as websocket:
        websocket.send_text(json.dumps({"type": "ping"}))
        assert websocket.receive_json() == {"type": "pong"}


# --- Non-loopback dev bypass restrictions (#1282) -----------------------------


def test_ws_rejected_non_loopback_dev_mode(monkeypatch):
    """#1282: dev bypass is loopback-only — a LAN peer without token → 4001."""
    monkeypatch.setattr(settings, "auth_password", "")
    monkeypatch.setattr(settings, "app_env", "development")

    remote = TestClient(app, client=("203.0.113.9", 4321))
    with pytest.raises(WebSocketDisconnect) as exc_info:
        with remote.websocket_connect("/ws"):
            pass

    assert exc_info.value.code == 4001


def test_ws_non_loopback_dev_accepts_valid_token(monkeypatch):
    """A non-loopback peer is treated like an authenticated deployment:
    a valid Bearer token still connects (#1282)."""
    monkeypatch.setattr(settings, "auth_password", "")
    monkeypatch.setattr(settings, "secret_key", "test-secret-key-32bytes-long-aaaa")
    monkeypatch.setattr(settings, "app_env", "development")

    token = create_access_token(user_id=1)
    remote = TestClient(app, client=("203.0.113.9", 4321))
    with remote.websocket_connect("/ws", subprotocols=["bearer", token]) as websocket:
        websocket.send_text(json.dumps({"type": "ping"}))
        assert websocket.receive_json() == {"type": "pong"}


# --- Deactivated / deleted account enforcement (#2674) ------------------------
#
# The JWT signature alone says nothing about admin actions: the /ws handshake
# re-checks the resolved account's users row, exactly like get_current_user.
# A deactivated account closes with the existing 4001 auth code (reason
# "Account disabled"); a deleted one (missing row on a seeded table) with the
# generic auth failure. An empty users table preserves the legacy
# single-user mode — covered by test_ws_connect_with_valid_token above.


def _seed_ws_user(db_session, *, username: str, is_active: bool = True, user_id: int | None = None):
    """Insert a ``users`` row (id optional) and return it."""
    from models.user import User, UserRole

    user = User(
        **({"id": user_id} if user_id is not None else {}),
        username=username,
        password_hash="",
        role=UserRole.EDITOR,
        is_active=is_active,
    )
    db_session.add(user)
    db_session.commit()
    return user


def test_ws_rejects_deactivated_user(client: TestClient, db_session, monkeypatch):
    """#2674: a deactivated account's still-valid JWT must not keep /ws access."""
    monkeypatch.setattr(settings, "auth_password", "test-secret")
    monkeypatch.setattr(settings, "secret_key", "test-secret-key-32bytes-long-aaaa")
    monkeypatch.setattr(settings, "app_env", "development")

    user = _seed_ws_user(db_session, username="ws-inactive", is_active=False)
    token = create_access_token(user_id=user.id, username=user.username, role=user.role.value)

    with pytest.raises(WebSocketDisconnect) as exc_info:
        with client.websocket_connect("/ws", subprotocols=["bearer", token]):
            pass

    assert exc_info.value.code == 4001
    assert exc_info.value.reason == "Account disabled"


def test_ws_rejects_deleted_user(client: TestClient, db_session, monkeypatch):
    """#2674: a token for a deleted account (missing row on a seeded users
    table) is closed 4001 like any other auth failure."""
    monkeypatch.setattr(settings, "auth_password", "test-secret")
    monkeypatch.setattr(settings, "secret_key", "test-secret-key-32bytes-long-aaaa")
    monkeypatch.setattr(settings, "app_env", "development")

    user = _seed_ws_user(db_session, username="ws-ghost")
    # A second row keeps the users table non-empty so the missing row is
    # unambiguously a deletion, not the legacy unseeded mode.
    _seed_ws_user(db_session, username="ws-survivor")
    token = create_access_token(user_id=user.id, username=user.username, role=user.role.value)

    db_session.delete(user)
    db_session.commit()

    with pytest.raises(WebSocketDisconnect) as exc_info:
        with client.websocket_connect("/ws", subprotocols=["bearer", token]):
            pass

    assert exc_info.value.code == 4001


def test_ws_connects_active_seeded_user(client: TestClient, db_session, monkeypatch):
    """A seeded, still-active account keeps connecting — the check passes
    through to the normal handshake."""
    monkeypatch.setattr(settings, "auth_password", "test-secret")
    monkeypatch.setattr(settings, "secret_key", "test-secret-key-32bytes-long-aaaa")
    monkeypatch.setattr(settings, "app_env", "development")

    user = _seed_ws_user(db_session, username="ws-active")
    token = create_access_token(user_id=user.id, username=user.username, role=user.role.value)

    with client.websocket_connect("/ws", subprotocols=["bearer", token]) as websocket:
        websocket.send_text(json.dumps({"type": "ping"}))
        assert websocket.receive_json() == {"type": "pong"}


def test_ws_dev_bypass_rejects_deactivated_bootstrap_user(client: TestClient, db_session, monkeypatch):
    """The loopback dev bypass resolves user 1 — a seeded, deactivated
    bootstrap row is still rejected, mirroring get_current_user (#2674)."""
    monkeypatch.setattr(settings, "auth_password", "")
    monkeypatch.setattr(settings, "app_env", "development")

    _seed_ws_user(db_session, user_id=1, username="bootstrap", is_active=False)

    with pytest.raises(WebSocketDisconnect) as exc_info:
        with client.websocket_connect("/ws"):
            pass

    assert exc_info.value.code == 4001
    assert exc_info.value.reason == "Account disabled"


# --- ConnectionManager.broadcast ---------------------------------------------


def test_manager_broadcast_delivers_to_all():
    """broadcast() sends the message to every active connection.

    The payload is serialized once with the same encoding Starlette's
    ``send_json`` uses, so the text frame on the wire is byte-identical to
    before (#1525).
    """

    async def _run():
        manager = ConnectionManager()
        ws_a = MagicMock()
        ws_a.send_text = AsyncMock()
        ws_b = MagicMock()
        ws_b.send_text = AsyncMock()
        manager.active_connections = {ws_a, ws_b}

        await manager.broadcast({"type": "note_created", "note_id": 1, "title": "Hi"})

        payload = json.dumps(
            {"type": "note_created", "note_id": 1, "title": "Hi"},
            separators=(",", ":"),
            ensure_ascii=False,
        )
        ws_a.send_text.assert_awaited_once_with(payload)
        ws_b.send_text.assert_awaited_once_with(payload)

    asyncio.run(_run())


def test_manager_broadcast_serializes_once():
    """json.dumps runs a single time per broadcast regardless of connection
    count, and every client receives the same payload (#1525)."""

    async def _run():
        manager = ConnectionManager()
        conns = []
        for _ in range(5):
            ws = MagicMock()
            ws.send_text = AsyncMock()
            conns.append(ws)
        manager.active_connections = set(conns)

        message = {"type": "xp_gained", "xp": 10, "total_xp": 250}
        real_dumps = json.dumps
        calls = []

        def counting_dumps(*args, **kwargs):
            calls.append(1)
            return real_dumps(*args, **kwargs)

        with patch("routers.websocket.json.dumps", side_effect=counting_dumps):
            await manager.broadcast(message)

        assert len(calls) == 1
        expected = real_dumps(message, separators=(",", ":"), ensure_ascii=False)
        for ws in conns:
            ws.send_text.assert_awaited_once_with(expected)

    asyncio.run(_run())


def test_manager_broadcast_sends_concurrently():
    """Slow sends overlap instead of summing — two 0.2s sends finish in ~0.2s
    total, not 0.4s (#1525)."""

    async def _run():
        manager = ConnectionManager()
        conns = []
        for _ in range(2):
            ws = MagicMock()

            async def _slow_send(_payload):
                await asyncio.sleep(0.2)

            ws.send_text = _slow_send
            conns.append(ws)
        manager.active_connections = set(conns)

        start = time.monotonic()
        await manager.broadcast({"type": "test"})
        elapsed = time.monotonic() - start

        assert elapsed < 0.35  # sequential sends would take >= 0.4s

    asyncio.run(_run())


def test_manager_broadcast_times_out_hung_connection():
    """A connection whose send never flushes is dropped after _SEND_TIMEOUT
    instead of stalling the whole broadcast (#1525)."""

    async def _run():
        manager = ConnectionManager()
        manager._SEND_TIMEOUT = 0.05
        good_ws = MagicMock()
        good_ws.send_text = AsyncMock()
        hung_ws = MagicMock()

        async def _hang(_payload):
            await asyncio.sleep(60)

        hung_ws.send_text = _hang
        manager.active_connections = {good_ws, hung_ws}

        await manager.broadcast({"type": "test"})

        assert good_ws in manager.active_connections
        assert hung_ws not in manager.active_connections

    asyncio.run(_run())


def test_manager_broadcast_no_connections_is_noop():
    """broadcast() with no active connections does nothing."""

    async def _run():
        manager = ConnectionManager()
        await manager.broadcast({"type": "test"})  # must not raise

    asyncio.run(_run())


def test_manager_broadcast_removes_failed_connections():
    """A connection that raises on send is removed from the active set."""

    async def _run():
        manager = ConnectionManager()
        good_ws = MagicMock()
        good_ws.send_text = AsyncMock()
        bad_ws = MagicMock()
        bad_ws.send_text = AsyncMock(side_effect=RuntimeError("disconnected"))
        manager.active_connections = {good_ws, bad_ws}

        await manager.broadcast({"type": "test"})

        assert good_ws in manager.active_connections
        assert bad_ws not in manager.active_connections

    asyncio.run(_run())


def test_manager_connect_and_disconnect():
    """connect() adds and accept()s; disconnect() removes from the active set."""

    async def _run():
        manager = ConnectionManager()
        ws = MagicMock()
        ws.accept = AsyncMock()

        await manager.connect(ws)
        assert ws in manager.active_connections
        ws.accept.assert_awaited_once()

        manager.disconnect(ws)
        assert ws not in manager.active_connections

    asyncio.run(_run())


# --- _schedule_broadcast (#992) ----------------------------------------------


def test_schedule_broadcast_inside_running_loop():
    """Called from async context, the coroutine is scheduled directly."""
    from routers import websocket

    ran = []

    async def _run():
        async def notify():
            ran.append(True)

        websocket._schedule_broadcast(notify())
        await asyncio.sleep(0)
        assert ran

    asyncio.run(_run())


def test_schedule_broadcast_from_thread_reaches_main_loop():
    """Called from a thread with no loop (sync endpoint), the coroutine still
    runs on the captured main loop — previously it was silently dropped."""

    from routers import websocket

    ran = []

    async def _main():
        websocket.set_main_loop(asyncio.get_running_loop())

        async def notify():
            ran.append(True)

        worker = threading.Thread(target=websocket._schedule_broadcast, args=(notify(),))
        worker.start()
        worker.join()

        for _ in range(100):
            if ran:
                break
            await asyncio.sleep(0.01)
        assert ran

    try:
        asyncio.run(_main())
    finally:
        websocket.set_main_loop(None)


def test_schedule_broadcast_without_any_loop_warns(caplog):
    """No running loop and no captured loop: coroutine closed, warning logged."""

    from routers import websocket

    websocket.set_main_loop(None)

    async def notify():
        pass

    with caplog.at_level(logging.WARNING, logger="routers.websocket"):
        websocket._schedule_broadcast(notify())

    assert "Broadcast dropped" in caplog.text


# --- Broadcast task lifecycle (#2353) ----------------------------------------


def test_schedule_broadcast_keeps_strong_ref_until_done():
    """An in-flight broadcast task is strongly referenced so it cannot be
    garbage-collected mid-send (#2353)."""

    from routers import websocket

    async def _run():
        started = asyncio.Event()
        release = asyncio.Event()

        async def notify():
            started.set()
            await release.wait()

        websocket._schedule_broadcast(notify())
        await started.wait()
        assert len(websocket._broadcast_tasks) == 1

        release.set()
        for _ in range(100):
            if not websocket._broadcast_tasks:
                break
            await asyncio.sleep(0.01)
        assert not websocket._broadcast_tasks

    asyncio.run(_run())


def test_schedule_broadcast_logs_task_exception(caplog):
    """A broadcast task that raises gets its exception retrieved and logged —
    never silently dropped (#2353)."""

    from routers import websocket

    async def _run():
        async def notify():
            raise RuntimeError("boom")

        websocket._schedule_broadcast(notify())
        for _ in range(100):
            if not websocket._broadcast_tasks:
                break
            await asyncio.sleep(0.01)
        assert not websocket._broadcast_tasks

    with caplog.at_level(logging.ERROR, logger="routers.websocket"):
        asyncio.run(_run())

    assert "Broadcast task failed" in caplog.text
    assert "boom" in caplog.text


def test_schedule_broadcast_cancelled_task_logs_nothing(caplog):
    """Cancellation during the drain is normal shutdown, not an error."""

    from routers import websocket

    async def _run():
        started = asyncio.Event()

        async def notify():
            started.set()
            await asyncio.sleep(60)

        websocket._schedule_broadcast(notify())
        await started.wait()
        for task in list(websocket._broadcast_tasks):
            task.cancel()
        for _ in range(100):
            if not websocket._broadcast_tasks:
                break
            await asyncio.sleep(0.01)
        assert not websocket._broadcast_tasks

    with caplog.at_level(logging.ERROR, logger="routers.websocket"):
        asyncio.run(_run())

    assert "Broadcast task failed" not in caplog.text


def test_schedule_broadcast_threadsafe_future_tracked(caplog):
    """The run_coroutine_threadsafe path keeps its Future strongly referenced
    and logs its exception (#2353)."""

    from routers import websocket

    ran = []

    async def _main():
        websocket.set_main_loop(asyncio.get_running_loop())

        async def notify():
            ran.append(True)
            await asyncio.sleep(0.2)
            raise RuntimeError("thread-boom")

        worker = threading.Thread(target=websocket._schedule_broadcast, args=(notify(),))
        worker.start()
        worker.join()

        # The future is strongly referenced while the send is in flight.
        assert websocket._broadcast_futures

        for _ in range(100):
            if not websocket._broadcast_futures:
                break
            await asyncio.sleep(0.01)
        assert not websocket._broadcast_futures
        assert ran

    try:
        with caplog.at_level(logging.ERROR, logger="routers.websocket"):
            asyncio.run(_main())
    finally:
        websocket.set_main_loop(None)

    assert "Broadcast task failed" in caplog.text
    assert "thread-boom" in caplog.text


def test_drain_broadcasts_cancels_and_awaits_tasks():
    """drain_broadcasts() cancels every in-flight send and awaits their
    completion — the lifespan-shutdown drain (#2353)."""

    from routers import websocket

    async def _run():
        started = asyncio.Event()

        async def notify():
            started.set()
            await asyncio.sleep(60)

        websocket._schedule_broadcast(notify())
        await started.wait()
        pending = set(websocket._broadcast_tasks)
        assert pending

        await websocket.drain_broadcasts(timeout=1.0)

        assert all(t.done() for t in pending)
        assert all(t.cancelled() for t in pending)
        # Done callbacks release the strong refs on the next loop tick.
        for _ in range(100):
            if not websocket._broadcast_tasks:
                break
            await asyncio.sleep(0.01)
        assert not websocket._broadcast_tasks

    asyncio.run(_run())


def test_drain_broadcasts_cancels_threadsafe_futures():
    """Futures submitted from the threadpool are cancelled too — the cancel
    propagates to the wrapped task via _chain_future (#2353)."""

    from routers import websocket

    async def _main():
        websocket.set_main_loop(asyncio.get_running_loop())

        async def notify():
            await asyncio.sleep(60)

        worker = threading.Thread(target=websocket._schedule_broadcast, args=(notify(),))
        worker.start()
        worker.join()
        pending = set(websocket._broadcast_futures)
        assert pending

        await websocket.drain_broadcasts(timeout=1.0)

        assert all(f.done() for f in pending)
        for _ in range(100):
            if not websocket._broadcast_futures:
                break
            await asyncio.sleep(0.01)
        assert not websocket._broadcast_futures

    try:
        asyncio.run(_main())
    finally:
        websocket.set_main_loop(None)


def test_drain_broadcasts_empty_is_noop():
    """Draining with nothing in flight returns immediately."""

    from routers import websocket

    async def _run():
        await websocket.drain_broadcasts(timeout=0.05)

    asyncio.run(_run())


# --- Idle/heartbeat timeout on the receive loop (#2353) -----------------------


def test_ws_idle_timeout_disconnects_silent_client(client: TestClient, monkeypatch):
    """A client that never sends a frame is closed within the bounded idle
    window — it no longer waits for the next broadcast to be reaped (#2353)."""
    from routers import websocket as ws_module

    monkeypatch.setattr(settings, "auth_password", "")
    monkeypatch.setattr(settings, "app_env", "development")
    monkeypatch.setattr(ws_module, "_HEARTBEAT_INTERVAL", 0.05)
    monkeypatch.setattr(ws_module, "_IDLE_TIMEOUT", 0.2)

    with client.websocket_connect("/ws") as websocket:
        got_heartbeat = False
        # Heartbeat pongs arrive first; the server close then surfaces as a
        # WebSocketDisconnect inside the bounded idle window.
        with pytest.raises(WebSocketDisconnect):
            for _ in range(50):
                if websocket.receive_json() == {"type": "pong"}:
                    got_heartbeat = True
        assert got_heartbeat


def test_ws_active_client_survives_past_idle_window(client: TestClient, monkeypatch):
    """Inbound traffic resets the idle window: a client exchanging pings stays
    connected well beyond _IDLE_TIMEOUT (#2353)."""
    from routers import websocket as ws_module

    monkeypatch.setattr(settings, "auth_password", "")
    monkeypatch.setattr(settings, "app_env", "development")
    monkeypatch.setattr(ws_module, "_HEARTBEAT_INTERVAL", 0.05)
    monkeypatch.setattr(ws_module, "_IDLE_TIMEOUT", 0.2)

    with client.websocket_connect("/ws") as websocket:
        # Five ping rounds spaced over ~0.5s — comfortably past the 0.2s idle
        # window, yet the connection must stay up because traffic keeps
        # arriving. Heartbeat pongs may interleave; every frame is a pong.
        deadline = time.monotonic() + 0.5
        while time.monotonic() < deadline:
            websocket.send_text(json.dumps({"type": "ping"}))
            assert websocket.receive_json() == {"type": "pong"}
            time.sleep(0.05)
