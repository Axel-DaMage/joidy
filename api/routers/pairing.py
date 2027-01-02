# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Device pairing endpoints — mobile-app onboarding (#2741, epic #2733).

Lets the Android app pair with a self-hosted Joidy instance by scanning a QR
code rendered in web Settings — no URL typing, no manual token copy:

1. ``POST /auth/pair/start`` (JWT) mints a short-lived, single-use pairing
   code; the web app renders it inside a ``joidy-pair://v1`` QR payload.
2. The phone scans the QR and calls ``POST /auth/pair/redeem``
   (unauthenticated, strict rate limit + failure lockout) with
   ``{code, device_name}`` → a normal JWT session identical to login's.
3. ``GET /auth/pair/status`` (JWT) reports the pending code's state for the
   Settings countdown/poll.

The redeemed session's refresh-token family carries ``device_name`` so it is
identifiable under ``GET /auth/sessions``; the ``device_pairings`` row is the
audit record (mint → redeem/expiry).
"""

from datetime import UTC, datetime
from typing import Any

from database import get_db
from fastapi import APIRouter, Depends, HTTPException
from models.user import User
from pydantic import BaseModel, Field
from services.auth_service import (
    TOKEN_TYPE_REFRESH,
    _effective_secret_key,
    create_access_token,
    get_current_user,
    verify_token,
)
from services.pairing_service import (
    create_pairing_code,
    get_pending_pairing,
    purge_expired_pairings,
    redeem_pairing_code,
)
from services.refresh_token_service import issue_refresh_token, purge_expired_tokens
from sqlalchemy import select
from sqlalchemy.orm import Session

router = APIRouter(prefix="/auth/pair", tags=["auth"])


def _aware_utc(dt: datetime) -> datetime:
    """Reattach UTC to a naive ``DateTime`` column value.

    Columns store UTC instants without tzinfo; serializing them naive makes
    clients parse the ISO string as *local* time, shifting the countdown by
    the viewer's UTC offset (#2730).
    """
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


class PairStartResponse(BaseModel):
    code: str
    expires_in: int
    expires_at: datetime


class PairStatusResponse(BaseModel):
    pending: bool
    code: str | None = None
    expires_in: int = 0
    expires_at: datetime | None = None


class PairRedeemRequest(BaseModel):
    code: str = Field(min_length=1, max_length=16)
    device_name: str = Field(min_length=1, max_length=200)


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"  # noqa: S105 — OAuth2 token-type label, not a password


@router.post("/start", response_model=PairStartResponse)
def pair_start(user_id: int = Depends(get_current_user), db: Session = Depends(get_db)) -> Any:
    """Mint a single-use pairing code for the authenticated user.

    At most one pending code exists per user — minting again replaces the
    previous one (the 'regenerate' action). ``expires_in`` is seconds until
    the code stops redeeming; ``expires_at`` is the absolute instant, both
    for the Settings countdown.
    """
    if not _effective_secret_key():
        raise HTTPException(status_code=500, detail="Server not configured for auth")
    pairing = create_pairing_code(db, user_id)
    expires_at = _aware_utc(pairing.expires_at)
    return PairStartResponse(
        code=pairing.code,
        expires_in=max(0, int((expires_at - datetime.now(UTC)).total_seconds())),
        expires_at=expires_at,
    )


@router.get("/status", response_model=PairStatusResponse)
def pair_status(user_id: int = Depends(get_current_user), db: Session = Depends(get_db)) -> Any:
    """Report the caller's pending pairing code for the Settings poll.

    Returns ``pending: false`` once the code was redeemed or expired — the
    UI stops the countdown and can show the paired-device confirmation.
    """
    pairing = get_pending_pairing(db, user_id)
    if pairing is None:
        return PairStatusResponse(pending=False)
    expires_at = _aware_utc(pairing.expires_at)
    expires_in = max(0, int((expires_at - datetime.now(UTC)).total_seconds()))
    return PairStatusResponse(
        pending=True,
        code=pairing.code,
        expires_in=expires_in,
        expires_at=expires_at,
    )


@router.post("/redeem", response_model=TokenResponse)
def pair_redeem(body: PairRedeemRequest, db: Session = Depends(get_db)) -> Any:
    """Exchange a pairing code for a normal JWT session — unauthenticated.

    This endpoint mints credentials without a Bearer token, so it sits under
    the strict per-IP rate limit and the consecutive-failure lockout
    (``middleware.rate_limit``). The code itself is the credential: ~40 bits
    of entropy, single-use, 10-minute TTL.

    Failure semantics: unknown codes → 404; expired or already-redeemed
    codes → 410 (``device_pairings`` rows persist as the audit trail, so a
    replayed code is distinguished from one that never existed).
    """
    if not _effective_secret_key():
        raise HTTPException(status_code=500, detail="Server not configured for auth")

    # Validate before consuming: a rejected device_name must not burn the
    # single-use code.
    device_name = body.device_name.strip()
    if not device_name:
        raise HTTPException(status_code=422, detail="device_name must not be blank")

    # Lazy sweeps — no background job: stale pairing rows and expired
    # refresh-token rows are bounded by touching them on this path.
    purge_expired_pairings(db)
    purge_expired_tokens(db)

    pairing, consumed_now = redeem_pairing_code(db, body.code)
    if pairing is None:
        raise HTTPException(status_code=404, detail="Unknown pairing code")
    if not consumed_now:
        # The row exists but the atomic consume lost: already redeemed
        # (replay — possibly a race with the legitimate redeemer) or expired.
        if pairing.redeemed_at is not None:
            raise HTTPException(status_code=410, detail="Pairing code already redeemed")
        raise HTTPException(status_code=410, detail="Pairing code expired")

    # The account the code was minted for must still exist and be active —
    # same rule the refresh endpoint enforces (#2587). No users row → the
    # legacy single-user mode falls back to the JWT-claim defaults.
    user = db.get(User, pairing.user_id)
    account_gone = user is None and db.scalar(select(User.id).limit(1)) is not None
    if account_gone or (user is not None and not user.is_active):
        raise HTTPException(status_code=403, detail="Account disabled")

    username = user.username if user is not None else "user"
    role = user.role.value if user is not None else "admin"

    refresh_token = issue_refresh_token(
        db, user_id=pairing.user_id, username=username, role=role, device_name=device_name
    )
    refresh_payload = verify_token(refresh_token, expected_type=TOKEN_TYPE_REFRESH) or {}

    # Complete the audit record: which device claimed the code and which
    # session family it minted (visible under GET /auth/sessions).
    pairing.device_name = device_name
    pairing.refresh_family_id = refresh_payload.get("fam")
    db.commit()

    return TokenResponse(
        access_token=create_access_token(
            user_id=pairing.user_id,
            username=username,
            role=role,
            family_id=refresh_payload.get("fam"),
        ),
        refresh_token=refresh_token,
    )
