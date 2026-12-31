"""User management endpoints (#2587, epic #2554 phase 1).

Admin CRUD over the ``users`` table (list/create/patch/delete) gated by the
``require_admin`` dependency, plus self-service routes (``/users/me``) every
authenticated account can use: read/update the own profile and change the
own password — the flow that retires editing ``AUTH_PASSWORD`` in .env (and
manually removing it to re-run setup) as the only way to rotate the master
credential.

First-entry flow: ``POST /users`` creates an account with an empty
``password_hash`` and ``must_set_password=True``. The account can log in
immediately (an empty hash keeps the historical "any password" semantics —
the invite is authenticated by the username), and the client drives it
through ``PATCH /users/me`` (choose a username) and
``POST /users/me/password`` (choose a password, which clears the flag).

Error responses are deliberately uniform — a missing row, a wrong current
password and a duplicate username never reveal more than the operation
requires (no account-existence or role enumeration oracles).
"""

import logging
from datetime import datetime
from typing import Any

from config import settings
from database import get_db
from fastapi import APIRouter, Depends, HTTPException, Response
from models.user import User, UserRole
from pydantic import BaseModel, ConfigDict, Field
from services.auth_service import (
    _effective_auth_password,
    hash_password,
    require_admin,
    require_user,
    verify_password,
)
from services.env_file import write_env
from services.refresh_token_service import revoke_all_for_user
from sqlalchemy import func, select
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/users", tags=["users"])

# Usernames are a login identifier, not a display name: keep them URL/CLI
# friendly (3–150 chars, alnum start, ``._-`` allowed) so tokens, `joidy
# auth login -u` and audit logs never deal with whitespace or unicode
# normalization ambiguity.
_USERNAME_RE = r"^[A-Za-z0-9][A-Za-z0-9._-]{2,149}$"

# Same policy as first-boot setup (#config.py:_SETUP_MIN_PASSWORD_LENGTH):
# minimum length only — simple passwords are an accepted product choice for
# a local-first app.
_MIN_PASSWORD_LENGTH = 4


class UserOut(BaseModel):
    """Public representation of an account — never carries password material."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    username: str
    role: UserRole
    is_active: bool
    must_set_password: bool
    created_at: datetime
    updated_at: datetime


class UserCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: str = Field(min_length=3, max_length=150, pattern=_USERNAME_RE)
    role: UserRole = UserRole.VIEWER


class UserUpdateRequest(BaseModel):
    """Admin edits: role changes and the active kill switch."""

    model_config = ConfigDict(extra="forbid")

    role: UserRole | None = None
    is_active: bool | None = None


class ProfileUpdateRequest(BaseModel):
    """Self-service profile fields — intentionally excludes role/is_active."""

    model_config = ConfigDict(extra="forbid")

    username: str | None = Field(default=None, min_length=3, max_length=150, pattern=_USERNAME_RE)


class PasswordChangeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Optional because first-entry accounts (empty password_hash,
    # must_set_password=True) have no current credential to present.
    current_password: str = ""
    new_password: str = Field(min_length=_MIN_PASSWORD_LENGTH)


def _username_taken(db: Session, username: str, exclude_id: int | None = None) -> bool:
    stmt = select(User.id).where(User.username == username)
    if exclude_id is not None:
        stmt = stmt.where(User.id != exclude_id)
    return db.execute(stmt).scalar_one_or_none() is not None


def _is_last_active_admin(db: Session, user: User) -> bool:
    """True when ``user`` is the only remaining active admin."""
    if user.role != UserRole.ADMIN or not user.is_active:
        return False
    count = db.scalar(
        select(func.count(User.id)).where(
            User.role == UserRole.ADMIN,
            User.is_active.is_(True),
        )
    )
    return (count or 0) <= 1


def _get_user_or_404(db: Session, user_id: int) -> User:
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")
    return user


# ── Self-service (/users/me) — declared before /{user_id} so "me" wins ──────


@router.get("/me", response_model=UserOut)
def get_me(user: User = Depends(require_user)) -> Any:
    """Return the authenticated account's own profile."""
    return user


@router.patch("/me", response_model=UserOut)
def update_me(
    body: ProfileUpdateRequest,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> Any:
    """Update the own profile (username — the first-entry rename included).

    Role and ``is_active`` are admin-owned fields and cannot be self-edited;
    the schema simply has no slot for them.
    """
    if body.username is not None and body.username != user.username:
        if _username_taken(db, body.username, exclude_id=user.id):
            raise HTTPException(status_code=409, detail="Username already taken")
        user.username = body.username
    db.commit()
    db.refresh(user)
    return user


@router.post("/me/password", response_model=UserOut)
def change_my_password(
    body: PasswordChangeRequest,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> Any:
    """Set or rotate the own password; clears ``must_set_password``.

    First-entry accounts (admin-created, empty ``password_hash``) have no
    current credential — the ``current_password`` check is skipped for them.
    Everyone else must present the current password so a stolen session
    alone cannot rotate the credential.

    For the bootstrap admin (``id=1``) the new hash is also persisted to
    ``AUTH_PASSWORD`` in .env — the same write ``POST /config/setup``
    performs — keeping the legacy unknown-username fallback credential in
    lockstep with the row so the retired .env flow leaves no stale password
    behind (#2587). The .env write is best-effort: the users row is
    authoritative at login, so a read-only mount must not fail the request.
    """
    if user.password_hash and not verify_password(body.current_password, user.password_hash):
        raise HTTPException(status_code=403, detail="Current password is incorrect")

    new_hash = hash_password(body.new_password)
    user.password_hash = new_hash
    user.must_set_password = False
    db.commit()
    db.refresh(user)

    if user.id == 1 and _effective_auth_password():
        try:
            write_env({"AUTH_PASSWORD": new_hash})
            settings.auth_password = new_hash
        except Exception:
            logger.exception(
                "Password changed for the bootstrap admin but AUTH_PASSWORD "
                "in .env could not be updated — the file keeps a stale hash"
            )
    return user


# ── Admin CRUD ──────────────────────────────────────────────────────────────


@router.get("/", response_model=list[UserOut])
def list_users(
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> Any:
    """List every registered account (admin only)."""
    return db.execute(select(User).order_by(User.id)).scalars().all()


@router.post("/", response_model=UserOut, status_code=201)
def create_user(
    body: UserCreateRequest,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> Any:
    """Create an account in the first-entry state (admin only).

    The account starts with an empty ``password_hash`` and
    ``must_set_password=True``: it can log in immediately and is driven
    through ``PATCH /users/me`` + ``POST /users/me/password`` to choose its
    own username and password on first entry.
    """
    if _username_taken(db, body.username):
        raise HTTPException(status_code=409, detail="Username already taken")
    user = User(
        username=body.username,
        password_hash="",
        role=body.role,
        must_set_password=True,
        is_active=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


@router.patch("/{user_id}", response_model=UserOut)
def update_user(
    user_id: int,
    body: UserUpdateRequest,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> Any:
    """Change an account's role and/or active flag (admin only).

    The last active admin can neither be demoted nor deactivated — removing
    it would strand the deployment with no account able to administer
    users.
    """
    user = _get_user_or_404(db, user_id)

    new_role = body.role if body.role is not None else user.role
    new_active = body.is_active if body.is_active is not None else user.is_active
    loses_admin = new_role != UserRole.ADMIN or not new_active
    if loses_admin and _is_last_active_admin(db, user):
        raise HTTPException(status_code=409, detail="Cannot remove the last active admin")

    user.role = new_role
    user.is_active = new_active
    db.commit()
    if not new_active:
        # A deactivated account keeps no sessions: revoke every refresh-token
        # family so credentials issued before deactivation die immediately
        # instead of rotating into fresh access tokens until expiry (#2587).
        revoke_all_for_user(db, user.id)
    db.refresh(user)
    return user


@router.delete("/{user_id}", status_code=204)
def delete_user(
    user_id: int,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> Response:
    """Delete an account (admin only). Refuses to remove the last active admin."""
    user = _get_user_or_404(db, user_id)
    if _is_last_active_admin(db, user):
        raise HTTPException(status_code=409, detail="Cannot remove the last active admin")
    db.delete(user)
    db.commit()
    # The account's sessions die with the row — revoke every refresh-token
    # family so issued credentials cannot rotate into new access tokens (#2587).
    revoke_all_for_user(db, user_id)
    return Response(status_code=204)
