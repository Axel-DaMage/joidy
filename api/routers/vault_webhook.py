"""
Vault webhook endpoints.

Receives external change notifications from the vault (any markdown
editor or file-sync tool: Obsidian, git pulls, rsync, …) and synchronizes
them with the database.

Authentication:
    If ``VAULT_WEBHOOK_SECRET`` is configured, requests must carry a
    matching ``X-Webhook-Secret`` header. A secret-authenticated request
    may also carry ``X-User-Id: <id>`` to address a non-bootstrap vault
    (#2595) — the shared secret already implies deployment trust; a
    malformed header fails closed. When no secret is configured,
    the endpoint falls back to JWT auth so it is never left wide open.
    ``OBSIDIAN_WEBHOOK_SECRET`` is honored as a deprecated fallback name
    for one release (#2492).

Webhook payload format:
    POST /webhook/vault
    X-Webhook-Secret: <secret>
    {
        "event": "create" | "update" | "delete",
        "path": "/vault/note.md",
        "content": "...",        # omitted on delete
        "mtime": 1234567890      # optional, Unix timestamp
    }

Deprecation:
    ``POST /webhook/obsidian`` remains a working alias for one release
    (#2492). It responds identically but carries a ``Deprecation``
    response header and a ``Link`` header pointing at ``/webhook/vault``.
"""

import hmac
import logging
from typing import Any

from config import settings
from database import get_db
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field, StrictInt, field_validator
from services.auth_service import (
    INTERNAL_USER_ID_HEADER,
    _connection_host,
    _effective_auth_password,
    _enforce_active_user,
    _is_loopback,
    get_current_user_id,
)
from services.exceptions import AuthenticationError, ForbiddenError
from services.webhook_sync import process_webhook_event
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/webhook/vault", tags=["vault"])
# Deprecated alias kept for one release (#2492): same handler plus a
# Deprecation header, flagged deprecated in the OpenAPI schema.
deprecated_router = APIRouter(prefix="/webhook/obsidian", tags=["vault"])


# Upper bound for Unix timestamps passed to datetime.fromtimestamp (year 9999 UTC).
# Values outside [0, _MAX_UNIX_TIMESTAMP] raise OverflowError / ValueError on Linux.
_MAX_UNIX_TIMESTAMP = 253_402_300_799
_MAX_WEBHOOK_PATH_LENGTH = 4096
_MAX_WEBHOOK_CONTENT_LENGTH = 1_000_000


class VaultWebhookIn(BaseModel):
    """Payload for the vault webhook."""

    event: str = Field(..., min_length=1, max_length=16)
    path: str = Field(..., min_length=1, max_length=_MAX_WEBHOOK_PATH_LENGTH)
    content: str | None = Field(default=None, max_length=_MAX_WEBHOOK_CONTENT_LENGTH)
    mtime: StrictInt | None = Field(default=None, ge=0, le=_MAX_UNIX_TIMESTAMP)

    @field_validator("event")
    @classmethod
    def event_must_be_valid(cls, v: str) -> str:
        v = v.lower().strip()
        if v not in ("create", "update", "delete"):
            raise ValueError("event must be 'create', 'update', or 'delete'")
        return v


class VaultWebhookOut(BaseModel):
    """Response for the vault webhook."""

    status: str
    note_id: int | None = None
    action: str
    conflict: bool


def _trusted_user_id(request: Request) -> int:
    """Resolve the optional ``X-User-Id`` tenancy header on a trusted path.

    Only callers already authenticated by a *configured*
    ``VAULT_WEBHOOK_SECRET`` reach here — the shared secret implies
    deployment trust, the same level ``INTERNAL_API_TOKEN`` grants when it
    honors ``X-User-Id`` (#2595) — so the header lets trusted webhook
    ingestion address a non-bootstrap vault.

    Absent header → ``1`` (the bootstrap owner, unchanged behavior). A
    malformed or non-positive value fails closed with 401: a sender bug
    must never silently collapse a user's events onto the bootstrap vault.
    """
    requested = request.headers.get(INTERNAL_USER_ID_HEADER)
    if requested is None:
        return 1
    try:
        user_id = int(requested.strip())
    except (TypeError, ValueError):
        raise HTTPException(status_code=401, detail="Invalid X-User-Id header") from None
    if user_id < 1:
        raise HTTPException(status_code=401, detail="Invalid X-User-Id header")
    return user_id


def _verify_access(request: Request, db: Session) -> tuple[str, int]:
    """Verify webhook access via shared secret header or JWT fallback.

    If ``VAULT_WEBHOOK_SECRET`` is configured, the request must carry a
    matching ``X-Webhook-Secret`` header. The comparison uses
    ``hmac.compare_digest`` to avoid timing oracles (#1288).

    When no secret is configured the endpoint falls back to JWT auth so it
    is never left wide open. In development without ``AUTH_PASSWORD`` the
    unauthenticated path applies to loopback clients only (#1282).

    Returns ``(presented_secret, user_id)``: the secret so callers can gate
    privileged writes on it (#1314), and the resolved note owner — the JWT
    subject when a Bearer token authenticated the request, else ``1`` (the
    bootstrap owner whose vault the shared secret writes into, #2591) or a
    validated ``X-User-Id`` on the shared-secret path (#2595).
    """
    provided = request.headers.get("X-Webhook-Secret", "")

    if settings.vault_webhook_secret:
        if not hmac.compare_digest(provided, settings.vault_webhook_secret):
            raise HTTPException(status_code=401, detail="Invalid webhook secret")
        return provided, _trusted_user_id(request)

    # No webhook secret configured — fall back to JWT auth. In development
    # without AUTH_PASSWORD the bypass applies to loopback clients only.
    if not _effective_auth_password() and _is_loopback(_connection_host(request)):
        return provided, 1

    auth_header = request.headers.get("Authorization", "")
    if not auth_header.startswith("Bearer "):
        raise HTTPException(
            status_code=401,
            detail="Webhook secret not configured. Set VAULT_WEBHOOK_SECRET or provide a Bearer token.",
        )
    token = auth_header.removeprefix("Bearer ").strip()
    user_id = get_current_user_id(token)
    if user_id is None:
        raise HTTPException(status_code=401, detail="Invalid or expired token")
    try:
        # The JWT signature alone says nothing about admin actions: a
        # deactivated or deleted account must not keep webhook write access
        # until token expiry (#2587).
        _enforce_active_user(db, user_id)
    except AuthenticationError:
        # Missing users row on a seeded table — deleted account. Same 401
        # the endpoint already returns for any token failure.
        raise HTTPException(status_code=401, detail="Invalid or expired token") from None
    except ForbiddenError as e:
        raise HTTPException(status_code=403, detail=e.detail) from None
    return provided, user_id


def _conflict_writes_allowed(secret: str) -> bool:
    """Whether this request may write ``SyncState.conflict`` (fail-closed).

    ``conflict=True`` arms the ``keep_remote`` vault read in conflict
    resolution — forging it used to require nothing more than a JWT (or, in
    dev, no auth at all). Only requests authenticated by a *configured*
    ``VAULT_WEBHOOK_SECRET`` may set or clear the flag; with no secret
    configured every webhook request leaves it untouched (#1314). When the
    secret IS configured, ``_verify_access`` has already guaranteed the
    presented secret matches.
    """
    return bool(settings.vault_webhook_secret) and secret == settings.vault_webhook_secret


def _process_vault_webhook(
    payload: VaultWebhookIn,
    request: Request,
    db: Session,
) -> Any:
    """Shared implementation for the canonical and deprecated routes."""
    provided, user_id = _verify_access(request, db)

    try:
        result = process_webhook_event(
            db,
            event=payload.event,
            path=payload.path,
            content=payload.content,
            mtime=payload.mtime,
            # Stored source label — kept as "obsidian" for backward
            # compatibility with existing rows and sync-state queries.
            source="obsidian",
            allow_conflict_flag=_conflict_writes_allowed(provided),
            user_id=user_id,
        )
        return result
    except ValueError:
        logger.exception("[webhook] Invalid webhook event payload")
        raise HTTPException(status_code=400, detail="Invalid webhook event")
    except Exception as e:
        logger.exception("[webhook] Error processing event: %s", e)
        raise HTTPException(status_code=500, detail="Internal sync error")


@router.post("", response_model=VaultWebhookOut)
def vault_webhook(
    payload: VaultWebhookIn,
    request: Request,
    db: Session = Depends(get_db),
) -> Any:
    """Receive external vault change notifications.

    Processes create/update/delete events and synchronizes the note
    in the database. Conflict detection is recorded in SyncState but
    conflict resolution is handled separately (issue #5).
    """
    return _process_vault_webhook(payload, request, db)


@deprecated_router.post("", response_model=VaultWebhookOut, deprecated=True)
def obsidian_webhook(
    payload: VaultWebhookIn,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> Any:
    """Deprecated alias for ``POST /webhook/vault`` (#2492).

    Behaves identically to the canonical endpoint and additionally returns
    a ``Deprecation`` header plus a ``Link`` header pointing at
    ``/webhook/vault``. Scheduled for removal after one release.
    """
    response.headers["Deprecation"] = "true"
    response.headers["Link"] = '</webhook/vault>; rel="successor-version"'
    return _process_vault_webhook(payload, request, db)
