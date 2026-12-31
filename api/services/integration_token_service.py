"""Provider-agnostic OAuth token storage and refresh (#44).

One ``integration_tokens`` row per ``(user_id, provider)`` holds the access
token (encrypted at rest via ``EncryptedText``) and the refresh token
(explicit ``encrypt_str`` — same Fernet scheme as
``google_token_service``/#1286). Adding a provider (Spotify #45, GitHub
#2594) only takes a new ``provider`` key plus a provider-specific refresh
callable — no schema change. ``user_id`` defaults to 1 everywhere so
single-tenant callers keep working unchanged.

``get_valid_access_token`` refreshes transparently near expiry. Providers
that rotate refresh tokens (Strava does on every refresh) must return the
new ``refresh_token`` from their refresher; it is persisted, replacing the
old one. A failed refresh returns ``None`` — callers map that to a
"reconnect required" error, never to a leaked/stale credential.

The crypto/expiry primitives are shared with ``google_token_service``
through ``services.oauth_tokens`` (#1530); this module keeps only the
``IntegrationToken``-specific lifecycle.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any

from models.integration_token import IntegrationToken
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

# Well-known provider keys. The table is provider-agnostic; these constants
# keep call sites typo-proof.
PROVIDER_STRAVA = "strava"
PROVIDER_SPOTIFY = "spotify"
PROVIDER_GITHUB = "github"

# A refresher takes the decrypted refresh token and returns a normalized
# token payload::
#
#     {
#         "access_token": str,          # required
#         "refresh_token": str | None,  # rotated refresh token, if any
#         "expires_in": int | None,     # seconds until expiry
#         "expires_at": datetime | None,# or an absolute expiry
#         "scope": str | None,
#         "account_id": str | None,     # provider-side user id, if known
#     }
Refresher = Callable[[str], Awaitable[dict[str, Any]]]

# Per-(user, provider) locks serialize check → refresh → persist inside a
# worker (#2143): providers that rotate refresh tokens (Strava rotates on
# EVERY refresh) break when two concurrent requests refresh the same expired
# token — the loser either gets an invalid-token error (false "reconnect
# required") or, worse interleavings, commits a superseded refresh_token
# last and permanently breaks refresh. Holding the lock across the whole
# sequence makes the second caller observe the fresh row and skip the
# refresh entirely. Keyed by user too (#2594) — two users' grants are
# independent rows and never need to serialize against each other.
_provider_locks: dict[tuple[int, str], asyncio.Lock] = {}


def _provider_lock(provider: str, user_id: int = 1) -> asyncio.Lock:
    return _provider_locks.setdefault((user_id, provider), asyncio.Lock())


def store_tokens(
    db: Session,
    provider: str,
    *,
    access_token: str,
    refresh_token: str | None = None,
    expires_in: int | None = None,
    expires_at: datetime | None = None,
    token_type: str = "Bearer",  # noqa: S107 — OAuth2 token-type label default, not a password
    scope: str | None = None,
    account_id: str | None = None,
    user_id: int = 1,
) -> IntegrationToken:
    """Store or update the OAuth tokens for ``provider`` owned by ``user_id``."""
    row = get_stored_token(db, provider, user_id)
    if not row:
        row = IntegrationToken(provider=provider, user_id=user_id)
        db.add(row)

    row.access_token = access_token
    if refresh_token:
        row.refresh_token_encrypted = encrypt_token(refresh_token)
    row.token_type = token_type
    row.expires_at = resolve_expiry(expires_in, expires_at)
    if scope is not None:
        row.scope = scope
    if account_id is not None:
        row.account_id = str(account_id)
    db.commit()
    db.refresh(row)
    return row


def get_stored_token(db: Session, provider: str, user_id: int = 1) -> IntegrationToken | None:
    return (
        db.query(IntegrationToken)
        .filter(IntegrationToken.provider == provider, IntegrationToken.user_id == user_id)
        .first()
    )


def get_token_by_account(db: Session, provider: str, account_id: str | int) -> IntegrationToken | None:
    """Resolve a token row by its provider-side account id.

    Webhook handlers only learn the *provider-side* identity (e.g. the
    Strava ``owner_id``); mapping it back to the owning user is how inbound
    webhooks find which tenant's grant to use (#2594).
    """
    return (
        db.query(IntegrationToken)
        .filter(IntegrationToken.provider == provider, IntegrationToken.account_id == str(account_id))
        .first()
    )


def is_connected(db: Session, provider: str, user_id: int = 1) -> bool:
    """True when a usable refresh token exists for ``provider``/``user_id``."""
    return has_usable_refresh_token(get_stored_token(db, provider, user_id))


def clear_tokens(db: Session, provider: str, user_id: int = 1) -> None:
    row = get_stored_token(db, provider, user_id)
    if row:
        db.delete(row)
        db.commit()


async def get_valid_access_token(db: Session, provider: str, refresher: Refresher, user_id: int = 1) -> str | None:
    """Return a valid access token for ``provider``, refreshing if needed.

    ``refresher`` is the provider-specific token-endpoint call (e.g.
    ``strava_service.refresh_tokens``). Returns ``None`` when the provider
    is not connected or the refresh fails — the caller should surface a
    reconnect error.

    The check → refresh → persist sequence runs under a per-provider lock
    (#2143) so concurrent callers never race a rotating refresh token.
    """
    async with _provider_lock(provider, user_id):
        row = await asyncio.to_thread(get_stored_token, db, provider, user_id)
        if not row or not row.refresh_token_encrypted:
            return None

        # Still-valid access token (with buffer) — no refresh needed.
        if access_token_fresh(row.access_token, row.expires_at):
            return row.access_token

        refresh_token = decrypt_token(row.refresh_token_encrypted)
        if not refresh_token:
            return None

        try:
            data = await refresher(refresh_token)
        except Exception:  # noqa: BLE001 — any provider/transport failure means "not connected"
            logger.warning("[%s] Token refresh failed", provider, exc_info=True)
            # A sibling worker may have rotated + persisted the token
            # meanwhile — rotating providers (Strava) invalidate the losing
            # refresh, which is exactly the failure we just saw. Re-read the
            # row before declaring "reconnect required" (#2143).
            try:
                await asyncio.to_thread(db.refresh, row)
            except SQLAlchemyError:
                return None
            if row.access_token and access_token_fresh(row.access_token, row.expires_at):
                return row.access_token
            return None

        new_access = data.get("access_token")
        if not isinstance(new_access, str) or not new_access:
            logger.warning("[%s] Token refresh returned no access_token", provider)
            return None

        await asyncio.to_thread(_persist_refresh, db, row, data)

        return new_access


def _persist_refresh(db: Session, row: IntegrationToken, data: dict[str, Any]) -> None:
    """Persist everything the provider's refresh returned — including a
    rotated ``refresh_token`` (Strava invalidates the old one on every
    refresh). Runs off the event loop (``asyncio.to_thread``)."""
    row.access_token = data["access_token"]
    if data.get("refresh_token"):
        row.refresh_token_encrypted = encrypt_token(str(data["refresh_token"]))
    row.expires_at = resolve_expiry(
        data.get("expires_in") if isinstance(data.get("expires_in"), int) else None,
        data.get("expires_at") if isinstance(data.get("expires_at"), datetime) else None,
    )
    if data.get("scope"):
        row.scope = str(data["scope"])
    if data.get("account_id") is not None:
        row.account_id = str(data["account_id"])
    db.commit()
    db.refresh(row)
