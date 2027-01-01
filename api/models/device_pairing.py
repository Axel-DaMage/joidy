# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later

from datetime import datetime

from database import Base
from sqlalchemy import DateTime, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column


class DevicePairing(Base):
    """One mobile-app pairing attempt for a user (#2741).

    ``POST /auth/pair/start`` (authenticated) creates a *pending* row carrying
    a random single-use ``code``; the mobile app redeems it via
    ``POST /auth/pair/redeem`` (unauthenticated, rate-limited) which fills
    ``device_name``/``redeemed_at``/``refresh_family_id`` and makes the row
    the audit record of which device minted which session.

    Rows are kept after redemption/expiry as the audit trail (no separate
    events table — the telegram_events mechanism was removed with #2739);
    the ``code`` stays stored so a replayed or expired code answers 410
    distinctly from an unknown one (404). ``user_id`` follows the tenancy
    convention (#2593): plain Integer column, no FK.
    """

    __tablename__ = "device_pairings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    user_id: Mapped[int] = mapped_column(Integer, index=True, nullable=False)
    code: Mapped[str] = mapped_column(String(16), unique=True, index=True, nullable=False)
    device_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    # The refresh-token family the redeemed session belongs to — links this
    # pairing to the row surfaced by GET /auth/sessions.
    refresh_family_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime, index=True, nullable=False)
    redeemed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
