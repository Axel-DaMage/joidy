# SPDX-FileCopyrightText: 2026 Axel-DaMage
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Share-tunnel endpoints (#2572, #2641): internal URL registration for the
cloudflared supervisor, an operator-facing status endpoint and the runtime
on/off toggle.
"""

from __future__ import annotations

import secrets
from typing import Any

from config import settings
from database import get_db
from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from pydantic import BaseModel, Field
from services.auth_service import _connection_host, _is_loopback, verify_internal_token
from services.collab_service import effective_internal_secret
from services.share_tunnel import (
    register_tunnel_url,
    set_tunnel_enabled,
    share_tunnel_enabled,
    tunnel_status,
    unregister_tunnel,
)
from sqlalchemy.orm import Session

# Operator-facing status route (mounted with get_current_user).
router = APIRouter(prefix="/share-tunnel", tags=["share-tunnel"])

# Internal service-to-service routes for the share-tunnel supervisor container.
internal_router = APIRouter(prefix="/internal/share-tunnel", tags=["share-tunnel-internal"])


def _require_internal_auth(
    request: Request,
    x_internal_secret: str | None = Header(default=None, alias="X-Internal-Secret"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> None:
    """Verify that the caller is an internal service (``share-tunnel`` container).

    Mirrors ``routers.collaboration._require_internal_auth``: shared secret →
    internal bearer token → dev-loopback bypass.
    """
    expected_secret = effective_internal_secret()
    if x_internal_secret and expected_secret and secrets.compare_digest(x_internal_secret, expected_secret):
        return
    if authorization and authorization.startswith("Bearer "):
        token = authorization[len("Bearer ") :].strip()
        if verify_internal_token(token):
            return
    # Dev loopback bypass when neither internal secret is configured yet
    if not expected_secret and settings.app_env != "production" and _is_loopback(_connection_host(request)):
        return
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid internal service credentials",
    )


class TunnelRegisterIn(BaseModel):
    url: str = Field(min_length=1, max_length=255)


@router.get("/status")
def get_share_tunnel_status(db: Session = Depends(get_db)) -> dict[str, Any]:
    """Tunnel status for Settings/CLI: enabled flag, live URL, active state."""
    return tunnel_status(db)


@router.post("/enable")
def enable_share_tunnel(db: Session = Depends(get_db)) -> dict[str, Any]:
    """Turn the share tunnel on at runtime (#2641).

    Sets the DB flag the supervisor polls; cloudflared starts within one
    poll interval (~5s) and the assigned URL appears in a later status.
    """
    set_tunnel_enabled(db, True)
    return tunnel_status(db)


@router.post("/disable")
def disable_share_tunnel(db: Session = Depends(get_db)) -> dict[str, Any]:
    """Turn the share tunnel off at runtime (#2641).

    The flag flips instantly and ``public_url`` is restored here so links
    stop resolving publicly even if the supervisor's unregister races.
    """
    set_tunnel_enabled(db, False)
    return tunnel_status(db)


@internal_router.get("/enabled", dependencies=[Depends(_require_internal_auth)])
def internal_tunnel_enabled(db: Session = Depends(get_db)) -> dict[str, bool]:
    """Poll target for the share-tunnel supervisor's runtime gate (#2641)."""
    return {"enabled": share_tunnel_enabled(db)}


@internal_router.post("/register", dependencies=[Depends(_require_internal_auth)])
def internal_register_tunnel(payload: TunnelRegisterIn, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Register the ephemeral ``*.trycloudflare.com`` URL assigned to this run.

    Sets ``public_url`` so newly created share links become publicly
    reachable; the previous ``public_url`` is stashed for restore on
    unregister.
    """
    try:
        return register_tunnel_url(db, payload.url)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@internal_router.post("/unregister", dependencies=[Depends(_require_internal_auth)])
def internal_unregister_tunnel(db: Session = Depends(get_db)) -> dict[str, Any]:
    """Tear down tunnel state on shutdown; restores the previous public_url."""
    return {"status": "unregistered", **unregister_tunnel(db)}
