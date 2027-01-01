# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Device pairing codes for mobile-app onboarding (#2741).

Mirrors the old Telegram ``/link`` code pattern (short unambiguous alphabet,
~10-minute TTL, one pending code per user) against a dedicated
``device_pairings`` table that doubles as the audit trail for which device
minted which session — the previous telegram_events audit channel was
removed with the Telegram integration (#2739).

Security posture: the code is the only credential the unauthenticated
``POST /auth/pair/redeem`` accepts. It is high-entropy (8 chars from a
32-symbol alphabet ≈ 40 bits), single-use (consumed atomically), and
short-lived; the endpoint sits behind the strict per-IP rate limit plus the
consecutive-failure lockout in ``middleware.rate_limit``.
"""

import secrets
from datetime import UTC, datetime, timedelta
from typing import cast

from models.device_pairing import DevicePairing
from sqlalchemy import delete, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm import Session

PAIRING_CODE_TTL_MINUTES = 10
# Human-typable, no ambiguous characters (no 0/O, 1/I/L) — same alphabet the
# retired Telegram link codes used.
_PAIRING_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_PAIRING_CODE_LEN = 8


def _utc_now_naive() -> datetime:
    """Naive UTC now, matching the ``DateTime`` columns used by the schema."""
    return datetime.now(UTC).replace(tzinfo=None)


def create_pairing_code(db: Session, user_id: int) -> DevicePairing:
    """Mint a pending pairing code for ``user_id`` (``POST /auth/pair/start``).

    Replaces any previous pending (unredeemed) row for the user so at most
    one code is live at a time; redeemed rows are kept untouched as the
    pairing audit trail.
    """
    db.query(DevicePairing).filter(
        DevicePairing.user_id == user_id,
        DevicePairing.redeemed_at.is_(None),
    ).delete(synchronize_session=False)
    pairing = DevicePairing(
        user_id=user_id,
        code="".join(secrets.choice(_PAIRING_CODE_ALPHABET) for _ in range(_PAIRING_CODE_LEN)),
        expires_at=_utc_now_naive() + timedelta(minutes=PAIRING_CODE_TTL_MINUTES),
    )
    db.add(pairing)
    db.commit()
    db.refresh(pairing)
    return pairing


def get_pending_pairing(db: Session, user_id: int) -> DevicePairing | None:
    """The user's live pending pairing (``GET /auth/pair/status``).

    Returns the unredeemed row while ``expires_at`` is still in the future;
    expired-but-not-yet-swept rows report as no pending pairing so the
    Settings poll stops counting down instead of showing a dead code.
    """
    pairing = (
        db.query(DevicePairing)
        .filter(
            DevicePairing.user_id == user_id,
            DevicePairing.redeemed_at.is_(None),
        )
        .order_by(DevicePairing.created_at.desc())
        .first()
    )
    if pairing is None or pairing.expires_at <= _utc_now_naive():
        return None
    return pairing


def redeem_pairing_code(db: Session, code: str) -> tuple[DevicePairing | None, bool]:
    """Atomically consume a pending pairing code (``POST /auth/pair/redeem``).

    Returns ``(row, True)`` when this call consumed the code; ``(row, False)``
    or ``(None, False)`` when it did not — the row's ``redeemed_at``/
    ``expires_at`` then tell the router whether to answer 410 (replayed or
    expired) or 404 (unknown). The consume is a conditional
    ``UPDATE ... WHERE redeemed_at IS NULL AND expires_at > now`` so two
    concurrent presentations of the same code cannot both win (single-use is
    enforced at the database, not by read-then-write).
    """
    normalized = (code or "").strip().upper()
    if not normalized:
        return None, False
    now = _utc_now_naive()
    consumed = cast(
        CursorResult,
        db.execute(
            update(DevicePairing)
            .where(
                DevicePairing.code == normalized,
                DevicePairing.redeemed_at.is_(None),
                DevicePairing.expires_at > now,
            )
            .values(redeemed_at=now)
        ),
    )
    if consumed.rowcount == 1:
        db.commit()
        return db.query(DevicePairing).filter(DevicePairing.code == normalized).one(), True
    db.rollback()
    return db.query(DevicePairing).filter(DevicePairing.code == normalized).first(), False


def purge_expired_pairings(db: Session) -> int:
    """Delete unredeemed rows past ``expires_at``; called lazily from redeem.

    Redeemed rows are never purged — they are the audit record. Expired
    pending rows are deleted only after ``expires_at`` has passed by a
    margin, so a just-expired code still answers 410 rather than 404 for a
    while (cleaner failure semantics for the polling UI).
    """
    cutoff = _utc_now_naive() - timedelta(minutes=PAIRING_CODE_TTL_MINUTES)
    result = cast(
        CursorResult,
        db.execute(
            delete(DevicePairing).where(
                DevicePairing.redeemed_at.is_(None),
                DevicePairing.expires_at <= cutoff,
            )
        ),
    )
    db.commit()
    return result.rowcount or 0
