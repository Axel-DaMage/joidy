# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Registered user accounts — multi-user identity foundation (#2586, epic #2554)."""

from datetime import datetime
from enum import StrEnum

from database import Base
from sqlalchemy import Boolean, DateTime, Enum, Integer, String, false, func, true
from sqlalchemy.orm import Mapped, mapped_column


class UserRole(StrEnum):
    """Workspace roles — the Notion-style ladder admin / editor / commenter / viewer.

    ``COMMENTER`` is reserved for the comments system (#2575, phase 2) and is
    not assignable through any flow yet; it lives in the enum already so the
    PostgreSQL type does not need an ``ALTER TYPE … ADD VALUE`` migration when
    phase 2 lands.
    """

    ADMIN = "admin"
    EDITOR = "editor"
    COMMENTER = "commenter"
    VIEWER = "viewer"


class User(Base):
    """One row per registered account.

    ``id=1`` is the bootstrap admin: the users-table migration seeds it bound
    to the deployment's ``AUTH_PASSWORD`` credential (username ``"user"``, the
    default the login form and CLI already send), and ``POST /config/setup``
    does the same on first boot — so existing single-user installs keep
    logging in unchanged.

    ``password_hash`` holds the same bcrypt representation as
    ``AUTH_PASSWORD``; an empty value preserves the historical no-password
    dev mode (login accepts any password). ``must_set_password`` marks
    admin-created accounts that still need to choose their own password on
    first entry (#2587). ``is_active`` is the admin-controlled kill switch:
    deactivated accounts are rejected by the ``require_user`` dependency
    (#2587).

    Timestamps are naive UTC, matching the ``DateTime`` columns used across
    the rest of the schema.
    """

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    username: Mapped[str] = mapped_column(String(150), unique=True, index=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    # ``values_callable`` stores the lowercase member *values* in the PG enum
    # type (``admin``/``editor``/``commenter``/``viewer``) — the same literals
    # the JWT ``role`` claim and API payloads carry — rather than SQLAlchemy's
    # default member names (``ADMIN``/...).
    role: Mapped[UserRole] = mapped_column(
        Enum(UserRole, values_callable=lambda role: [member.value for member in role]),
        default=UserRole.VIEWER,
        server_default=UserRole.VIEWER.value,
        nullable=False,
    )
    must_set_password: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false(), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true(), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())
