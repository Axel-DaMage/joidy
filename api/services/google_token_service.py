"""Google OAuth token storage and refresh service.

Both OAuth tokens are encrypted at rest with Fernet (app SECRET_KEY) via the
shared ``encryption`` module: the refresh token through explicit
``encrypt_token`` calls, and the access token transparently through the
``EncryptedText`` column on ``GoogleToken`` (#1286). Provides helpers to get
a valid access token (auto-refreshing when expired).

The crypto/expiry primitives are shared with ``integration_token_service``
through ``services.oauth_tokens`` (#1530); this module keeps only the
``GoogleToken``-specific lifecycle.
"""

import asyncio
import logging
import threading
from datetime import UTC, datetime, timedelta
from typing import Any, cast

import httpx
from config import settings
from models.google_token import GoogleToken
from services.google_service import effective_client_id as gs_effective_client_id
from services.http_client import http_client
from services.oauth_tokens import (
    access_token_fresh,
    decrypt_token,
    encrypt_token,
    has_usable_refresh_token,
    resolve_expiry,
)
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"  # noqa: S105 — OAuth endpoint URL, not a password

# ``encrypt_token``/``decrypt_token`` are re-exported from
# ``services.oauth_tokens`` so existing imports (and tests) keep working.


def store_tokens(
    db: Session,
    *,
    access_token: str,
    refresh_token: str | None,
    expires_in: int,
    token_type: str = "Bearer",  # noqa: S107 — OAuth2 token-type label default, not a password
    scope: str | None = None,
    user_id: int = 1,
) -> GoogleToken:
    """Store or update Google OAuth tokens in the database."""
    _grant_revoked.discard(user_id)  # A fresh grant clears the dead-grant latch (#2483).
    row = db.query(GoogleToken).filter(GoogleToken.user_id == user_id).first()
    if not row:
        row = GoogleToken(user_id=user_id)
        db.add(row)

    row.access_token = access_token
    if refresh_token:
        row.refresh_token_encrypted = encrypt_token(refresh_token)
    row.token_type = token_type
    row.expires_at = resolve_expiry(expires_in, None)
    row.scope = scope
    db.commit()
    db.refresh(row)
    return row


def get_stored_token(db: Session, user_id: int = 1) -> GoogleToken | None:
    return db.query(GoogleToken).filter(GoogleToken.user_id == user_id).first()


def is_connected(db: Session, user_id: int = 1) -> bool:
    return has_usable_refresh_token(get_stored_token(db, user_id))


def clear_tokens(db: Session, user_id: int = 1) -> None:
    _grant_revoked.discard(user_id)  # An intentional disconnect is not a dead grant.
    row = get_stored_token(db, user_id)
    if row:
        db.delete(row)
        db.commit()


# Serializes check → refresh → persist on each user's ``google_tokens`` row
# (#2272, like ``_provider_lock`` in ``integration_token_service``/#2143):
# two concurrent callers with an expired token must not both hit Google's
# token endpoint and race commits — the loser could persist a superseded
# access token last. Keyed per user (#2594): different users' grants are
# independent rows and never need to serialize against each other. A
# ``threading.Lock`` (acquired via ``to_thread``) is used instead of
# ``asyncio.Lock`` because this path runs on two different loops inside the
# same process — the request loop and task_google_sync's dedicated
# background loop — and asyncio waiters cannot span loops.
_grant_locks: dict[int, threading.Lock] = {}


def _grant_lock(user_id: int) -> threading.Lock:
    return _grant_locks.setdefault(user_id, threading.Lock())


# User ids whose grant Google answered ``invalid_grant`` for (#2483): the
# refresh token is revoked/expired and can never produce an access token
# again, so ``get_valid_access_token`` stops hammering the token endpoint
# (a 400 on every call) until ``store_tokens`` installs a fresh grant. This
# is process-local by design — after a restart the first expired-token
# refresh re-detects the dead grant within one status poll.
_grant_revoked: set[int] = set()


def grant_needs_reauth(user_id: int = 1) -> bool:
    """True when ``user_id``'s grant is known-dead (Google ``invalid_grant``).

    Status endpoints surface this so the UI can offer a reconnect instead of
    a bare "disconnected" that looks like it was never set up.
    """
    return user_id in _grant_revoked


async def _refresh_grant(refresh_token: str) -> tuple[dict[str, Any] | None, str | None]:
    """POST the refresh grant → ``(provider JSON, Google error code)``.

    The error code is Google's ``error`` field (``invalid_grant``,
    ``invalid_client``, …); None means a transport-level failure where no
    provider verdict exists. ``refresh_access_token`` wraps this for callers
    that only need the tokens.
    """
    # Public clients (Google "Desktop app" type) have no client_secret —
    # the refresh grant authenticates with client_id alone (#2235).
    client_id = gs_effective_client_id()
    if not client_id:
        logger.warning("[google] Cannot refresh: client_id not configured")
        return None, None

    payload = {
        "client_id": client_id,
        "refresh_token": refresh_token,
        "grant_type": "refresh_token",
    }
    if settings.google_client_secret:
        payload["client_secret"] = settings.google_client_secret

    try:
        async with http_client(timeout=30.0) as client:
            r = await client.post(GOOGLE_TOKEN_URL, data=payload)
            r.raise_for_status()
            return cast(dict[str, Any], r.json()), None
    except httpx.HTTPStatusError as exc:
        # Google answers rejections with {"error", "error_description"} — log
        # both so a dead grant (invalid_grant) is diagnosable instead of a
        # bare "HTTP 400" (#2483). The error body never carries tokens.
        error: str | None = None
        try:
            body = exc.response.json()
        except Exception:
            body = {}
        if isinstance(body, dict) and isinstance(body.get("error"), str):
            error = body["error"]
        logger.warning(
            "[google] Token refresh rejected: HTTP %s error=%s detail=%s",
            exc.response.status_code,
            error or "(none)",
            body.get("error_description") if isinstance(body, dict) else "(no JSON body)",
        )
        return None, error
    except Exception:
        logger.exception("[google] Token refresh failed")
        return None, None


async def refresh_access_token(refresh_token: str) -> dict[str, Any] | None:
    """Exchange a Google OAuth refresh token for a fresh access token.

    Returns the provider JSON (``access_token``, ``expires_in``, …) or None
    on failure. Shared by the single ``google_tokens`` row and per-account
    Gmail credentials on ``email_accounts`` (#1659). Gmail account grants are
    independent of the shared ``_grant_revoked`` latch — their failures do
    not mark the calendar grant dead.
    """
    data, _error = await _refresh_grant(refresh_token)
    return data


async def get_valid_access_token(db: Session, user_id: int = 1) -> str | None:
    """Return a valid access token, refreshing if necessary.

    Returns None if not connected or refresh fails.
    """
    row = await asyncio.to_thread(get_stored_token, db, user_id)
    if not row or not row.refresh_token_encrypted:
        return None

    # If access token is still valid (with 60s buffer), use it
    if access_token_fresh(row.access_token, row.expires_at):
        return row.access_token

    # The grant is already known-dead: refreshing would only 400 again
    # (#2483). A new grant arrives through store_tokens, which clears the
    # latch.
    if user_id in _grant_revoked:
        return None

    # Refresh under the per-user grant lock (#2272): a sibling request —
    # or the Google-sync loop — holding it refreshes + commits first, so the
    # re-read below usually finds a fresh access token and no second
    # provider call happens.
    lock = _grant_lock(user_id)
    await asyncio.to_thread(lock.acquire)
    try:
        # Re-read the row inside the lock before writing: the stored blob
        # may have moved on while we waited, and committing a stale
        # ``access_token``/``expires_at`` would clobber the winner's grant.
        if not db.is_modified(row):
            try:
                await asyncio.to_thread(db.refresh, row)
            except SQLAlchemyError:
                return None  # row deleted by a concurrent disconnect
        if access_token_fresh(row.access_token, row.expires_at):
            return row.access_token
        if user_id in _grant_revoked:
            return None

        refresh_token = decrypt_token(row.refresh_token_encrypted)
        if not refresh_token:
            return None

        data, error = await _refresh_grant(refresh_token)
        if error == "invalid_grant":
            _grant_revoked.add(user_id)
            return None
        if not data:
            return None
        _grant_revoked.discard(user_id)

        new_access: str = data.get("access_token", "")
        expires_in = data.get("expires_in", 3600)

        row.access_token = new_access
        row.expires_at = datetime.now(UTC) + timedelta(seconds=expires_in)
        await asyncio.to_thread(db.commit)

        return new_access
    finally:
        lock.release()


async def has_valid_connection(db: Session, user_id: int = 1) -> bool:
    """Return True only when the stored grant can produce a usable access token.

    ``is_connected`` is intentionally a cheap storage-level predicate used by
    synchronous business logic: it only proves that a decryptable refresh token
    exists. User-facing status endpoints need the stronger operational answer —
    an expired/revoked grant must report disconnected instead of a false
    positive. When the cached access token has expired this refreshes it through
    Google; a refresh failure therefore correctly surfaces as disconnected.
    """
    return await get_valid_access_token(db, user_id) is not None
