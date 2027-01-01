# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Tests for the device pairing API (#2741, epic #2733).

Covers ``POST /auth/pair/start`` (JWT, single pending code per user),
``POST /auth/pair/redeem`` (unauthenticated, strict rate limit + failure
lockout, single-use, 404/410 failure semantics) and
``GET /auth/pair/status`` (Settings polling). The redeemed session must carry
the device label into ``GET /auth/sessions`` via refresh_tokens.device_name.
"""

import sys
import types
from datetime import UTC, datetime, timedelta

# Stub sqlite_vec before importing app modules (matches conftest pattern).
if "sqlite_vec" not in sys.modules:
    _stub = types.ModuleType("sqlite_vec")
    _stub.__dict__["load"] = lambda _conn: None
    sys.modules["sqlite_vec"] = _stub

import pytest
from config import settings
from fastapi.testclient import TestClient
from middleware.rate_limit import _default_limiter
from models.device_pairing import DevicePairing
from models.refresh_token import RefreshToken
from models.user import User, UserRole
from services.auth_service import TOKEN_TYPE_ACCESS, verify_token

_TEST_SECRET = "test-secret-key-for-pairing"


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _seed_pairing(
    db,
    *,
    user_id: int = 1,
    code: str = "ABCDEFGH",
    expires_in: timedelta | None = None,
    redeemed: bool = False,
) -> DevicePairing:
    """Insert a pairing row directly (expired/redeemed states can't be minted)."""
    row = DevicePairing(
        user_id=user_id,
        code=code,
        device_name="seeded" if redeemed else None,
        expires_at=_now() + (expires_in if expires_in is not None else timedelta(minutes=10)),
        redeemed_at=_now() if redeemed else None,
    )
    db.add(row)
    db.commit()
    return row


def _start(client: TestClient) -> dict:
    response = client.post("/auth/pair/start")
    assert response.status_code == 200, response.text
    data: dict = response.json()
    return data


def _redeem(client: TestClient, code: str, device_name: str = "Pixel 9"):
    return client.post("/auth/pair/redeem", json={"code": code, "device_name": device_name})


@pytest.fixture
def _secret(monkeypatch):
    monkeypatch.setattr(settings, "secret_key", _TEST_SECRET)


@pytest.fixture(autouse=True)
def _clean_limiter_state():
    """Reset the shared default limiter's lockout/window state per test.

    ``_login_attempts`` survives monkeypatch teardown (it mutates the dict,
    not the attribute), so a lockout earned here would leak a 429 into the
    next redeem test on the same worker.
    """
    _default_limiter._login_attempts.clear()
    _default_limiter._user_windows.clear()
    yield
    _default_limiter._login_attempts.clear()
    _default_limiter._user_windows.clear()


# ── POST /auth/pair/start ────────────────────────────────────────────────────


@pytest.mark.usefixtures("_secret")
def test_start_mints_unambiguous_code(client: TestClient):
    data = _start(client)
    assert len(data["code"]) == 8
    # Alphabet excludes ambiguous characters (no 0/O, 1/I/L).
    assert set(data["code"]) <= set("ABCDEFGHJKLMNPQRSTUVWXYZ23456789")
    assert 0 < data["expires_in"] <= 600


@pytest.mark.usefixtures("_secret")
def test_start_replaces_pending_code(client: TestClient, db_session):
    first = _start(client)
    second = _start(client)
    assert first["code"] != second["code"]

    # One pending code per user: the superseded code is gone (404, not 410 —
    # the row was deleted, never redeemed).
    assert _redeem(client, first["code"]).status_code == 404

    pending = db_session.query(DevicePairing).filter(DevicePairing.redeemed_at.is_(None)).all()
    assert len(pending) == 1
    assert pending[0].code == second["code"]


@pytest.mark.usefixtures("_secret")
def test_start_requires_auth(client_no_auth: TestClient):
    response = client_no_auth.post("/auth/pair/start")
    assert response.status_code == 401


@pytest.mark.usefixtures("_secret")
def test_status_requires_auth(client_no_auth: TestClient):
    response = client_no_auth.get("/auth/pair/status")
    assert response.status_code == 401


# ── GET /auth/pair/status ────────────────────────────────────────────────────


@pytest.mark.usefixtures("_secret")
def test_status_reports_pending_then_redeemed(client: TestClient):
    response = client.get("/auth/pair/status")
    assert response.status_code == 200
    assert response.json()["pending"] is False

    data = _start(client)
    response = client.get("/auth/pair/status")
    assert response.status_code == 200
    status = response.json()
    assert status["pending"] is True
    assert status["code"] == data["code"]
    assert status["expires_in"] > 0

    assert _redeem(client, data["code"]).status_code == 200
    status = client.get("/auth/pair/status").json()
    assert status["pending"] is False


# ── POST /auth/pair/redeem ───────────────────────────────────────────────────


@pytest.mark.usefixtures("_secret")
def test_redeem_returns_working_tokens(client: TestClient, db_session):
    code = _start(client)["code"]
    response = _redeem(client, code, "Pixel 9")
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["token_type"] == "bearer"

    payload = verify_token(data["access_token"], expected_type=TOKEN_TYPE_ACCESS)
    assert payload is not None
    assert payload["sub"] == "1"
    # Same shape as /auth/login: the access token carries the session family.
    assert payload.get("fam")

    # The refresh token is registered server-side with the device label.
    row = db_session.query(RefreshToken).filter(RefreshToken.family_id == payload["fam"]).one()
    assert row.device_name == "Pixel 9"
    # And the pairing row is the audit record linking device → family.
    pairing = db_session.query(DevicePairing).filter(DevicePairing.code == code).one()
    assert pairing.redeemed_at is not None
    assert pairing.device_name == "Pixel 9"
    assert pairing.refresh_family_id == payload["fam"]


@pytest.mark.usefixtures("_secret")
def test_redeem_rejects_replay(client: TestClient):
    code = _start(client)["code"]
    assert _redeem(client, code).status_code == 200
    # Single-use: re-presenting the same code fails with 410, not 404 —
    # the audit row persists so replays are distinguishable from unknowns.
    response = _redeem(client, code)
    assert response.status_code == 410
    assert "redeemed" in response.json()["detail"]


@pytest.mark.usefixtures("_secret")
def test_redeem_unknown_code_404(client: TestClient):
    response = _redeem(client, "ZZZZZZZZ")
    assert response.status_code == 404


@pytest.mark.usefixtures("_secret")
def test_redeem_expired_code_410(client: TestClient, db_session):
    # Expired by one second — inside the purge margin so the row survives the
    # lazy sweep and the client still gets a precise 410 rather than 404.
    _seed_pairing(db_session, code="EXPIRED1", expires_in=timedelta(seconds=-1))
    response = _redeem(client, "expired1")  # codes normalize to uppercase
    assert response.status_code == 410
    assert "expired" in response.json()["detail"]


@pytest.mark.usefixtures("_secret")
def test_redeem_purges_long_expired_rows(client: TestClient, db_session):
    # Past expires_at by more than the TTL margin → swept on redeem → 404.
    _seed_pairing(db_session, code="DEADCODE", expires_in=timedelta(minutes=-20))
    assert _redeem(client, "DEADCODE").status_code == 404
    assert db_session.query(DevicePairing).filter(DevicePairing.code == "DEADCODE").first() is None


@pytest.mark.usefixtures("_secret")
def test_redeem_rejects_blank_device_name(client: TestClient):
    code = _start(client)["code"]
    response = _redeem(client, code, "   ")
    assert response.status_code == 422


@pytest.mark.usefixtures("_secret")
def test_redeem_rejects_deactivated_account(client: TestClient, db_session):
    user = User(id=1, username="user", password_hash="", role=UserRole.ADMIN, is_active=False)
    db_session.add(user)
    db_session.commit()
    code = _start(client)["code"]
    response = _redeem(client, code)
    assert response.status_code == 403


@pytest.mark.usefixtures("_secret")
def test_redeem_uses_users_row_identity(client: TestClient, db_session):
    user = User(id=1, username="axel", password_hash="", role=UserRole.EDITOR, is_active=True)
    db_session.add(user)
    db_session.commit()
    code = _start(client)["code"]
    data = _redeem(client, code).json()
    payload = verify_token(data["access_token"], expected_type=TOKEN_TYPE_ACCESS)
    assert payload is not None
    assert payload["username"] == "axel"
    assert payload["role"] == "editor"


@pytest.mark.usefixtures("_secret")
def test_redeem_without_secret_key_returns_500(client: TestClient, monkeypatch):
    monkeypatch.setattr(settings, "secret_key", "")
    assert _redeem(client, "ABCDEFGH").status_code == 500


# ── Sessions listing shows the paired device ─────────────────────────────────


@pytest.mark.usefixtures("_secret")
def test_paired_session_visible_with_device_name(client: TestClient):
    code = _start(client)["code"]
    assert _redeem(client, code, "Pixel 9").status_code == 200
    sessions = client.get("/auth/sessions").json()["sessions"]
    assert len(sessions) == 1
    assert sessions[0]["device_name"] == "Pixel 9"


# ── Rate limiting + lockout on the unauthenticated mint endpoint ─────────────


@pytest.mark.usefixtures("_secret")
def test_redeem_is_strict_rate_limited(client: TestClient, monkeypatch):
    monkeypatch.setattr(_default_limiter, "strict_requests_per_minute", 3)
    _default_limiter._user_windows.clear()
    results = [_redeem(client, "ZZZZZZZZ").status_code for _ in range(4)]
    assert results[:3] == [404, 404, 404]
    assert results[3] == 429


@pytest.mark.usefixtures("_secret")
def test_redeem_failures_trigger_lockout(client: TestClient, monkeypatch):
    monkeypatch.setattr(_default_limiter, "login_max_failures", 3)
    monkeypatch.setattr(_default_limiter, "login_lockout_base_seconds", 60.0)
    _default_limiter._login_attempts.clear()
    for _ in range(3):
        assert _redeem(client, "ZZZZZZZZ").status_code == 404
    # Next request is locked out before it reaches the endpoint.
    assert _redeem(client, "ZZZZZZZZ").status_code == 429


@pytest.mark.usefixtures("_secret")
def test_redeem_ignores_bearer_spoofed_bucket(client: TestClient, monkeypatch):
    """Strict-path bucketing is per peer IP: forged Bearer headers cannot
    escape the redeem quota (#1276 contract, extended in #2741)."""
    monkeypatch.setattr(_default_limiter, "strict_requests_per_minute", 2)
    _default_limiter._user_windows.clear()
    statuses = [
        client.post(
            "/auth/pair/redeem",
            json={"code": "ZZZZZZZZ", "device_name": "x"},
            headers={"Authorization": f"Bearer forged-{i}"},
        ).status_code
        for i in range(3)
    ]
    assert statuses == [404, 404, 429]
