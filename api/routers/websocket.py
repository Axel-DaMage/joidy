"""
WebSocket endpoints for real-time updates.
"""

import asyncio
import concurrent.futures
import json
import logging
import threading
from collections.abc import Coroutine
from contextlib import suppress
from typing import Any

from config import settings
from database import get_db
from fastapi import APIRouter, Depends, WebSocket, WebSocketDisconnect
from services.auth_service import (
    _connection_host,
    _effective_auth_password,
    _enforce_active_user,
    _is_loopback,
    verify_token,
)
from services.exceptions import AuthenticationError, ForbiddenError
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

router = APIRouter(tags=["websocket"])

# Marker subprotocol the client offers alongside its JWT so the server can
# answer the handshake with a protocol both sides agreed on (#1285).
WS_AUTH_SUBPROTOCOL = "bearer"

# Main event loop, captured at startup so broadcast_* helpers can schedule
# coroutines from sync endpoints running in the threadpool (#992).
_main_loop: asyncio.AbstractEventLoop | None = None


def set_main_loop(loop: asyncio.AbstractEventLoop | None) -> None:
    """Record the app's running event loop for cross-thread broadcasts."""
    global _main_loop
    _main_loop = loop


# Strong references to in-flight broadcast sends (#2353). A bare create_task
# result can be garbage-collected before it completes, and an unawaited
# run_coroutine_threadsafe future drops its exception — tracking both keeps
# them alive until done callbacks release them and lets drain_broadcasts()
# cancel + await them during lifespan shutdown. The lock guards the sets
# because _schedule_broadcast() also runs on anyio threadpool threads.
_broadcast_tasks: set[asyncio.Task[None]] = set()
_broadcast_futures: set[concurrent.futures.Future[None]] = set()
_broadcast_lock = threading.Lock()


def _on_broadcast_task_done(task: asyncio.Task[None]) -> None:
    """Release the completed task's strong ref and surface its exception."""
    with _broadcast_lock:
        _broadcast_tasks.discard(task)
    try:
        exc = task.exception()
    except asyncio.CancelledError:
        return
    if exc is not None:
        logger.error("Broadcast task failed", exc_info=(type(exc), exc, exc.__traceback__))


def _on_broadcast_future_done(future: concurrent.futures.Future[None]) -> None:
    """Release the completed future's strong ref and surface its exception."""
    with _broadcast_lock:
        _broadcast_futures.discard(future)
    try:
        exc = future.exception()
    except concurrent.futures.CancelledError:
        return
    if exc is not None:
        logger.error("Broadcast task failed", exc_info=(type(exc), exc, exc.__traceback__))


def _schedule_broadcast(coro: Coroutine[Any, Any, None]) -> None:
    """Schedule a broadcast coroutine from sync or async contexts.

    Async endpoints get a normal create_task. Sync `def` endpoints run in the
    anyio threadpool with no running loop, so the coroutine is submitted to the
    main loop captured at startup via run_coroutine_threadsafe. Previously
    these calls silently no-op'd on RuntimeError.

    Both paths keep a strong reference to the scheduled work (#2353); the
    done callbacks drop it again once the send finishes and log any exception
    so failures are never silently dropped.
    """
    try:
        task = asyncio.get_running_loop().create_task(coro)
    except RuntimeError:
        task = None
    if task is not None:
        with _broadcast_lock:
            _broadcast_tasks.add(task)
        task.add_done_callback(_on_broadcast_task_done)
        return
    if _main_loop is not None and _main_loop.is_running():
        future = asyncio.run_coroutine_threadsafe(coro, _main_loop)
        with _broadcast_lock:
            _broadcast_futures.add(future)
        future.add_done_callback(_on_broadcast_future_done)
    else:
        coro.close()
        logger.warning("Broadcast dropped: no running event loop available")


async def drain_broadcasts(timeout: float = 5.0) -> None:
    """Cancel and await in-flight broadcast sends during shutdown (#2353).

    Called from the app lifespan teardown so a SIGTERM does not abandon a
    broadcast mid-``send_text``: the tracked tasks/futures are cancelled and
    awaited with a bound so a wedged send cannot stall shutdown either.
    """
    with _broadcast_lock:
        tasks = [t for t in _broadcast_tasks if not t.done()]
        futures = [f for f in _broadcast_futures if not f.done()]
    for task in tasks:
        task.cancel()
    for future in futures:
        future.cancel()
    waiters: list[asyncio.Future[None]] = [*tasks, *(asyncio.wrap_future(f) for f in futures)]
    if not waiters:
        return
    _, pending = await asyncio.wait(waiters, timeout=timeout)
    if pending:
        logger.warning(
            "Broadcast shutdown drain timed out with %d send(s) still in flight",
            len(pending),
        )


class ConnectionManager:
    """Manages active WebSocket connections."""

    # Seconds a single connection may take to flush a broadcast frame before
    # it is dropped. Sends are buffered writes, so a legit send takes
    # microseconds — a hung or dead peer must not stall the fan-out for
    # everyone else (#1525).
    _SEND_TIMEOUT = 10.0

    def __init__(self) -> None:
        self.active_connections: set[WebSocket] = set()
        # Connection → owning user id (#2591): user-scoped events
        # (note_created/updated, vault_synced) only reach the owner's
        # sockets; a missing entry is treated as the bootstrap owner.
        self._connection_users: dict[WebSocket, int] = {}

    async def connect(self, websocket: WebSocket, subprotocol: str | None = None, user_id: int = 1) -> None:
        await websocket.accept(subprotocol=subprotocol)
        self.active_connections.add(websocket)
        self._connection_users[websocket] = user_id
        logger.info(f"WebSocket connected. Active: {len(self.active_connections)}")

    def disconnect(self, websocket: WebSocket) -> None:
        self.active_connections.discard(websocket)
        self._connection_users.pop(websocket, None)
        logger.info(f"WebSocket disconnected. Active: {len(self.active_connections)}")

    async def broadcast(self, message: dict, user_id: int | None = None) -> None:
        """Broadcast a message to connected clients.

        ``user_id=None`` fans out to every connection (cross-user events:
        heartbeats, integration health, git status). ``user_id=N`` delivers
        only to that owner's sockets — the tenancy boundary for note-domain
        events (#2591).

        The payload is serialized to JSON once and the same text frame is
        pushed to every connection concurrently — previously ``send_json``
        re-encoded the dict per client and sequential awaits let one slow
        socket stall every send behind it (#1525). The ``json.dumps`` call
        mirrors Starlette's ``send_json`` (compact separators,
        ``ensure_ascii=False``) so the bytes on the wire are identical.
        """
        if not self.active_connections:
            return
        if user_id is None:
            targets = list(self.active_connections)
        else:
            targets = [c for c in self.active_connections if self._connection_users.get(c, 1) == user_id]
        if not targets:
            return
        payload = json.dumps(message, separators=(",", ":"), ensure_ascii=False)

        async def _send_one(connection: WebSocket) -> WebSocket | None:
            """Return the connection if its send failed or timed out."""
            try:
                await asyncio.wait_for(connection.send_text(payload), timeout=self._SEND_TIMEOUT)
            except Exception:
                return connection
            return None

        results = await asyncio.gather(*(_send_one(c) for c in targets))
        for ws in results:
            if ws is not None:
                self.disconnect(ws)


manager = ConnectionManager()

# Heartbeat/idle bounds on the receive loop (#2353). Every
# ``_HEARTBEAT_INTERVAL`` seconds without inbound traffic the server probes
# the socket with a heartbeat frame; a connection that produces no inbound
# frame for ``_IDLE_TIMEOUT`` seconds is presumed dead and closed.
_HEARTBEAT_INTERVAL = 30.0
_IDLE_TIMEOUT = 90.0


def _offered_subprotocols(websocket: WebSocket) -> list[str]:
    """Parse the client's ``Sec-WebSocket-Protocol`` offer into a list."""
    header = websocket.headers.get("sec-websocket-protocol", "")
    return [p.strip() for p in header.split(",") if p.strip()]


def _ws_user_id_from_subprotocols(websocket: WebSocket) -> int | None:
    """Return the user id from a verified access JWT offered via ``Sec-WebSocket-Protocol``.

    Browser WebSocket clients cannot set arbitrary headers, so the JWT is
    offered as a subprotocol next to the ``bearer`` marker —
    ``new WebSocket(url, ["bearer", token])``. This keeps credentials out of
    the request URL: query-string tokens end up in proxy access logs and
    browser history (#1285). The ``sub`` claim is returned so the handshake
    can re-check the ``users`` row (#2674).
    """
    for offered in _offered_subprotocols(websocket)[:4]:
        if offered == WS_AUTH_SUBPROTOCOL:
            continue
        payload = verify_token(offered)
        if payload:
            try:
                return int(payload.get("sub", 0)) or None
            except (TypeError, ValueError):
                return None
    return None


@router.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket, db: Session = Depends(get_db)) -> None:
    """Main WebSocket endpoint for real-time updates.

    Validates the JWT via the ``Sec-WebSocket-Protocol`` handshake header —
    ``?token=`` query credentials are not accepted (#1285) — and re-checks
    the resolved account's ``users`` row, so a deactivated or deleted account
    loses the realtime channel at the next handshake instead of at token
    expiry (#2674).
    In development without AUTH_PASSWORD, auth is bypassed for loopback
    clients only (#1282).
    """
    # Authenticate: verify the token offered via Sec-WebSocket-Protocol when
    # auth is configured. The dev-mode bypass (no AUTH_PASSWORD) applies to
    # loopback clients only (#1282): a peer on a non-loopback interface means
    # the dev server is exposed to the LAN and must present a valid token.
    auth_configured = bool(_effective_auth_password())
    if not auth_configured and settings.app_env == "production":
        await websocket.close(code=4001, reason="Authentication not configured")
        return

    if auth_configured or not _is_loopback(_connection_host(websocket)):
        user_id = _ws_user_id_from_subprotocols(websocket)
        if user_id is None:
            await websocket.close(code=4001, reason="Missing or invalid authentication token")
            return
    else:
        # Dev loopback bypass — the connection belongs to the bootstrap
        # owner, matching get_current_user's dev return of 1 (#2591).
        user_id = 1

    # The JWT signature says nothing about admin actions: enforce the users
    # row exactly like get_current_user (#2587). Both rejection paths reuse
    # the existing 4001 auth close so clients run their normal
    # refresh-and-reconnect flow; the reason string keeps the distinction
    # between a deleted account and a deactivated one (#2674).
    try:
        _enforce_active_user(db, user_id)
    except ForbiddenError:
        await websocket.close(code=4001, reason="Account disabled")
        return
    except AuthenticationError:
        await websocket.close(code=4001, reason="Missing or invalid authentication token")
        return

    # Answer with the ``bearer`` marker when the client offered it, so the
    # browser's subprotocol negotiation completes cleanly.
    subprotocol = WS_AUTH_SUBPROTOCOL if WS_AUTH_SUBPROTOCOL in _offered_subprotocols(websocket) else None
    await manager.connect(websocket, subprotocol=subprotocol, user_id=user_id)
    loop = asyncio.get_running_loop()
    last_rx = loop.time()
    try:
        while True:
            try:
                # Bounded wait (#2353): an unbounded receive_text() lets a
                # client that vanished without a TCP close (dead NAT,
                # suspended laptop) hold its manager slot until some future
                # broadcast happens to hit _SEND_TIMEOUT.
                data = await asyncio.wait_for(websocket.receive_text(), timeout=_HEARTBEAT_INTERVAL)
                last_rx = loop.time()
            except TimeoutError:
                if loop.time() - last_rx >= _IDLE_TIMEOUT:
                    logger.info("WebSocket idle timeout — closing connection")
                    break
                try:
                    # Heartbeat probe. The frame reuses the ``pong`` payload
                    # the frontend already ignores, so no client-side handler
                    # is required: a dead transport fails (or wedges) the
                    # write, which drops the connection right here.
                    await asyncio.wait_for(
                        websocket.send_json({"type": "pong"}),
                        timeout=manager._SEND_TIMEOUT,
                    )
                except Exception:
                    break
                continue
            try:
                message = json.loads(data)
                # Handle ping/pong or other client messages
                if message.get("type") == "ping":
                    await websocket.send_json({"type": "pong"})
            except json.JSONDecodeError:
                pass
    except WebSocketDisconnect:
        pass
    except Exception:
        logger.exception("WebSocket error")
    finally:
        manager.disconnect(websocket)
        with suppress(Exception):
            await websocket.close(code=1001)


async def notify_note_created(note_id: int, title: str, user_id: int = 1) -> None:
    """Broadcast note creation to the note owner's clients (#2591)."""
    await manager.broadcast(
        {
            "type": "note_created",
            "note_id": note_id,
            "title": title,
        },
        user_id=user_id,
    )


async def notify_note_updated(note_id: int, title: str, user_id: int = 1) -> None:
    """Broadcast note update to the note owner's clients (#2591)."""
    await manager.broadcast(
        {
            "type": "note_updated",
            "note_id": note_id,
            "title": title,
        },
        user_id=user_id,
    )


async def notify_xp_gained(xp: int, total_xp: int, level: int | None = None, user_id: int = 1) -> None:
    """Broadcast XP gain to the owner's clients (#2593)."""
    await manager.broadcast(
        {
            "type": "xp_gained",
            "xp": xp,
            "total_xp": total_xp,
            "level": level,
        },
        user_id=user_id,
    )


async def notify_streak_updated(streak: int, user_id: int = 1) -> None:
    """Broadcast streak update to the owner's clients (#2593)."""
    await manager.broadcast(
        {
            "type": "streak_updated",
            "streak": streak,
        },
        user_id=user_id,
    )


async def notify_goal_completed(goal_id: int, title: str, user_id: int = 1) -> None:
    """Broadcast goal completion to the owner's clients (#2738).

    Emitted by POST /goals/{id}/complete so connected devices (Android
    companion, web sessions) can surface a real-time notification. The
    companion maps it to a native notification deep-linking the Today tab;
    ``xp_gained`` still carries the XP side of the same event.
    """
    await manager.broadcast(
        {
            "type": "goal_completed",
            "goal_id": goal_id,
            "title": title,
        },
        user_id=user_id,
    )


async def notify_vault_synced(note_id: int, title: str, source_path: str | None = None, user_id: int = 1) -> None:
    """Broadcast a vault-synced note to the note owner's clients (#73, #2591).

    Sent when a note is created or updated from the vault so the
    frontend can distinguish vault syncs from manual edits.
    """
    await manager.broadcast(
        {
            "type": "vault_synced",
            "note_id": note_id,
            "title": title,
            "source_path": source_path,
        },
        user_id=user_id,
    )


async def notify_vault_sync_started(user_id: int = 1) -> None:
    """Broadcast that a vault sync cycle has started (#73).

    Scoped to the vault owner's connections like every other notes-domain
    event — sync activity must not leak across tenants (#2591).
    """
    await manager.broadcast({"type": "vault_sync_started"}, user_id=user_id)


async def notify_vault_sync_complete(total_synced: int = 0, user_id: int = 1) -> None:
    """Broadcast that a vault sync cycle has completed (#73).

    ``total_synced`` is a per-owner count — fanning it out unscoped would
    leak the owner's sync activity to other tenants (#2591).
    """
    await manager.broadcast(
        {
            "type": "vault_sync_complete",
            "total_synced": total_synced,
        },
        user_id=user_id,
    )


def broadcast_note_created(note_id: int, title: str, user_id: int = 1) -> None:
    """Synchronous trigger to broadcast note creation."""
    _schedule_broadcast(notify_note_created(note_id, title, user_id))


def broadcast_note_updated(note_id: int, title: str, user_id: int = 1) -> None:
    """Synchronous trigger to broadcast note update."""
    _schedule_broadcast(notify_note_updated(note_id, title, user_id))


def broadcast_xp_gained(xp: int, total_xp: int, level: int | None = None, user_id: int = 1) -> None:
    """Synchronous trigger to broadcast XP gain."""
    _schedule_broadcast(notify_xp_gained(xp, total_xp, level, user_id))


def broadcast_streak_updated(streak: int, user_id: int = 1) -> None:
    """Synchronous trigger to broadcast streak update."""
    _schedule_broadcast(notify_streak_updated(streak, user_id))


def broadcast_goal_completed(goal_id: int, title: str, user_id: int = 1) -> None:
    """Synchronous trigger to broadcast goal completion (#2738)."""
    _schedule_broadcast(notify_goal_completed(goal_id, title, user_id))


def broadcast_vault_synced(note_id: int, title: str, source_path: str | None = None, user_id: int = 1) -> None:
    """Synchronous trigger to broadcast a vault-synced note (#73)."""
    _schedule_broadcast(notify_vault_synced(note_id, title, source_path, user_id))


def broadcast_vault_sync_started(user_id: int = 1) -> None:
    """Synchronous trigger to broadcast vault sync start (#73)."""
    _schedule_broadcast(notify_vault_sync_started(user_id))


def broadcast_vault_sync_complete(total_synced: int = 0, user_id: int = 1) -> None:
    """Synchronous trigger to broadcast vault sync completion (#73)."""
    _schedule_broadcast(notify_vault_sync_complete(total_synced, user_id))


async def notify_vault_git_status(payload: dict) -> None:
    """Broadcast a vault git-sync state change to all clients (#768).

    Sent whenever the worker reports a sync transition (commit, push, pull,
    conflict opened/resolved) so the frontend can refresh git badges live.
    """
    await manager.broadcast({"type": "vault.git.status", **payload})


def broadcast_vault_git_status(payload: dict) -> None:
    """Synchronous trigger for the vault.git.status broadcast (#768)."""
    _schedule_broadcast(notify_vault_git_status(payload))


async def notify_git_conflict(payload: dict) -> None:
    """Broadcast a vault git merge/pull conflict notification (#772)."""
    await manager.broadcast({"type": "notify_git_conflict", **payload})


def broadcast_git_conflict(payload: dict) -> None:
    """Synchronous trigger for the notify_git_conflict broadcast (#772)."""
    _schedule_broadcast(notify_git_conflict(payload))


async def notify_integration_health(payload: dict) -> None:
    """Broadcast an integration connection-health transition (#2515).

    Emitted by the periodic health sweep: ``event`` is ``degraded`` (a
    grant/token died — frontend toasts once), ``recovered`` (episode ended —
    frontend clears its indicator) or ``changed`` (silent state move).
    """
    await manager.broadcast({"type": "integration_health", **payload})


def broadcast_integration_health(payload: dict) -> None:
    """Synchronous trigger for the integration_health broadcast (#2515)."""
    _schedule_broadcast(notify_integration_health(payload))
