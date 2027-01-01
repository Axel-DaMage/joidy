# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Session management endpoints — list & revoke refresh-token families (#2588, epic #2554).

A "session" is one refresh-token family: ``POST /auth/login`` starts it and
every ``POST /auth/refresh`` rotation stays inside it (#1457), so revoking the
family kills the whole session including rotated descendants.

- ``GET /auth/sessions`` — the caller's live families (first-seen, last-active,
  expiry, ``current`` flag resolved from the access token's ``fam`` claim).
- ``DELETE /auth/sessions/{family_id}`` — self-service revocation; ownership is
  part of the lookup, so foreign and nonexistent families both answer 404
  (no enumeration).
- ``DELETE /users/{user_id}/sessions`` — admin-only revocation of every
  session of an account. It lives here rather than in ``routers/users.py``
  (#2587, built in parallel) because it manages auth state, not the account
  row.

Access tokens are stateless JWTs and stay valid until ``exp``; revocation
stops the session from *renewing*, which is the standard refresh-rotation
contract.
"""

from datetime import datetime
from typing import Any

from database import get_db
from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from models.user import User
from pydantic import BaseModel
from services.auth_service import (
    TOKEN_TYPE_ACCESS,
    get_current_user,
    require_admin,
    security,
    verify_token,
)
from services.refresh_token_service import (
    list_families,
    revoke_all_for_user,
    revoke_by_family_id,
)
from sqlalchemy.orm import Session

router = APIRouter(prefix="/auth", tags=["auth"])
admin_router = APIRouter(prefix="/users", tags=["users"])


class SessionInfo(BaseModel):
    """One live refresh-token family as seen by its owner."""

    family_id: str
    first_seen_at: datetime
    last_active_at: datetime
    expires_at: datetime
    current: bool
    # Origin device label — set for sessions minted through the pairing
    # flow (#2741), null for every other login.
    device_name: str | None = None


class SessionListResponse(BaseModel):
    sessions: list[SessionInfo]


def _bearer_family_id(credentials: HTTPAuthorizationCredentials | None) -> str | None:
    """Extract the ``fam`` claim from the presented access token.

    Returns ``None`` when no/invalid credentials or a pre-#2588 token without
    the claim — sessions then report ``current: false`` for every family
    rather than failing.
    """
    if not credentials:
        return None
    payload = verify_token(credentials.credentials, expected_type=TOKEN_TYPE_ACCESS)
    return payload.get("fam") if payload else None


@router.get("/sessions", response_model=SessionListResponse)
def list_sessions(
    credentials: HTTPAuthorizationCredentials | None = Depends(security),
    user_id: int = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Any:
    """List the caller's active sessions (live refresh-token families, #2588).

    Each entry is one login session: ``first_seen_at`` marks when the family
    started, ``last_active_at`` the last rotation, ``expires_at`` the point
    the session becomes unusable without another refresh, and ``current``
    flags the family the calling access token belongs to (via its ``fam``
    claim — tokens minted before #2588 report all sessions as not current).
    Revoked or expired families are not listed; other users' families are
    never reachable because the query is scoped to the JWT's ``sub``.
    """
    current_family = _bearer_family_id(credentials)
    return SessionListResponse(
        sessions=[
            SessionInfo(**family, current=family["family_id"] == current_family)
            for family in list_families(db, user_id)
        ]
    )


@router.delete("/sessions/others")
def revoke_other_sessions(
    credentials: HTTPAuthorizationCredentials | None = Depends(security),
    user_id: int = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Any:
    """Revoke every session of the caller except the current one (#2730).

    The "sign out everywhere else" action: stale logins accumulated over the
    refresh-token lifetime are killed in one call while the presenting
    session keeps working. The spared family comes from the access token's
    ``fam`` claim; pre-#2588 tokens carry no claim, so every family is
    revoked — the caller's access token still works until ``exp`` (the
    documented stateless-JWT contract), after which they log in again.

    Declared before ``/sessions/{family_id}`` so the literal path wins over
    the parameter route.
    """
    keep = _bearer_family_id(credentials)
    revoked = revoke_all_for_user(db, user_id, keep_family_id=keep)
    return {"status": "ok", "revoked": revoked}


@router.delete("/sessions/{family_id}")
def revoke_session(
    family_id: str,
    user_id: int = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Any:
    """Revoke one of the caller's sessions by family id (#2588).

    Marks every row in the family revoked, so the current refresh token and
    any rotated descendants all die together — the same mechanism reuse
    detection uses on replay. Returns 404 both for unknown families and for
    families owned by someone else: the response must not reveal whether the
    family exists on another account (no enumeration). Idempotent by outcome
    — a second revoke of the same family still 200s if it was owned, but the
    family is already dead either way.
    """
    if not revoke_by_family_id(db, family_id, user_id):
        raise HTTPException(status_code=404, detail="Session not found")
    return {"status": "ok", "family_id": family_id}


@admin_router.delete("/{user_id}/sessions")
def revoke_user_sessions(
    user_id: int,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> Any:
    """Revoke every session of ``user_id`` (admin only, #2588).

    Used to force-logout an account — e.g. after a role change, a suspected
    compromise, or account suspension. Every live family is marked revoked so
    no refresh token of that user can mint a new pair. The target's existence
    is not required: leftover tokens of a since-deleted account must remain
    revocable, so a missing users row simply reports ``revoked: 0``.
    """
    revoked = revoke_all_for_user(db, user_id)
    return {"status": "ok", "user_id": user_id, "revoked": revoked}
