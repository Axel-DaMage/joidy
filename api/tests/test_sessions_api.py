# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Tests for the sessions API (#2588, epic #2554).

Covers:
- ``GET /auth/sessions``: lists the caller's live refresh-token families with
  first-seen/last-active/expiry and the ``current`` flag resolved from the
  access token's ``fam`` claim; scoped to the JWT's ``sub`` — other users'
  sessions are never listed.
- ``DELETE /auth/sessions/{family_id}``: self-service revocation that kills
  the whole rotation family; foreign/nonexistent families both 404 (no
  enumeration).
- ``DELETE /users/{id}/sessions``: admin-only mass revocation; non-admins and
  JWTs with no users row fail closed with the canonical 401/403 auth errors.
"""

import sys
import types
from datetime import UTC, datetime, timedelta

# Stub sqlite_vec before importing app modules (matches conftest pattern).
if "sqlite_vec" not in sys.modules:
    _stub = types.ModuleType("sqlite_vec")
    _stub.__dict__["load"] = lambda _conn: None
    sys.modules["sqlite_vec"] = _stub

from config import settings
from fastapi.testclient import TestClient
from models.refresh_token import RefreshToken
from models.user import User, UserRole
from services.auth_service import (
    TOKEN_TYPE_REFRESH,
    create_access_token,
    hash_password,
    verify_token,
)


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _seed_token(db, *, user_id: int, family_id: str, jti: str, username: str = "user") -> RefreshToken:
    """Insert a live refresh-token row directly (a foreign user's session)."""
    row = RefreshToken(
        jti=jti,
        family_id=family_id,
        user_id=user_id,
        username=username,
        issued_at=_now(),
        expires_at=_now() + timedelta(days=30),
    )
    db.add(row)
    db.commit()
    return row


def _login(client: TestClient, username: str = "user") -> dict:
    response = client.post("/auth/login", json={"username": username, "password": "s3cret"})
    assert response.status_code == 200
    data: dict = response.json()
    return data


def _family_of(token: str) -> str:
    payload = verify_token(token, expected_type=TOKEN_TYPE_REFRESH)
    assert payload is not None
    fam: str = payload["fam"]
    return fam


# ---------------------------------------------------------------------------
# GET /auth/sessions
# ---------------------------------------------------------------------------


def test_list_sessions_empty(client: TestClient):
    response = client.get("/auth/sessions")
    assert response.status_code == 200
    assert response.json() == {"sessions": []}


def test_list_sessions_marks_current_family(client: TestClient):
    """Login starts a family; its access token's ``fam`` claim flags the
    matching session as ``current`` in the listing."""
    orig_password = settings.auth_password
    orig_key = settings.secret_key
    try:
        settings.secret_key = "test-secret-key-for-sessions"
        settings.auth_password = hash_password("s3cret")
        login = _login(client)

        response = client.get(
            "/auth/sessions",
            headers={"Authorization": f"Bearer {login['access_token']}"},
        )
        assert response.status_code == 200
        sessions = response.json()["sessions"]
        assert len(sessions) == 1
        session = sessions[0]
        assert session["family_id"] == _family_of(login["refresh_token"])
        assert session["current"] is True
        assert session["first_seen_at"] is not None
        assert session["last_active_at"] is not None
        assert session["expires_at"] is not None
    finally:
        settings.auth_password = orig_password
        settings.secret_key = orig_key


def test_list_sessions_flags_only_callers_family(client: TestClient):
    """Two logins → two families; the access token marks only its own."""
    orig_password = settings.auth_password
    orig_key = settings.secret_key
    try:
        settings.secret_key = "test-secret-key-for-sessions"
        settings.auth_password = hash_password("s3cret")
        first = _login(client)
        second = _login(client)

        response = client.get(
            "/auth/sessions",
            headers={"Authorization": f"Bearer {first['access_token']}"},
        )
        sessions = {s["family_id"]: s for s in response.json()["sessions"]}
        assert len(sessions) == 2
        assert sessions[_family_of(first["refresh_token"])]["current"] is True
        assert sessions[_family_of(second["refresh_token"])]["current"] is False
    finally:
        settings.auth_password = orig_password
        settings.secret_key = orig_key


def test_list_sessions_scoped_to_current_user(client: TestClient, db_session):
    """Families owned by other users are never listed (no enumeration)."""
    _seed_token(db_session, user_id=1, family_id="fam-mine", jti="jti-mine")
    _seed_token(db_session, user_id=2, family_id="fam-other", jti="jti-other", username="bob")

    response = client.get("/auth/sessions")
    assert response.status_code == 200
    sessions = response.json()["sessions"]
    assert [s["family_id"] for s in sessions] == ["fam-mine"]


def test_list_sessions_hides_revoked_and_expired(client: TestClient, db_session):
    live = _seed_token(db_session, user_id=1, family_id="fam-live", jti="jti-live")
    revoked = _seed_token(db_session, user_id=1, family_id="fam-dead", jti="jti-dead")
    revoked.revoked_at = _now()
    expired = _seed_token(db_session, user_id=1, family_id="fam-old", jti="jti-old")
    expired.expires_at = _now() - timedelta(hours=1)
    db_session.commit()
    assert live.revoked_at is None

    response = client.get("/auth/sessions")
    assert [s["family_id"] for s in response.json()["sessions"]] == ["fam-live"]


def test_list_sessions_requires_auth(client_no_auth: TestClient):
    assert client_no_auth.get("/auth/sessions").status_code == 401
    assert client_no_auth.delete("/auth/sessions/whatever").status_code == 401
    assert client_no_auth.delete("/auth/sessions/others").status_code == 401


def test_list_sessions_timestamps_carry_utc_offset(client: TestClient, db_session):
    """Naive ISO datetimes parse as *local* time in JS — every session
    timestamp must serialize with an explicit offset (#2730)."""
    _seed_token(db_session, user_id=1, family_id="fam-tz", jti="jti-tz")

    response = client.get("/auth/sessions")
    assert response.status_code == 200
    session = response.json()["sessions"][0]
    for field in ("first_seen_at", "last_active_at", "expires_at"):
        # Pydantic emits UTC-aware datetimes with a ``Z`` suffix.
        assert session[field].endswith("Z"), session[field]


# ---------------------------------------------------------------------------
# DELETE /auth/sessions/others
# ---------------------------------------------------------------------------


def test_revoke_others_keeps_current_family(client: TestClient):
    """Bulk self-revocation kills every family but the caller's own (#2730)."""
    orig_password = settings.auth_password
    orig_key = settings.secret_key
    try:
        settings.secret_key = "test-secret-key-for-sessions"
        settings.auth_password = hash_password("s3cret")
        mine = _login(client)
        other = _login(client)
        third = _login(client)

        response = client.delete(
            "/auth/sessions/others",
            headers={"Authorization": f"Bearer {mine['access_token']}"},
        )
        assert response.status_code == 200
        assert response.json()["revoked"] == 2

        remaining = client.get(
            "/auth/sessions",
            headers={"Authorization": f"Bearer {mine['access_token']}"},
        ).json()["sessions"]
        assert [s["family_id"] for s in remaining] == [_family_of(mine["refresh_token"])]
        assert remaining[0]["current"] is True

        # The spared session still refreshes; the revoked ones are dead.
        rotated = client.post("/auth/refresh", json={"refresh_token": mine["refresh_token"]})
        assert rotated.status_code == 200
        assert client.post("/auth/refresh", json={"refresh_token": other["refresh_token"]}).status_code == 401
        assert client.post("/auth/refresh", json={"refresh_token": third["refresh_token"]}).status_code == 401
    finally:
        settings.auth_password = orig_password
        settings.secret_key = orig_key


def test_revoke_others_without_other_sessions(client: TestClient, db_session):
    """Only the caller's family exists → nothing to revoke, still 200."""
    _seed_token(db_session, user_id=1, family_id="fam-only", jti="jti-only")
    token = create_access_token(user_id=1, username="user", family_id="fam-only")

    response = client.delete(
        "/auth/sessions/others",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200
    assert response.json()["revoked"] == 0


def test_revoke_others_does_not_touch_other_users(client: TestClient, db_session):
    """Bulk self-revocation is scoped to the caller — foreign families survive,
    and the family named by the token's ``fam`` claim is the one spared."""
    foreign = _seed_token(db_session, user_id=2, family_id="fam-foreign", jti="jti-foreign", username="bob")
    kept = _seed_token(db_session, user_id=1, family_id="fam-mine-a", jti="jti-mine-a")
    dropped = _seed_token(db_session, user_id=1, family_id="fam-mine-b", jti="jti-mine-b")
    token = create_access_token(user_id=1, username="user", family_id="fam-mine-a")

    response = client.delete(
        "/auth/sessions/others",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200
    assert response.json()["revoked"] == 1

    db_session.refresh(foreign)
    db_session.refresh(kept)
    db_session.refresh(dropped)
    assert foreign.revoked_at is None
    assert kept.revoked_at is None
    assert dropped.revoked_at is not None


# ---------------------------------------------------------------------------
# DELETE /auth/sessions/{family_id}
# ---------------------------------------------------------------------------


def test_revoke_session_kills_whole_family(client: TestClient):
    """Revoking a family invalidates the current refresh token AND every
    rotated descendant — the same mechanism as reuse detection (#1457)."""
    orig_password = settings.auth_password
    orig_key = settings.secret_key
    try:
        settings.secret_key = "test-secret-key-for-sessions"
        settings.auth_password = hash_password("s3cret")
        login = _login(client)
        # Rotate once so the family holds two rows (consumed + successor).
        rotated = client.post("/auth/refresh", json={"refresh_token": login["refresh_token"]})
        assert rotated.status_code == 200
        rotated_refresh = rotated.json()["refresh_token"]
        rotated_access = rotated.json()["access_token"]
        family_id = _family_of(rotated_refresh)

        listed = client.get("/auth/sessions", headers={"Authorization": f"Bearer {rotated_access}"}).json()["sessions"]
        assert listed[0]["family_id"] == family_id
        assert listed[0]["current"] is True

        response = client.delete(f"/auth/sessions/{family_id}")
        assert response.status_code == 200
        assert response.json()["status"] == "ok"

        # Both generations of the family are dead.
        assert client.post("/auth/refresh", json={"refresh_token": rotated_refresh}).status_code == 401
        assert client.post("/auth/refresh", json={"refresh_token": login["refresh_token"]}).status_code == 401
        # And the family no longer shows up as an active session.
        assert client.get("/auth/sessions").json()["sessions"] == []
    finally:
        settings.auth_password = orig_password
        settings.secret_key = orig_key


def test_revoke_session_unknown_family_404(client: TestClient):
    response = client.delete("/auth/sessions/no-such-family")
    assert response.status_code == 404


def test_revoke_session_other_users_family_404(client: TestClient, db_session):
    """A family owned by user 2 cannot be revoked by user 1 — same 404 as a
    nonexistent family, and the foreign session survives untouched."""
    foreign = _seed_token(db_session, user_id=2, family_id="fam-other", jti="jti-other", username="bob")

    response = client.delete("/auth/sessions/fam-other")
    assert response.status_code == 404
    db_session.refresh(foreign)
    assert foreign.revoked_at is None


# ---------------------------------------------------------------------------
# DELETE /users/{id}/sessions (admin)
# ---------------------------------------------------------------------------


def test_admin_revoke_all_sessions(client: TestClient, db_session):
    """An admin revokes every session of a target user in one call."""
    # id=1 is forced: the auth dependency resolves this caller to user 1 (the
    # `client` fixture override), and savepoint rollback does not reset the
    # id sequence, so autoincrement would not land on 1.
    db_session.add(User(id=1, username="root", password_hash="x", role=UserRole.ADMIN))
    db_session.commit()
    target_one = _seed_token(db_session, user_id=7, family_id="fam-t1", jti="jti-t1", username="vic")
    target_two = _seed_token(db_session, user_id=7, family_id="fam-t2", jti="jti-t2", username="vic")
    target_two_rotated = _seed_token(db_session, user_id=7, family_id="fam-t2", jti="jti-t2-rotated", username="vic")
    admin_own = _seed_token(db_session, user_id=1, family_id="fam-admin", jti="jti-admin")

    response = client.delete("/users/7/sessions")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert response.json()["revoked"] == 2

    db_session.refresh(target_one)
    db_session.refresh(target_two)
    db_session.refresh(target_two_rotated)
    db_session.refresh(admin_own)
    assert target_one.revoked_at is not None
    assert target_two.revoked_at is not None
    assert target_two_rotated.revoked_at is not None
    # Only the target's families die — the admin's own session is untouched.
    assert admin_own.revoked_at is None


def test_admin_revoke_unknown_user_is_idempotent(client: TestClient, db_session):
    """Leftover tokens of a since-deleted account must remain revocable — a
    missing users row reports revoked: 0 rather than 404."""
    db_session.add(User(id=1, username="root", password_hash="x", role=UserRole.ADMIN))
    db_session.commit()

    response = client.delete("/users/999/sessions")
    assert response.status_code == 200
    assert response.json()["revoked"] == 0


def test_admin_revoke_denied_for_non_admin(client: TestClient, db_session):
    """A non-admin account fails closed with 403 — no session data leaks."""
    db_session.add(User(id=1, username="view", password_hash="x", role=UserRole.VIEWER))
    db_session.commit()
    target = _seed_token(db_session, user_id=7, family_id="fam-t", jti="jti-t", username="vic")

    response = client.delete("/users/7/sessions")
    assert response.status_code == 403
    db_session.refresh(target)
    assert target.revoked_at is None


def test_admin_revoke_denied_without_users_row(client: TestClient):
    """No users row for the caller (e.g. un-seeded dev bypass) → fail closed."""
    assert client.delete("/users/7/sessions").status_code == 401


def test_admin_revoke_requires_auth(client_no_auth: TestClient):
    assert client_no_auth.delete("/users/7/sessions").status_code == 401


def test_admin_revoke_scoped_per_user(client: TestClient, db_session, monkeypatch):
    """A non-admin caller cannot pass the admin gate even when their JWT user
    differs from the target."""
    monkeypatch.setattr(settings, "auth_password", hash_password("s3cret"))
    monkeypatch.setattr(settings, "secret_key", "test-secret-key-for-sessions")
    db_session.add(User(id=2, username="view", password_hash="x", role=UserRole.VIEWER))
    db_session.commit()
    token = create_access_token(user_id=2, username="view", role=UserRole.VIEWER.value)

    response = client.delete("/users/7/sessions", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 403
