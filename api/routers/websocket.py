"""
WebSocket endpoints for real-time updates.
"""

import asyncio
import json
import logging
from typing import Any

from config import settings
from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from services.auth_service import _connection_host, _effective_auth_password, _is_loopback, verify_token

logger = logging.getLogger(__name__)

router = APIRouter(tags=["websocket"])

# Marker subprotocol the client offers alongside its JWT so the server can
# answer the handshake with a protocol both sides agreed on (#1285).
WS_AUTH_SUBPROTOCOL = "bearer"

# Main event loop, captured at startup so broadcast_* helpers can schedule
# coroutines from sync endpoints running in the threadpool (#992).
_main_loop: asyncio.AbstractEventLoop | None = None


def set_main_loop(loop: asyncio.AbstractEventLoop) -> None:
    """Record the app's running event loop for cross-thread broadcasts."""
    global _main_loop
    _main_loop = loop


def _schedule_broadcast(coro: Any) -> None:
    """Schedule a broadcast coroutine from sync or async contexts.

    Async endpoints get a normal create_task. Sync `def` endpoints run in the
    anyio threadpool with no running loop, so the coroutine is submitted to the
    main loop captured at startup via run_coroutine_threadsafe. Previously
    these calls silently no-op'd on RuntimeError.
    """
    try:
        asyncio.get_running_loop().create_task(coro)
        return
    except RuntimeError:
        pass
    if _main_loop is not None and _main_loop.is_running():
        asyncio.run_coroutine_threadsafe(coro, _main_loop)
    else:
        coro.close()
        logger.warning("Broadcast dropped: no running event loop available")


class ConnectionManager:
    """Manages active WebSocket connections."""

    # Seconds a single connection may take to flush a broadcast frame before
    # it is dropped. Sends are buffered writes, so a legit send takes
    # microseconds — a hung or dead peer must not stall the fan-out for
    # everyone else (#1525).
    _SEND_TIMEOUT = 10.0

    def __init__(self) -> None:
        self.active_connections: set[WebSocket] = set()

    async def connect(self, websocket: WebSocket, subprotocol: str | None = None) -> None:
        await websocket.accept(subprotocol=subprotocol)
        self.active_connections.add(websocket)
        logger.info(f"WebSocket connected. Active: {len(self.active_connections)}")

    def disconnect(self, websocket: WebSocket) -> None:
        self.active_connections.discard(websocket)
        logger.info(f"WebSocket disconnected. Active: {len(self.active_connections)}")

    async def broadcast(self, message: dict) -> None:
        """Broadcast a message to all connected clients.

        The payload is serialized to JSON once and the same text frame is
        pushed to every connection concurrently — previously ``send_json``
        re-encoded the dict per client and sequential awaits let one slow
        socket stall every send behind it (#1525). The ``json.dumps`` call
        mirrors Starlette's ``send_json`` (compact separators,
        ``ensure_ascii=False``) so the bytes on the wire are identical.
        """
        if not self.active_connections:
            return
        payload = json.dumps(message, separators=(",", ":"), ensure_ascii=False)

        async def _send_one(connection: WebSocket) -> WebSocket | None:
            """Return the connection if its send failed or timed out."""
            try:
                await asyncio.wait_for(connection.send_text(payload), timeout=self._SEND_TIMEOUT)
            except Exception:
                return connection
            return None

        results = await asyncio.gather(*(_send_one(c) for c in self.active_connections))
        for ws in results:
            if ws is not None:
                self.disconnect(ws)


manager = ConnectionManager()


def _offered_subprotocols(websocket: WebSocket) -> list[str]:
    """Parse the client's ``Sec-WebSocket-Protocol`` offer into a list."""
    header = websocket.headers.get("sec-websocket-protocol", "")
    return [p.strip() for p in header.split(",") if p.strip()]


def _ws_token_from_subprotocols(websocket: WebSocket) -> str | None:
    """Return a verified access JWT offered via ``Sec-WebSocket-Protocol``.

    Browser WebSocket clients cannot set arbitrary headers, so the JWT is
    offered as a subprotocol next to the ``bearer`` marker —
    ``new WebSocket(url, ["bearer", token])``. This keeps credentials out of
    the request URL: query-string tokens end up in proxy access logs and
    browser history (#1285).
    """
    for offered in _offered_subprotocols(websocket)[:4]:
        if offered == WS_AUTH_SUBPROTOCOL:
            continue
        if verify_token(offered):
            return offered
    return None


@router.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket) -> None:
    """Main WebSocket endpoint for real-time updates.

    Validates the JWT via the ``Sec-WebSocket-Protocol`` handshake header —
    ``?token=`` query credentials are not accepted (#1285).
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
        if not _ws_token_from_subprotocols(websocket):
            await websocket.close(code=4001, reason="Missing or invalid authentication token")
            return

    # Answer with the ``bearer`` marker when the client offered it, so the
    # browser's subprotocol negotiation completes cleanly.
    subprotocol = WS_AUTH_SUBPROTOCOL if WS_AUTH_SUBPROTOCOL in _offered_subprotocols(websocket) else None
    await manager.connect(websocket, subprotocol=subprotocol)
    try:
        while True:
            # Keep connection alive, handle incoming messages
            data = await websocket.receive_text()
            try:
                message = json.loads(data)
                # Handle ping/pong or other client messages
                if message.get("type") == "ping":
                    await websocket.send_json({"type": "pong"})
            except json.JSONDecodeError:
                pass
    except WebSocketDisconnect:
        manager.disconnect(websocket)
    except Exception:
        logger.exception("WebSocket error")
        manager.disconnect(websocket)


async def notify_note_created(note_id: int, title: str) -> None:
    """Broadcast note creation to all clients."""
    await manager.broadcast(
        {
            "type": "note_created",
            "note_id": note_id,
            "title": title,
        }
    )


async def notify_note_updated(note_id: int, title: str) -> None:
    """Broadcast note update to all clients."""
    await manager.broadcast(
        {
            "type": "note_updated",
            "note_id": note_id,
            "title": title,
        }
    )


async def notify_xp_gained(xp: int, total_xp: int, level: int | None = None) -> None:
    """Broadcast XP gain to all clients."""
    await manager.broadcast(
        {
            "type": "xp_gained",
            "xp": xp,
            "total_xp": total_xp,
            "level": level,
        }
    )


async def notify_streak_updated(streak: int) -> None:
    """Broadcast streak update to all clients."""
    await manager.broadcast(
        {
            "type": "streak_updated",
            "streak": streak,
        }
    )


async def notify_vault_synced(note_id: int, title: str, source_path: str | None = None) -> None:
    """Broadcast a vault-synced note to all clients (#73).

    Sent when a note is created or updated from the Obsidian vault so the
    frontend can distinguish vault syncs from manual edits.
    """
    await manager.broadcast(
        {
            "type": "vault_synced",
            "note_id": note_id,
            "title": title,
            "source_path": source_path,
        }
    )


async def notify_vault_sync_started() -> None:
    """Broadcast that a vault sync cycle has started (#73)."""
    await manager.broadcast({"type": "vault_sync_started"})


async def notify_vault_sync_complete(total_synced: int = 0) -> None:
    """Broadcast that a vault sync cycle has completed (#73)."""
    await manager.broadcast(
        {
            "type": "vault_sync_complete",
            "total_synced": total_synced,
        }
    )


def broadcast_note_created(note_id: int, title: str) -> None:
    """Synchronous trigger to broadcast note creation."""
    _schedule_broadcast(notify_note_created(note_id, title))


def broadcast_note_updated(note_id: int, title: str) -> None:
    """Synchronous trigger to broadcast note update."""
    _schedule_broadcast(notify_note_updated(note_id, title))


def broadcast_xp_gained(xp: int, total_xp: int, level: int | None = None) -> None:
    """Synchronous trigger to broadcast XP gain."""
    _schedule_broadcast(notify_xp_gained(xp, total_xp, level))


def broadcast_streak_updated(streak: int) -> None:
    """Synchronous trigger to broadcast streak update."""
    _schedule_broadcast(notify_streak_updated(streak))


def broadcast_vault_synced(note_id: int, title: str, source_path: str | None = None) -> None:
    """Synchronous trigger to broadcast a vault-synced note (#73)."""
    _schedule_broadcast(notify_vault_synced(note_id, title, source_path))


def broadcast_vault_sync_started() -> None:
    """Synchronous trigger to broadcast vault sync start (#73)."""
    _schedule_broadcast(notify_vault_sync_started())


def broadcast_vault_sync_complete(total_synced: int = 0) -> None:
    """Synchronous trigger to broadcast vault sync completion (#73)."""
    _schedule_broadcast(notify_vault_sync_complete(total_synced))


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
