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
from datetime import UTC, datetime, timedelta
from typing import Any, cast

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
) -> GoogleToken:
    """Store or update Google OAuth tokens in the database."""
    row = db.query(GoogleToken).filter(GoogleToken.user_id == 1).first()
    if not row:
        row = GoogleToken(user_id=1)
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


def get_stored_token(db: Session) -> GoogleToken | None:
    return db.query(GoogleToken).filter(GoogleToken.user_id == 1).first()


def is_connected(db: Session) -> bool:
    return has_usable_refresh_token(get_stored_token(db))


def clear_tokens(db: Session) -> None:
    row = get_stored_token(db)
    if row:
        db.delete(row)
        db.commit()


async def refresh_access_token(refresh_token: str) -> dict[str, Any] | None:
    """Exchange a Google OAuth refresh token for a fresh access token.

    Returns the provider JSON (``access_token``, ``expires_in``, …) or None
    on failure. Shared by the single ``google_tokens`` row and per-account
    Gmail credentials on ``email_accounts`` (#1659).
    """
    # Public clients (Google "Desktop app" type) have no client_secret —
    # the refresh grant authenticates with client_id alone (#2235).
    client_id = gs_effective_client_id()
    if not client_id:
        logger.warning("[google] Cannot refresh: client_id not configured")
        return None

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
            return cast(dict[str, Any], r.json())
    except Exception:
        logger.exception("[google] Token refresh failed")
        return None


async def get_valid_access_token(db: Session) -> str | None:
    """Return a valid access token, refreshing if necessary.

    Returns None if not connected or refresh fails.
    """
    row = await asyncio.to_thread(get_stored_token, db)
    if not row or not row.refresh_token_encrypted:
        return None

    # If access token is still valid (with 60s buffer), use it
    if access_token_fresh(row.access_token, row.expires_at):
        return row.access_token

    # Need to refresh
    refresh_token = decrypt_token(row.refresh_token_encrypted)
    if not refresh_token:
        return None

    data = await refresh_access_token(refresh_token)
    if not data:
        return None

    new_access: str = data.get("access_token", "")
    expires_in = data.get("expires_in", 3600)

    row.access_token = new_access
    row.expires_at = datetime.now(UTC) + timedelta(seconds=expires_in)
    await asyncio.to_thread(db.commit)

    return new_access


async def has_valid_connection(db: Session) -> bool:
    """Return True only when the stored grant can produce a usable access token.

    ``is_connected`` is intentionally a cheap storage-level predicate used by
    synchronous business logic: it only proves that a decryptable refresh token
    exists. User-facing status endpoints need the stronger operational answer —
    an expired/revoked grant must report disconnected instead of a false
    positive. When the cached access token has expired this refreshes it through
    Google; a refresh failure therefore correctly surfaces as disconnected.
    """
    return await get_valid_access_token(db) is not None
