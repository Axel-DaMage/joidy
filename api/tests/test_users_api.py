# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later

"""User CRUD API + admin gating + self-service profile (#2587, epic #2554).

Covers:
- ``require_admin``/``require_user``: 401 without a token, 403 for
  authenticated non-admins on admin routes, 403 for deactivated accounts.
- Admin CRUD: list, create (first-entry state), patch role/is_active,
  delete — including the last-active-admin protection.
- Self-service: ``GET/PATCH /users/me``, ``POST /users/me/password`` —
  including the first-entry flow (empty hash + ``must_set_password``) and
  the bootstrap-admin ``AUTH_PASSWORD`` .env sync.

The autouse fixture below sets ``settings.auth_password`` so every request
runs the real JWT path: a Bearer token is mandatory (the loopback dev bypass
only applies while no password is configured). ``client``'s
``get_current_user`` override does NOT cover ``get_current_user_obj`` — the
dependency ``require_user``/``require_admin`` build on — so tokens are
minted for real via ``create_access_token``.
"""

import pytest
from config import settings
from fastapi.testclient import TestClient
from main import app
from models.refresh_token import RefreshToken
from models.user import User, UserRole
from services.auth_service import (
    create_access_token,
    get_current_user,
    get_current_user_or_internal,
    hash_password,
    verify_password,
    verify_token,
)
from services.env_file import get_persisted
from sqlalchemy import select
from sqlalchemy.orm import Session


@pytest.fixture(autouse=True)
def _auth_password_configured(monkeypatch):
    """Force the real Bearer-token path for every test in this module."""
    monkeypatch.setattr(settings, "auth_password", hash_password("env-admin-pw"))


def _mk_user(
    db_session,
    username: str,
    role: UserRole = UserRole.VIEWER,
    password: str = "pw",
    **kwargs,
) -> User:
    user = User(
        username=username,
        password_hash=hash_password(password) if password else "",
        role=role,
        **kwargs,
    )
    db_session.add(user)
    db_session.commit()
    return user


def _headers(user: User) -> dict:
    token = create_access_token(user_id=user.id, username=user.username, role=user.role.value)
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def admin(db_session) -> User:
    return _mk_user(db_session, "admin1", role=UserRole.ADMIN)


# ── Auth & role enforcement ──────────────────────────────────────────────────


def test_users_endpoints_require_authentication(client: TestClient):
    assert client.get("/users").status_code == 401
    assert client.post("/users", json={"username": "abc"}).status_code == 401
    assert client.patch("/users/2", json={}).status_code == 401
    assert client.delete("/users/2").status_code == 401
    assert client.get("/users/me").status_code == 401


def test_admin_routes_reject_non_admin(client: TestClient, db_session, admin):
    viewer = _mk_user(db_session, "viewer1", role=UserRole.VIEWER)
    headers = _headers(viewer)
    assert client.get("/users", headers=headers).status_code == 403
    assert client.post("/users", json={"username": "abc"}, headers=headers).status_code == 403
    assert client.patch("/users/2", json={}, headers=headers).status_code == 403
    assert client.delete("/users/2", headers=headers).status_code == 403


def test_editor_and_commenter_are_not_admins(client: TestClient, db_session, admin):
    for role in (UserRole.EDITOR, UserRole.COMMENTER):
        user = _mk_user(db_session, f"u-{role.value}", role=role)
        assert client.get("/users", headers=_headers(user)).status_code == 403


def test_deactivated_account_is_rejected(client: TestClient, db_session, admin):
    user = _mk_user(db_session, "off1", is_active=False)
    assert client.get("/users/me", headers=_headers(user)).status_code == 403
    assert client.get("/users", headers=_headers(user)).status_code == 403


# ── Admin CRUD ───────────────────────────────────────────────────────────────


def test_list_users(client: TestClient, db_session, admin):
    _mk_user(db_session, "v1")
    _mk_user(db_session, "e1", role=UserRole.EDITOR)
    response = client.get("/users", headers=_headers(admin))
    assert response.status_code == 200
    body = response.json()
    usernames = {u["username"] for u in body}
    assert {"admin1", "v1", "e1"} <= usernames
    for entry in body:
        assert {"id", "username", "role", "is_active", "must_set_password"} <= set(entry)
        assert "password" not in entry and "password_hash" not in entry


def test_create_user_first_entry_state(client: TestClient, db_session, admin):
    response = client.post(
        "/users",
        json={"username": "newbie", "role": "editor"},
        headers=_headers(admin),
    )
    assert response.status_code == 201
    data = response.json()
    assert data["username"] == "newbie"
    assert data["role"] == "editor"
    assert data["is_active"] is True
    assert data["must_set_password"] is True
    assert "password" not in data


def test_created_user_logs_in_independently(client: TestClient, db_session, admin):
    """Acceptance: an admin-created account authenticates on its own."""
    created = client.post("/users", json={"username": "solo"}, headers=_headers(admin)).json()

    login = client.post("/auth/login", json={"username": "solo", "password": "whatever"})
    assert login.status_code == 200
    payload = verify_token(login.json()["access_token"])
    assert payload is not None
    assert payload["sub"] == str(created["id"])
    assert payload["username"] == "solo"
    assert payload["role"] == "viewer"


def test_create_user_duplicate_username_409(client: TestClient, db_session, admin):
    _mk_user(db_session, "taken")
    response = client.post("/users", json={"username": "taken"}, headers=_headers(admin))
    assert response.status_code == 409


def test_create_user_invalid_username_422(client: TestClient, admin):
    assert client.post("/users", json={"username": "no spaces allowed"}, headers=_headers(admin)).status_code == 422
    assert client.post("/users", json={"username": "ab"}, headers=_headers(admin)).status_code == 422
    assert client.post("/users", json={"username": "_bad"}, headers=_headers(admin)).status_code == 422


def test_create_user_invalid_role_422(client: TestClient, admin):
    response = client.post(
        "/users",
        json={"username": "abc", "role": "superuser"},
        headers=_headers(admin),
    )
    assert response.status_code == 422


def test_patch_user_role_and_active(client: TestClient, db_session, admin):
    target = _mk_user(db_session, "target1")
    response = client.patch(
        f"/users/{target.id}",
        json={"role": "editor", "is_active": False},
        headers=_headers(admin),
    )
    assert response.status_code == 200
    data = response.json()
    assert data["role"] == "editor"
    assert data["is_active"] is False


def test_patch_user_not_found(client: TestClient, admin):
    assert client.patch("/users/9999", json={"role": "viewer"}, headers=_headers(admin)).status_code == 404
    assert client.delete("/users/9999", headers=_headers(admin)).status_code == 404


def test_delete_user(client: TestClient, db_session, admin):
    target = _mk_user(db_session, "gone")
    response = client.delete(f"/users/{target.id}", headers=_headers(admin))
    assert response.status_code == 204
    assert db_session.get(User, target.id) is None


def test_deleted_user_token_stops_working(client: TestClient, db_session, admin):
    target = _mk_user(db_session, "ghost")
    headers = _headers(target)
    client.delete(f"/users/{target.id}", headers=_headers(admin))
    assert client.get("/users/me", headers=headers).status_code == 401


def test_second_admin_can_be_deleted(client: TestClient, db_session, admin):
    other = _mk_user(db_session, "admin2", role=UserRole.ADMIN)
    assert client.delete(f"/users/{other.id}", headers=_headers(admin)).status_code == 204


# ── Session revocation on deactivate/delete (#2587 review) ───────────────────


def _refresh_rows(db_session: Session, user_id: int) -> list[RefreshToken]:
    stmt = select(RefreshToken).where(RefreshToken.user_id == user_id)
    return list(db_session.execute(stmt).scalars().all())


def test_deactivation_revokes_refresh_tokens(client: TestClient, db_session, admin):
    """PATCH is_active=False kills the account's refresh-token families — a
    session minted before deactivation cannot rotate into new tokens (#2587)."""
    target = _mk_user(db_session, "revoke1", password="rev-pw")
    login = client.post("/auth/login", json={"username": "revoke1", "password": "rev-pw"})
    assert login.status_code == 200
    refresh_token = login.json()["refresh_token"]

    response = client.patch(f"/users/{target.id}", json={"is_active": False}, headers=_headers(admin))
    assert response.status_code == 200

    rows = _refresh_rows(db_session, target.id)
    assert rows
    assert all(row.revoked_at is not None for row in rows)
    assert client.post("/auth/refresh", json={"refresh_token": refresh_token}).status_code == 401


def test_delete_revokes_refresh_tokens(client: TestClient, db_session, admin):
    """DELETE /users/{id} revokes the account's refresh-token families so the
    deleted user's sessions die with the row instead of surviving (#2587)."""
    target = _mk_user(db_session, "revoke2", password="rev-pw")
    login = client.post("/auth/login", json={"username": "revoke2", "password": "rev-pw"})
    assert login.status_code == 200
    refresh_token = login.json()["refresh_token"]
    target_id = target.id

    assert client.delete(f"/users/{target_id}", headers=_headers(admin)).status_code == 204

    rows = _refresh_rows(db_session, target_id)
    assert rows
    assert all(row.revoked_at is not None for row in rows)
    assert client.post("/auth/refresh", json={"refresh_token": refresh_token}).status_code == 401


def test_role_change_without_deactivation_keeps_sessions(client: TestClient, db_session, admin):
    """A role-only patch must NOT revoke sessions — only deactivation does."""
    target = _mk_user(db_session, "revoke3", password="rev-pw")
    login = client.post("/auth/login", json={"username": "revoke3", "password": "rev-pw"})
    assert login.status_code == 200

    response = client.patch(f"/users/{target.id}", json={"role": "editor"}, headers=_headers(admin))
    assert response.status_code == 200

    rows = _refresh_rows(db_session, target.id)
    assert rows
    assert all(row.revoked_at is None for row in rows)


# ── Access-token enforcement on get_current_user routes (#2587) ──────────────
#
# ``GET /stats/system`` is gated only by ``get_current_user`` (router-level
# dependency) — it never loads the users row itself, so it is the canary for
# the enforcement now living inside the dependency.


def _run_real_get_current_user():
    """Temporarily lift the ``client`` fixture's ``get_current_user`` overrides
    so a request exercises the real dependency (token verify + users-row check).
    Returns a restore callable."""
    saved = {}
    for dep in (get_current_user, get_current_user_or_internal):
        if dep in app.dependency_overrides:
            saved[dep] = app.dependency_overrides.pop(dep)

    def _restore():
        app.dependency_overrides.update(saved)

    return _restore


def test_deactivated_user_access_token_rejected(client: TestClient, db_session, admin):
    """An access token minted before deactivation dies immediately on routes
    gated only by ``get_current_user`` — the dependency re-checks the users
    row instead of trusting the JWT alone."""
    user = _mk_user(db_session, "stale", password="pw")
    headers = _headers(user)

    restore = _run_real_get_current_user()
    try:
        assert client.get("/stats/system", headers=headers).status_code == 200

        user.is_active = False
        db_session.commit()

        assert client.get("/stats/system", headers=headers).status_code == 403
    finally:
        restore()


def test_deleted_user_access_token_rejected(client: TestClient, db_session, admin):
    """Same enforcement for a deleted account: the JWT remains cryptographically
    valid but the missing users row (with a seeded table) fails closed at 401."""
    user = _mk_user(db_session, "gone2", password="pw")
    headers = _headers(user)

    restore = _run_real_get_current_user()
    try:
        assert client.get("/stats/system", headers=headers).status_code == 200

        db_session.delete(user)
        db_session.commit()

        assert client.get("/stats/system", headers=headers).status_code == 401
    finally:
        restore()


# ── Last-admin protection ────────────────────────────────────────────────────


def test_last_admin_cannot_be_deleted(client: TestClient, admin):
    assert client.delete(f"/users/{admin.id}", headers=_headers(admin)).status_code == 409


def test_last_admin_cannot_be_deactivated(client: TestClient, admin):
    response = client.patch(f"/users/{admin.id}", json={"is_active": False}, headers=_headers(admin))
    assert response.status_code == 409


def test_last_admin_cannot_be_demoted(client: TestClient, admin):
    response = client.patch(f"/users/{admin.id}", json={"role": "viewer"}, headers=_headers(admin))
    assert response.status_code == 409


def test_admin_can_demote_self_when_another_admin_exists(client: TestClient, db_session, admin):
    _mk_user(db_session, "admin2", role=UserRole.ADMIN)
    response = client.patch(f"/users/{admin.id}", json={"role": "viewer"}, headers=_headers(admin))
    assert response.status_code == 200
    assert response.json()["role"] == "viewer"


# ── Self-service ─────────────────────────────────────────────────────────────


def test_get_me(client: TestClient, db_session, admin):
    user = _mk_user(db_session, "me1", role=UserRole.EDITOR)
    response = client.get("/users/me", headers=_headers(user))
    assert response.status_code == 200
    data = response.json()
    assert data["id"] == user.id
    assert data["username"] == "me1"
    assert data["role"] == "editor"


def test_patch_me_username(client: TestClient, db_session, admin):
    user = _mk_user(db_session, "oldname")
    response = client.patch("/users/me", json={"username": "newname"}, headers=_headers(user))
    assert response.status_code == 200
    assert response.json()["username"] == "newname"
    assert user.username == "newname"


def test_patch_me_username_taken_409(client: TestClient, db_session, admin):
    _mk_user(db_session, "claimed")
    user = _mk_user(db_session, "me2")
    response = client.patch("/users/me", json={"username": "claimed"}, headers=_headers(user))
    assert response.status_code == 409


def test_patch_me_cannot_escalate(client: TestClient, db_session, admin):
    """Self-service has no role/is_active slots — unknown fields are refused."""
    user = _mk_user(db_session, "me3")
    assert client.patch("/users/me", json={"role": "admin"}, headers=_headers(user)).status_code == 422
    assert client.patch("/users/me", json={"is_active": True}, headers=_headers(user)).status_code == 422


def test_change_own_password(client: TestClient, db_session, admin):
    user = _mk_user(db_session, "pw1", password="old-pw")
    response = client.post(
        "/users/me/password",
        json={"current_password": "old-pw", "new_password": "new-pw"},
        headers=_headers(user),
    )
    assert response.status_code == 200
    db_session.refresh(user)
    assert verify_password("new-pw", user.password_hash)
    assert user.must_set_password is False

    # The new credential is what login now accepts.
    assert client.post("/auth/login", json={"username": "pw1", "password": "new-pw"}).status_code == 200
    assert client.post("/auth/login", json={"username": "pw1", "password": "old-pw"}).status_code == 401


def test_change_password_requires_current(client: TestClient, db_session, admin):
    user = _mk_user(db_session, "pw2", password="old-pw")
    response = client.post(
        "/users/me/password",
        json={"current_password": "wrong", "new_password": "new-pw"},
        headers=_headers(user),
    )
    assert response.status_code == 403
    db_session.refresh(user)
    assert verify_password("old-pw", user.password_hash)


def test_change_password_min_length(client: TestClient, db_session, admin):
    user = _mk_user(db_session, "pw3", password="old-pw")
    response = client.post(
        "/users/me/password",
        json={"current_password": "old-pw", "new_password": "abc"},
        headers=_headers(user),
    )
    assert response.status_code == 422


def test_first_entry_flow(client: TestClient, db_session, admin):
    """Acceptance: admin-created account sets own username + password on first login."""
    client.post("/users", json={"username": "invite"}, headers=_headers(admin))

    # First entry: log in (empty hash accepts any password), read own state.
    login = client.post("/auth/login", json={"username": "invite", "password": "any"})
    assert login.status_code == 200
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    me = client.get("/users/me", headers=headers)
    assert me.json()["must_set_password"] is True

    # Choose own username + password — completing first entry.
    assert client.patch("/users/me", json={"username": "iren"}, headers=headers).status_code == 200
    response = client.post(
        "/users/me/password",
        json={"new_password": "my-new-pw"},
        headers=headers,
    )
    assert response.status_code == 200
    assert response.json()["must_set_password"] is False

    # Now the real credential is enforced.
    assert client.post("/auth/login", json={"username": "iren", "password": "any"}).status_code == 401
    assert client.post("/auth/login", json={"username": "iren", "password": "my-new-pw"}).status_code == 200


def test_bootstrap_admin_password_syncs_env_file(client: TestClient, db_session, persisted_env):
    """id=1 rotates AUTH_PASSWORD in .env alongside its row (#2587).

    Retires the manual .env flow: the legacy unknown-username login fallback
    keeps authenticating with the *new* credential and the old hash is gone
    from both the users row and the persisted file.
    """
    bootstrap = _mk_user(db_session, "user", role=UserRole.ADMIN, password="old-pw", id=1)

    response = client.post(
        "/users/me/password",
        json={"current_password": "old-pw", "new_password": "fresh-pw"},
        headers=_headers(bootstrap),
    )
    assert response.status_code == 200
    persisted = get_persisted("AUTH_PASSWORD")
    assert persisted and verify_password("fresh-pw", persisted)


def test_non_bootstrap_password_change_does_not_touch_env(client: TestClient, db_session, persisted_env, admin):
    user = _mk_user(db_session, "pw4", password="old-pw")
    response = client.post(
        "/users/me/password",
        json={"current_password": "old-pw", "new_password": "fresh-pw"},
        headers=_headers(user),
    )
    assert response.status_code == 200
    assert get_persisted("AUTH_PASSWORD") == ""
