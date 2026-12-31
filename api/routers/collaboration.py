# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Collaboration endpoints (#771): online collaborators, share permissions,
shared-note resolution, and internal Yjs CRDT persistence/auth endpoints.
"""

from __future__ import annotations

import secrets
from datetime import datetime
from typing import Any, Literal

from config import settings
from database import get_db
from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from models.note import Note
from pydantic import BaseModel, Field
from services.auth_service import _connection_host, _is_loopback, get_current_user, verify_internal_token
from services.collab_service import (
    authorize_collab_connection,
    create_share,
    delete_share,
    derive_collab_ws_url,
    effective_internal_secret,
    fetch_yjs_collaborators,
    get_crdt_state,
    get_public_url,
    list_shares,
    persist_crdt_state,
    resolve_share_token,
    serialize_share,
    update_share,
)
from services.sanitizer import MAX_CONTENT_LENGTH
from sqlalchemy.orm import Session

# Bound CRDT blobs (#2274): 8 MiB of base64 text ≈ 6 MiB of decoded binary
# state — generous enough for very large notes, tight enough to stop
# authenticated abuse of the ``crdt_state`` bytea column.
MAX_CRDT_STATE_B64_LENGTH = 8 * 1024 * 1024

# Authenticated user-facing collaboration routes (mounted with get_current_user).
router = APIRouter(prefix="/notes", tags=["collaboration"])

# Public share-link resolution route (validates the share token itself).
shared_router = APIRouter(prefix="/notes/shared", tags=["collaboration"])

# Internal service-to-service routes for the Yjs WebSocket container.
internal_router = APIRouter(prefix="/internal/collab", tags=["collaboration-internal"])


def _require_internal_auth(
    request: Request,
    x_internal_secret: str | None = Header(default=None, alias="X-Internal-Secret"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> None:
    """Verify that the caller is an internal service (e.g. ``yjs`` container)."""
    expected_secret = effective_internal_secret()
    if x_internal_secret and expected_secret and secrets.compare_digest(x_internal_secret, expected_secret):
        return
    if authorization and authorization.startswith("Bearer "):
        token = authorization[len("Bearer ") :].strip()
        if verify_internal_token(token):
            return
    # Dev loopback bypass when neither internal secret is configured yet.
    # Not offered under "desktop" (#2315): the bundled runtime always
    # generates INTERNAL_SECRET, so the bypass can only mask misconfiguration.
    if (
        not expected_secret
        and settings.app_env not in ("production", "desktop")
        and _is_loopback(_connection_host(request))
    ):
        return
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid internal service credentials",
    )


class ShareCreateIn(BaseModel):
    role: Literal["viewer", "editor"] = "viewer"
    label: str | None = Field(default=None, max_length=200)
    expires_at: datetime | None = None


class ShareUpdateIn(BaseModel):
    role: Literal["viewer", "editor"] | None = None
    label: str | None = Field(default=None, max_length=200)
    expires_at: datetime | None = None
    clear_expires_at: bool = False


class CollabAuthorizeIn(BaseModel):
    jwt_token: str | None = Field(default=None, max_length=8192)
    share_token: str | None = Field(default=None, max_length=256)
    peer_host: str | None = Field(default=None, max_length=255)
    display_name: str | None = Field(default=None, max_length=200)


class CrdtPersistIn(BaseModel):
    crdt_state_b64: str = Field(max_length=MAX_CRDT_STATE_B64_LENGTH)
    content: str | None = Field(default=None, max_length=MAX_CONTENT_LENGTH)


@router.get("/{note_id}/collaborators")
def get_note_collaborators(
    note_id: int,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> dict[str, Any]:
    """List users currently editing ``note_id`` in the Yjs room."""
    note = db.query(Note).filter(Note.id == note_id, Note.user_id == user_id).first()
    if note is None:
        raise HTTPException(status_code=404, detail="Note not found")
    collaborators, yjs_available = fetch_yjs_collaborators(note_id)
    return {
        "note_id": note_id,
        "collaborators": collaborators,
        "count": len(collaborators),
        "yjs_available": yjs_available,
    }


@router.get("/{note_id}/shares")
def get_note_shares(
    note_id: int,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> dict[str, Any]:
    """List share links and permissions for ``note_id``."""
    shares = list_shares(db, note_id, user_id)
    if shares is None:
        raise HTTPException(status_code=404, detail="Note not found")
    public_url = get_public_url(db)
    return {
        "note_id": note_id,
        "shares": [serialize_share(s, public_url=public_url) for s in shares],
    }


@router.post("/{note_id}/shares", status_code=status.HTTP_201_CREATED)
def create_note_share(
    note_id: int,
    payload: ShareCreateIn,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> dict[str, Any]:
    """Create a collaborator share link for ``note_id``."""
    try:
        share = create_share(
            db,
            note_id,
            role=payload.role,
            label=payload.label,
            expires_at=payload.expires_at,
            user_id=user_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if share is None:
        raise HTTPException(status_code=404, detail="Note not found")
    return serialize_share(share, public_url=get_public_url(db))


@router.patch("/{note_id}/shares/{share_id}")
def patch_note_share(
    note_id: int,
    share_id: int,
    payload: ShareUpdateIn,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> dict[str, Any]:
    """Update a share link's role, label, or expiration."""
    try:
        share = update_share(
            db,
            note_id,
            share_id,
            role=payload.role,
            label=payload.label,
            expires_at=payload.expires_at,
            clear_expires_at=payload.clear_expires_at,
            user_id=user_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if share is None:
        raise HTTPException(status_code=404, detail="Share not found")
    return serialize_share(share, public_url=get_public_url(db))


@router.delete("/{note_id}/shares/{share_id}")
def revoke_note_share(
    note_id: int,
    share_id: int,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> dict[str, Any]:
    """Revoke a collaborator share link."""
    deleted = delete_share(db, note_id, share_id, user_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Share not found")
    return {"status": "deleted", "note_id": note_id, "share_id": share_id}


@shared_router.get("/{share_token}")
def get_shared_note(share_token: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Resolve a share token to its note and collaborator role.

    ``collab_ws_url`` tells a remote guest's browser where the owner's Yjs
    server lives (the guest cannot derive it from its own hostname); ``null``
    when neither ``PUBLIC_YJS_URL`` nor ``public_url`` is configured.
    """
    resolved = resolve_share_token(db, share_token)
    if resolved is None:
        raise HTTPException(status_code=404, detail="Share link not found or expired")
    share, note = resolved
    return {
        "note": {
            "id": note.id,
            "title": note.title,
            "content": note.content or "",
            "tags": [nt.tag.name for nt in note.tags if nt.tag],
            "created_at": note.created_at.isoformat() if note.created_at else None,
            "updated_at": note.updated_at.isoformat() if note.updated_at else None,
        },
        "role": share.role,
        "share_token": share.share_token,
        "label": share.label,
        "collab_ws_url": derive_collab_ws_url(db),
    }


@internal_router.post("/notes/{note_id}/authorize", dependencies=[Depends(_require_internal_auth)])
def internal_authorize_collab(
    note_id: int,
    payload: CollabAuthorizeIn,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Authorize a Yjs WebSocket client and return its role and user profile."""
    return authorize_collab_connection(
        db,
        note_id,
        jwt_token=payload.jwt_token,
        share_token=payload.share_token,
        peer_host=payload.peer_host,
        display_name=payload.display_name,
    )


@internal_router.get("/notes/{note_id}/crdt", dependencies=[Depends(_require_internal_auth)])
def internal_get_crdt(note_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Return persisted Yjs CRDT state and Markdown content for ``note_id``."""
    data = get_crdt_state(db, note_id)
    if data is None:
        raise HTTPException(status_code=404, detail="Note not found")
    return data


@internal_router.put("/notes/{note_id}/crdt", dependencies=[Depends(_require_internal_auth)])
def internal_put_crdt(note_id: int, payload: CrdtPersistIn, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Persist updated Yjs CRDT state and derived Markdown to ``notes``."""
    try:
        note = persist_crdt_state(
            db,
            note_id,
            crdt_state_b64=payload.crdt_state_b64,
            content=payload.content,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if note is None:
        raise HTTPException(status_code=404, detail="Note not found")
    return {
        "status": "persisted",
        "note_id": note.id,
        "updated_at": note.updated_at.isoformat() if note.updated_at else None,
    }
