"""Tests for the auth router (/auth/login, /auth/status).

Uses the FastAPI TestClient via the `client` fixture from conftest.py.
The auth router is excluded from JWT enforcement, so these endpoints are
reachable without a bearer token.
"""

import sys
import types

# Stub sqlite_vec before importing app modules (matches conftest pattern).
if "sqlite_vec" not in sys.modules:
    _stub = types.ModuleType("sqlite_vec")
    _stub.__dict__["load"] = lambda _conn: None
    sys.modules["sqlite_vec"] = _stub

from config import settings
from fastapi.testclient import TestClient
from services.auth_service import TOKEN_TYPE_REFRESH, hash_password, verify_token


def test_login_with_valid_credentials(client: TestClient):
    orig_password = settings.auth_password
    orig_key = settings.secret_key
    try:
        settings.secret_key = "test-secret-key-for-auth-router"
        settings.auth_password = hash_password("s3cret")
        response = client.post("/auth/login", json={"password": "s3cret"})
        assert response.status_code == 200
        data = response.json()
        assert data["token_type"] == "bearer"
        assert "access_token" in data
        assert len(data["access_token"]) > 0
    finally:
        settings.auth_password = orig_password
        settings.secret_key = orig_key


def test_login_with_invalid_credentials(client: TestClient):
    orig_password = settings.auth_password
    orig_key = settings.secret_key
    try:
        settings.secret_key = "test-secret-key-for-auth-router"
        settings.auth_password = hash_password("s3cret")
        response = client.post("/auth/login", json={"password": "wrong"})
        assert response.status_code == 401
        assert response.json()["detail"] == "Invalid credentials"
    finally:
        settings.auth_password = orig_password
        settings.secret_key = orig_key


def test_login_without_password_configured_succeeds(client: TestClient):
    orig_password = settings.auth_password
    orig_key = settings.secret_key
    try:
        settings.secret_key = "test-secret-key-for-auth-router"
        settings.auth_password = ""
        # No password configured → any password is accepted.
        response = client.post("/auth/login", json={"password": "anything"})
        assert response.status_code == 200
        assert "access_token" in response.json()
    finally:
        settings.auth_password = orig_password
        settings.secret_key = orig_key


def test_login_without_secret_key_returns_500(client: TestClient):
    orig_password = settings.auth_password
    orig_key = settings.secret_key
    try:
        settings.secret_key = ""
        settings.auth_password = hash_password("s3cret")
        response = client.post("/auth/login", json={"password": "s3cret"})
        assert response.status_code == 500
        assert response.json()["detail"] == "Server not configured for auth"
    finally:
        settings.auth_password = orig_password
        settings.secret_key = orig_key


def test_auth_status_when_configured(client: TestClient):
    orig_password = settings.auth_password
    orig_key = settings.secret_key
    try:
        settings.secret_key = "test-secret-key-for-auth-router"
        settings.auth_password = hash_password("s3cret")
        response = client.get("/auth/status")
        assert response.status_code == 200
        data = response.json()
        assert data["enabled"] is True
        # has_password must not be exposed (#647)
        assert "has_password" not in data
    finally:
        settings.auth_password = orig_password
        settings.secret_key = orig_key


def test_auth_status_when_not_configured(client: TestClient):
    orig_password = settings.auth_password
    orig_key = settings.secret_key
    try:
        settings.secret_key = ""
        settings.auth_password = ""
        response = client.get("/auth/status")
        assert response.status_code == 200
        data = response.json()
        assert data["enabled"] is False
        # has_password must not be exposed (#647)
        assert "has_password" not in data
    finally:
        settings.auth_password = orig_password
        settings.secret_key = orig_key


def test_login_returns_valid_token(client: TestClient):
    orig_password = settings.auth_password
    orig_key = settings.secret_key
    try:
        settings.secret_key = "test-secret-key-for-auth-router"
        settings.auth_password = hash_password("s3cret")
        response = client.post("/auth/login", json={"password": "s3cret", "username": "alice"})
        assert response.status_code == 200
        token = response.json()["access_token"]
        # The token should be verifiable with the same secret.
        from services.auth_service import get_current_user_id

        assert get_current_user_id(token) == 1
    finally:
        settings.auth_password = orig_password
        settings.secret_key = orig_key


def test_placeholder_secret_key_disables_auth(client: TestClient):
    """Regression for #1393: the .env.example placeholder must count as unset —
    /auth/status reports disabled and /auth/login refuses to issue a JWT."""
    orig_password = settings.auth_password
    orig_key = settings.secret_key
    try:
        settings.secret_key = "change_this_to_a_random_secret_key"
        settings.auth_password = hash_password("s3cret")
        status_response = client.get("/auth/status")
        assert status_response.status_code == 200
        assert status_response.json()["enabled"] is False
        response = client.post("/auth/login", json={"password": "s3cret"})
        assert response.status_code == 500
        assert "access_token" not in response.json()
    finally:
        settings.auth_password = orig_password
        settings.secret_key = orig_key


def test_login_rejects_query_param_credentials(client: TestClient):
    """Credentials must not be accepted via query params (#647)."""
    orig_password = settings.auth_password
    orig_key = settings.secret_key
    try:
        settings.secret_key = "test-secret-key-for-auth-router"
        settings.auth_password = hash_password("s3cret")
        # Sending password as a query param with no body → 422 (missing body)
        response = client.post("/auth/login?password=s3cret")
        assert response.status_code == 422
    finally:
        settings.auth_password = orig_password
        settings.secret_key = orig_key


def test_login_returns_refresh_token(client: TestClient):
    """Login returns an access + refresh token pair (#1285)."""
    orig_password = settings.auth_password
    orig_key = settings.secret_key
    try:
        settings.secret_key = "test-secret-key-for-auth-router"
        settings.auth_password = hash_password("s3cret")
        response = client.post("/auth/login", json={"password": "s3cret"})
        assert response.status_code == 200
        data = response.json()
        assert "refresh_token" in data
        # The refresh token must verify as typ=refresh, not access.
        payload = verify_token(data["refresh_token"], expected_type=TOKEN_TYPE_REFRESH)
        assert payload is not None
        assert payload["sub"] == "1"
    finally:
        settings.auth_password = orig_password
        settings.secret_key = orig_key


def test_refresh_returns_rotated_token_pair(client: TestClient):
    """POST /auth/refresh exchanges a refresh token for a new pair (#1285)."""
    orig_password = settings.auth_password
    orig_key = settings.secret_key
    try:
        settings.secret_key = "test-secret-key-for-auth-router"
        settings.auth_password = hash_password("s3cret")
        login = client.post("/auth/login", json={"password": "s3cret"}).json()

        response = client.post("/auth/refresh", json={"refresh_token": login["refresh_token"]})
        assert response.status_code == 200
        data = response.json()
        assert data["token_type"] == "bearer"
        # New access token verifies and authenticates as user 1.
        from services.auth_service import get_current_user_id

        assert get_current_user_id(data["access_token"]) == 1
        # Rotation: the new refresh token differs from the presented one.
        assert data["refresh_token"] != login["refresh_token"]
        assert verify_token(data["refresh_token"], expected_type=TOKEN_TYPE_REFRESH) is not None
    finally:
        settings.auth_password = orig_password
        settings.secret_key = orig_key


def test_refresh_rejects_access_token(client: TestClient):
    """An access token (typ=access) cannot be used as a refresh token."""
    orig_password = settings.auth_password
    orig_key = settings.secret_key
    try:
        settings.secret_key = "test-secret-key-for-auth-router"
        settings.auth_password = hash_password("s3cret")
        login = client.post("/auth/login", json={"password": "s3cret"}).json()

        response = client.post("/auth/refresh", json={"refresh_token": login["access_token"]})
        assert response.status_code == 401
    finally:
        settings.auth_password = orig_password
        settings.secret_key = orig_key


def test_refresh_rejects_garbage_token(client: TestClient):
    orig_key = settings.secret_key
    try:
        settings.secret_key = "test-secret-key-for-auth-router"
        response = client.post("/auth/refresh", json={"refresh_token": "not.a.jwt"})
        assert response.status_code == 401
    finally:
        settings.secret_key = orig_key


def test_refresh_rejects_expired_refresh_token(client: TestClient):
    from datetime import UTC, datetime, timedelta

    import jwt
    from services.auth_service import ALGORITHM, AUDIENCE, ISSUER

    orig_key = settings.secret_key
    try:
        settings.secret_key = "test-secret-key-for-auth-router"
        expired = jwt.encode(
            {
                "sub": "1",
                "typ": TOKEN_TYPE_REFRESH,
                "iss": ISSUER,
                "aud": AUDIENCE,
                "iat": datetime.now(UTC) - timedelta(days=10),
                "exp": datetime.now(UTC) - timedelta(days=3),
            },
            settings.secret_key,
            algorithm=ALGORITHM,
        )
        response = client.post("/auth/refresh", json={"refresh_token": expired})
        assert response.status_code == 401
    finally:
        settings.secret_key = orig_key


# ---------------------------------------------------------------------------
# #2586 — username → users-row resolution
# ---------------------------------------------------------------------------


def test_login_resolves_users_row_by_username(client: TestClient, db_session):
    """A matching users row authenticates against its own password_hash and
    the issued tokens carry the row's id/username/role (#2586)."""
    from models.user import User, UserRole

    user = User(
        username="alice",
        password_hash=hash_password("alice-pw"),
        role=UserRole.EDITOR,
    )
    db_session.add(user)
    db_session.commit()

    orig_key = settings.secret_key
    orig_password = settings.auth_password
    try:
        settings.secret_key = "test-secret-key-for-auth-router"
        settings.auth_password = hash_password("admin-pw")
        response = client.post("/auth/login", json={"username": "alice", "password": "alice-pw"})
        assert response.status_code == 200
        data = response.json()

        access = verify_token(data["access_token"])
        assert access is not None
        assert access["sub"] == str(user.id)
        assert access["username"] == "alice"
        assert access["role"] == "editor"

        refresh = verify_token(data["refresh_token"], expected_type=TOKEN_TYPE_REFRESH)
        assert refresh is not None
        assert refresh["sub"] == str(user.id)
        assert refresh["role"] == "editor"
    finally:
        settings.auth_password = orig_password
        settings.secret_key = orig_key


def test_login_users_row_rejects_wrong_password(client: TestClient, db_session):
    """The row's password_hash is authoritative — a password matching the
    legacy AUTH_PASSWORD but not the row's hash must be rejected."""
    from models.user import User, UserRole

    db_session.add(
        User(
            username="bob",
            password_hash=hash_password("bob-pw"),
            role=UserRole.VIEWER,
        )
    )
    db_session.commit()

    orig_key = settings.secret_key
    orig_password = settings.auth_password
    try:
        settings.secret_key = "test-secret-key-for-auth-router"
        settings.auth_password = hash_password("admin-pw")
        # AUTH_PASSWORD's plaintext does not authenticate alice's account.
        response = client.post("/auth/login", json={"username": "bob", "password": "admin-pw"})
        assert response.status_code == 401
    finally:
        settings.auth_password = orig_password
        settings.secret_key = orig_key


def test_login_unknown_username_falls_back_to_auth_password(client: TestClient):
    """Transitional path (#2586): no matching users row → the request still
    verifies against the AUTH_PASSWORD env credential and mints tokens for
    the bootstrap admin (user_id=1, role=admin), as the single-user contract
    always did."""
    orig_key = settings.secret_key
    orig_password = settings.auth_password
    try:
        settings.secret_key = "test-secret-key-for-auth-router"
        settings.auth_password = hash_password("s3cret")
        response = client.post("/auth/login", json={"username": "nobody", "password": "s3cret"})
        assert response.status_code == 200
        payload = verify_token(response.json()["access_token"])
        assert payload is not None
        assert payload["sub"] == "1"
        assert payload["username"] == "nobody"
        assert payload["role"] == "admin"
    finally:
        settings.auth_password = orig_password
        settings.secret_key = orig_key


def test_refresh_reissues_current_role_from_users_row(client: TestClient, db_session):
    """Rotation reads the users row so a role change propagates to the new
    access token without waiting for re-login (#2586)."""
    from models.user import User, UserRole

    user = User(
        username="carol",
        password_hash=hash_password("carol-pw"),
        role=UserRole.VIEWER,
    )
    db_session.add(user)
    db_session.commit()

    orig_key = settings.secret_key
    orig_password = settings.auth_password
    try:
        settings.secret_key = "test-secret-key-for-auth-router"
        login = client.post("/auth/login", json={"username": "carol", "password": "carol-pw"}).json()

        # Promote the account between login and refresh.
        user.role = UserRole.EDITOR
        db_session.commit()

        response = client.post("/auth/refresh", json={"refresh_token": login["refresh_token"]})
        assert response.status_code == 200
        access = verify_token(response.json()["access_token"])
        assert access is not None
        assert access["role"] == "editor"
        assert access["username"] == "carol"
    finally:
        settings.auth_password = orig_password
        settings.secret_key = orig_key


# ---------------------------------------------------------------------------
# #2587 — deactivated / deleted accounts must not authenticate or renew sessions
# ---------------------------------------------------------------------------


def test_login_rejects_deactivated_user(client: TestClient, db_session):
    """A deactivated account cannot log in even with the correct password (#2587).

    The is_active check runs after password verification so a wrong password
    on a disabled account stays an indistinguishable 401 (no existence oracle).
    """
    from models.user import User, UserRole

    db_session.add(
        User(
            username="offuser",
            password_hash=hash_password("off-pw"),
            role=UserRole.VIEWER,
            is_active=False,
        )
    )
    db_session.commit()

    orig_key = settings.secret_key
    orig_password = settings.auth_password
    try:
        settings.secret_key = "test-secret-key-for-auth-router"
        settings.auth_password = hash_password("admin-pw")
        response = client.post("/auth/login", json={"username": "offuser", "password": "off-pw"})
        assert response.status_code == 403
        assert response.json()["detail"] == "Account disabled"
        # Wrong password on the same disabled account → plain 401, no oracle.
        response = client.post("/auth/login", json={"username": "offuser", "password": "nope"})
        assert response.status_code == 401
    finally:
        settings.auth_password = orig_password
        settings.secret_key = orig_key


def test_login_rejects_deactivated_first_entry_user(client: TestClient, db_session):
    """An admin-created account (empty password_hash) deactivated before first
    entry cannot log in either — the any-password door is closed by is_active."""
    from models.user import User, UserRole

    db_session.add(
        User(
            username="offinvite",
            password_hash="",
            role=UserRole.VIEWER,
            must_set_password=True,
            is_active=False,
        )
    )
    db_session.commit()

    orig_key = settings.secret_key
    try:
        settings.secret_key = "test-secret-key-for-auth-router"
        response = client.post("/auth/login", json={"username": "offinvite", "password": "anything"})
        assert response.status_code == 403
        assert "access_token" not in response.json()
    finally:
        settings.secret_key = orig_key


def test_refresh_rejects_deactivated_user(client: TestClient, db_session):
    """A session minted before deactivation must not rotate, and the whole
    refresh-token family is revoked so the presented token dies too (#2587)."""
    from models.refresh_token import RefreshToken
    from models.user import User, UserRole
    from sqlalchemy import select

    user = User(
        username="deac",
        password_hash=hash_password("deac-pw"),
        role=UserRole.VIEWER,
    )
    db_session.add(user)
    db_session.commit()

    orig_key = settings.secret_key
    try:
        settings.secret_key = "test-secret-key-for-auth-router"
        login = client.post("/auth/login", json={"username": "deac", "password": "deac-pw"})
        assert login.status_code == 200
        refresh_token = login.json()["refresh_token"]

        user.is_active = False
        db_session.commit()

        response = client.post("/auth/refresh", json={"refresh_token": refresh_token})
        assert response.status_code == 401

        rows = db_session.execute(select(RefreshToken).where(RefreshToken.user_id == user.id)).scalars().all()
        assert rows
        assert all(row.revoked_at is not None for row in rows)
    finally:
        settings.secret_key = orig_key


def test_refresh_rejects_deleted_user(client: TestClient, db_session):
    """A deleted account's refresh token must not fall back to the JWT claims
    (#2587). A second row keeps the users table non-empty so the missing row is
    unambiguously a deletion, not the legacy unseeded mode."""
    from models.refresh_token import RefreshToken
    from models.user import User, UserRole
    from sqlalchemy import select

    target = User(
        username="ghostuser",
        password_hash=hash_password("ghost-pw"),
        role=UserRole.VIEWER,
    )
    db_session.add(target)
    db_session.add(User(username="survivor", password_hash="", role=UserRole.VIEWER))
    db_session.commit()

    orig_key = settings.secret_key
    try:
        settings.secret_key = "test-secret-key-for-auth-router"
        login = client.post("/auth/login", json={"username": "ghostuser", "password": "ghost-pw"})
        assert login.status_code == 200
        refresh_token = login.json()["refresh_token"]

        target_id = target.id
        db_session.delete(target)
        db_session.commit()

        response = client.post("/auth/refresh", json={"refresh_token": refresh_token})
        assert response.status_code == 401

        rows = db_session.execute(select(RefreshToken).where(RefreshToken.user_id == target_id)).scalars().all()
        assert rows
        assert all(row.revoked_at is not None for row in rows)
    finally:
        settings.secret_key = orig_key
