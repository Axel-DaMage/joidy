"""Refresh-token persistence: rotation tracking + reuse detection (#1457).

``POST /auth/login`` calls :func:`issue_refresh_token` with no family to
start a session; ``POST /auth/refresh`` calls :func:`rotate_refresh_token`,
which atomically consumes the presented ``jti`` and mints its successor in
the same family. Presenting an already-consumed ``jti`` is a replay — a
racing client or a stolen credential — so the whole family is revoked and
the request fails closed with 401.
"""

import logging
import secrets
from datetime import UTC, datetime, timedelta
from typing import cast

from config import settings
from models.refresh_token import RefreshToken
from models.user import User
from services.auth_service import create_refresh_token
from sqlalchemy import delete, func, select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)


class RefreshTokenError(Exception):
    """Base class for refresh-token rotation failures (all map to HTTP 401)."""


class RefreshTokenInvalid(RefreshTokenError):
    """The presented jti is unknown, revoked or expired."""


class RefreshTokenReuse(RefreshTokenError):
    """A consumed jti was presented again — theft signal; family revoked."""


def _now() -> datetime:
    """Naive UTC now, matching the ``DateTime`` columns used by the schema."""
    return datetime.now(UTC).replace(tzinfo=None)


def issue_refresh_token(
    db: Session,
    user_id: int,
    username: str,
    family_id: str | None = None,
    role: str = "admin",
    device_name: str | None = None,
) -> str:
    """Mint a refresh token and register its ``jti`` in ``refresh_tokens``.

    ``family_id=None`` starts a new family (login); passing the consumed
    token's family continues the rotation chain. The same ``jti``/``family``
    go into the JWT claims (``jti``/``fam``) and the row, so the database —
    not the token — is the source of truth at redemption time. ``role`` is
    the account's users-table role (#2586). ``device_name`` labels the
    session's origin device for the sessions API — set by the pairing flow
    (#2741), carried across rotations.
    """
    jti = secrets.token_urlsafe(16)
    family = family_id or secrets.token_urlsafe(16)
    now = _now()
    token = create_refresh_token(user_id, username, jti=jti, family_id=family, role=role)
    db.add(
        RefreshToken(
            jti=jti,
            family_id=family,
            user_id=user_id,
            username=username or "",
            device_name=device_name,
            issued_at=now,
            expires_at=now + timedelta(days=settings.refresh_token_expire_days),
        )
    )
    db.commit()
    return token


def rotate_refresh_token(db: Session, jti: str) -> str:
    """Consume ``jti`` and mint its successor in the same family.

    The consume is a conditional ``UPDATE ... WHERE consumed_at IS NULL`` so
    two concurrent presentations of the same token cannot both redeem: the
    loser's statement matches zero rows and falls into the reuse path below,
    revoking the family — fail closed by design.

    Raises :class:`RefreshTokenInvalid` for unknown/revoked/expired jtis and
    :class:`RefreshTokenReuse` after revoking the family on replay.
    """
    now = _now()
    consumed = cast(
        CursorResult,
        db.execute(
            update(RefreshToken)
            .where(
                RefreshToken.jti == jti,
                RefreshToken.consumed_at.is_(None),
                RefreshToken.revoked_at.is_(None),
                RefreshToken.expires_at > now,
            )
            .values(consumed_at=now)
        ),
    )
    if consumed.rowcount == 1:
        consumed_row = db.query(RefreshToken).filter_by(jti=jti).one()
        # The successor carries the account's *current* role from the users
        # table — a role change propagates to rotated tokens instead of
        # freezing at login time (#2586). No row → ``admin`` (the legacy
        # single-user default).
        user = db.get(User, consumed_row.user_id)
        role = user.role.value if user is not None else "admin"
        return issue_refresh_token(
            db,
            consumed_row.user_id,
            consumed_row.username,
            consumed_row.family_id,
            role=role,
            device_name=consumed_row.device_name,
        )

    row = db.query(RefreshToken).filter_by(jti=jti).first()
    if row is None or row.revoked_at is not None:
        # Unknown jti (pre-#1457 token, forged, or family already killed) or
        # an explicitly revoked one — plain rejection, nothing left to do.
        raise RefreshTokenInvalid("unknown or revoked refresh token")
    if row.consumed_at is not None:
        # The jti exists and was already redeemed: replay. Assume theft and
        # revoke the whole family — both the attacker's copy and every token
        # derived from this chain die together.
        db.execute(
            update(RefreshToken)
            .where(RefreshToken.family_id == row.family_id, RefreshToken.revoked_at.is_(None))
            .values(revoked_at=now)
        )
        db.commit()
        logger.warning(
            "refresh-token reuse detected (user=%s family=%s) — family revoked",
            row.user_id,
            row.family_id,
        )
        raise RefreshTokenReuse("consumed refresh token presented again")
    # Row exists, unconsumed, but the atomic UPDATE matched 0 rows — only
    # expiry remains (expires_at <= now).
    raise RefreshTokenInvalid("expired refresh token")


def revoke_family_by_jti(db: Session, jti: str) -> bool:
    """Revoke the whole family containing ``jti`` (logout). True if it existed."""
    row = db.query(RefreshToken).filter_by(jti=jti).first()
    if row is None:
        return False
    db.execute(
        update(RefreshToken)
        .where(RefreshToken.family_id == row.family_id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=_now())
    )
    db.commit()
    return True


def _aware_utc(dt: datetime) -> datetime:
    """Reattach UTC to a naive ``DateTime`` column value.

    Columns store UTC instants without tzinfo; serializing them naive makes
    clients parse the ISO string as *local* time, shifting every timestamp
    by the viewer's UTC offset (#2730).
    """
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


def list_families(db: Session, user_id: int) -> list[dict]:
    """Return ``user_id``'s live token families for the sessions API (#2588).

    A family counts as live while at least one of its rows is neither revoked
    nor expired — revocation always marks the whole family, so per-row checks
    still report families all-or-nothing. Each entry aggregates the family's
    rows: ``first_seen_at`` is the family's first ``issued_at`` (the login
    that started it), ``last_active_at`` the latest ``issued_at`` (the last
    rotation), and ``expires_at`` the furthest expiry still claimable. All
    timestamps come back tz-aware UTC so API consumers parse them correctly.
    """
    now = _now()
    rows = db.execute(
        select(
            RefreshToken.family_id,
            func.min(RefreshToken.issued_at),
            func.max(RefreshToken.issued_at),
            func.max(RefreshToken.expires_at),
            # Sessions minted via pairing carry the device label on every
            # family row (rotations inherit it, #2741); browser logins leave
            # it NULL. max() picks it up without extra grouping keys.
            func.max(RefreshToken.device_name),
        )
        .where(
            RefreshToken.user_id == user_id,
            RefreshToken.revoked_at.is_(None),
            RefreshToken.expires_at > now,
        )
        .group_by(RefreshToken.family_id)
        .order_by(func.max(RefreshToken.issued_at).desc())
    ).all()
    return [
        {
            "family_id": family_id,
            "first_seen_at": _aware_utc(first_seen_at),
            "last_active_at": _aware_utc(last_active_at),
            "expires_at": _aware_utc(expires_at),
            "device_name": device_name,
        }
        for family_id, first_seen_at, last_active_at, expires_at, device_name in rows
    ]


def revoke_by_family_id(db: Session, family_id: str, user_id: int) -> bool:
    """Revoke the whole family ``family_id`` — but only when ``user_id`` owns it.

    The ownership check is part of the lookup, so a caller cannot distinguish
    "family does not exist" from "family belongs to another user" — the
    endpoint maps both to the same 404 (#2588's no-enumeration rule). True
    when a matching family existed (whether or not it was still live).
    """
    owned = (
        db.execute(
            select(RefreshToken.id)
            .where(
                RefreshToken.family_id == family_id,
                RefreshToken.user_id == user_id,
            )
            .limit(1)
        ).first()
        is not None
    )
    if not owned:
        return False
    db.execute(
        update(RefreshToken)
        .where(
            RefreshToken.family_id == family_id,
            RefreshToken.user_id == user_id,
            RefreshToken.revoked_at.is_(None),
        )
        .values(revoked_at=_now())
    )
    db.commit()
    return True


def revoke_all_for_user(db: Session, user_id: int, keep_family_id: str | None = None) -> int:
    """Revoke every family of ``user_id`` (deactivation/deletion #2587, admin revocation #2588).

    ``keep_family_id`` spares one family — the caller's own session when a
    user bulk-revokes their *other* logins (#2730). Returns the number of
    distinct sessions (families) marked — rotation can leave several token
    rows inside one family, while already-revoked rows are skipped so
    re-running is idempotent.
    """
    stmt = select(RefreshToken.family_id).where(
        RefreshToken.user_id == user_id,
        RefreshToken.revoked_at.is_(None),
    )
    if keep_family_id is not None:
        stmt = stmt.where(RefreshToken.family_id != keep_family_id)
    family_ids = {row[0] for row in db.execute(stmt).all()}
    if not family_ids:
        return 0
    update_stmt = (
        update(RefreshToken)
        .where(
            RefreshToken.user_id == user_id,
            RefreshToken.revoked_at.is_(None),
        )
        .values(revoked_at=_now())
    )
    if keep_family_id is not None:
        update_stmt = update_stmt.where(RefreshToken.family_id != keep_family_id)
    db.execute(update_stmt)
    db.commit()
    return len(family_ids)


def purge_expired_tokens(db: Session) -> int:
    """Delete rows past ``expires_at``; called lazily from login/refresh.

    Consumed-but-unexpired rows are kept on purpose: their ``consumed_at``
    marker is what makes replay detection work for the token's full JWT
    lifetime.
    """
    result = cast(
        CursorResult,
        db.execute(delete(RefreshToken).where(RefreshToken.expires_at < _now())),
    )
    db.commit()
    return result.rowcount or 0
