"""E2E tests for POST /config/setup lockdown (#1284, #1292).

Covers the first-boot hardening:
- loopback/gateway-only access — remote and forwarded (spoofable) clients get 403
- a real AUTH_PASSWORD = setup completed (partial-config can't be taken over);
  a pre-written SECRET_KEY alone (install.sh / joidy up / desktop runtime) does
  NOT block first-boot setup
- .env.example placeholder values don't count as configured
- password policy: min 4 chars — simple/common passwords are allowed by
  product decision (the #1284 denylist was removed)
- SECRET_KEY is always minted fresh on success (rotates any placeholder)
"""

import ipaddress
import os

import pytest
import routers.config as config_router
from fastapi.testclient import TestClient
from main import app
from services.env_file import read_env

GOOD_PASSPHRASE = "correct-horse-battery-staple-92"


@pytest.fixture(autouse=True)
def _worker_db_schema(_db_engine):
    """Ensure the schema exists on this xdist worker's database.

    These tests drive the app through a raw ``TestClient`` — ``get_db`` is not
    overridden — so ``SessionLocal`` hits the worker DB directly. The setup
    endpoint now touches ``system_config`` (``provision_vault`` and
    ``ensure_inbox_folder``); without this fixture the tests 500 whenever
    xdist schedules them before any ``db_session`` test has created the
    schema on the same worker.
    """


@pytest.fixture(autouse=True)
def _clean_settings(monkeypatch):
    """Neutralize process-global auth state for this file's tests.

    ``perform_setup`` mutates ``settings.auth_password``/``settings.secret_key``
    on success; without this, values would leak into other tests (and the
    setup-completed guard would see them).
    """
    monkeypatch.setattr(config_router.settings, "auth_password", "")
    monkeypatch.setattr(config_router.settings, "secret_key", "")
    # perform_setup also mutates settings.vault_path and
    # os.environ["JOIDY_VAULT_PATH"] — snapshot both so vault confinement
    # (#1314) keeps seeing the suite root for the rest of the worker.
    monkeypatch.setattr(config_router.settings, "vault_path", config_router.settings.vault_path)
    monkeypatch.setenv("JOIDY_VAULT_PATH", os.environ.get("JOIDY_VAULT_PATH", "/vault"))


def _client(host: str = "127.0.0.1", port: int = 40000) -> TestClient:
    """TestClient whose ASGI ``scope['client']`` simulates a given TCP peer."""
    return TestClient(app, client=(host, port))


# ---------------------------------------------------------------------------
# #1292 — loopback / forwarding restrictions
# ---------------------------------------------------------------------------


def test_setup_rejects_non_loopback_client():
    with _client("203.0.113.10") as c:
        resp = c.post("/config/setup", json={"auth_password": GOOD_PASSPHRASE})
    assert resp.status_code == 403


def test_setup_rejects_lan_client():
    with _client("192.168.1.50") as c:
        resp = c.post("/config/setup", json={"auth_password": GOOD_PASSPHRASE})
    assert resp.status_code == 403


def test_setup_rejects_forwarded_header_spoof():
    """A remote client sending X-Forwarded-For: 127.0.0.1 must not pass.

    uvicorn runs with --forwarded-allow-ips='*', so the reported client would
    be replaced by the forged header — the endpoint refuses forwarded headers
    outright.
    """
    with _client("203.0.113.10") as c:
        resp = c.post(
            "/config/setup",
            json={"auth_password": GOOD_PASSPHRASE},
            headers={"X-Forwarded-For": "127.0.0.1"},
        )
    assert resp.status_code == 403


def test_setup_rejects_forwarded_header_even_from_loopback():
    with _client("127.0.0.1") as c:
        resp = c.post(
            "/config/setup",
            json={"auth_password": GOOD_PASSPHRASE},
            headers={"X-Forwarded-For": "10.0.0.5"},
        )
    assert resp.status_code == 403


def test_setup_rejects_non_ip_client():
    with _client("testclient") as c:
        resp = c.post("/config/setup", json={"auth_password": GOOD_PASSPHRASE})
    assert resp.status_code == 403


def test_setup_accepts_default_gateway_client(monkeypatch):
    """Host-originated traffic through a published container port arrives with
    the bridge gateway as source — it must count as a local client."""
    fake_gateways = {ipaddress.ip_address("172.18.0.1")}
    monkeypatch.setattr(config_router, "_default_gateway_ips", lambda: fake_gateways)
    with _client("172.18.0.1") as c:
        resp = c.post("/config/setup", json={"auth_password": GOOD_PASSPHRASE})
    assert resp.status_code == 200


# ---------------------------------------------------------------------------
# #1292 — "password exists" setup-completed guard
# ---------------------------------------------------------------------------


def test_setup_runs_when_only_secret_key(persisted_env):
    """The installer-generated state: install.sh, `joidy up` and the desktop
    runtime all pre-write a real SECRET_KEY before the wizard runs. That key
    guards no password (auth is disabled without AUTH_PASSWORD), so it must
    NOT block first-boot setup — the old any-key guard 403'd every first
    attempt and stranded users on a dead-end error (#1292 follow-up)."""
    persisted_env.write_text("SECRET_KEY=a-real-secret-key-value\n")
    with _client() as c:
        resp = c.post("/config/setup", json={"auth_password": GOOD_PASSPHRASE})
    assert resp.status_code == 200
    env = read_env()
    assert env["AUTH_PASSWORD"].startswith("$2b$")
    # The pre-existing key is rotated on success (no tokens were ever signed
    # under it — auth was disabled — so rotation is safe).
    assert env["SECRET_KEY"] != "a-real-secret-key-value"


def test_setup_rejects_when_only_auth_password(persisted_env):
    persisted_env.write_text("AUTH_PASSWORD=$2b$04$somebcryptvalue\n")
    with _client() as c:
        resp = c.post("/config/setup", json={"auth_password": GOOD_PASSPHRASE})
    assert resp.status_code == 403
    assert "already completed" in resp.json()["detail"]
    # The login-first message must not strand users in .env surgery.
    assert "log in" in resp.json()["detail"].lower()


def test_setup_rejects_when_auth_password_in_process_env(persisted_env, monkeypatch):
    """AUTH_PASSWORD provided via the process environment (not the .env file)
    must also count as configured — the password-takeover guard covers both
    sources, exactly like pydantic settings precedence requires."""
    monkeypatch.setattr(config_router.settings, "auth_password", "$2b$04$envvarhash")
    with _client() as c:
        resp = c.post("/config/setup", json={"auth_password": GOOD_PASSPHRASE})
    assert resp.status_code == 403


def test_setup_runs_when_secret_key_in_process_env(persisted_env, monkeypatch):
    """A process-env SECRET_KEY without any password is not a completed setup
    either — first boot must stay possible (mirror of the file case)."""
    monkeypatch.setattr(config_router.settings, "secret_key", "env-var-secret")
    with _client() as c:
        resp = c.post("/config/setup", json={"auth_password": GOOD_PASSPHRASE})
    assert resp.status_code == 200
    assert read_env()["AUTH_PASSWORD"].startswith("$2b$")


def test_setup_runs_when_secret_key_is_placeholder(persisted_env):
    """A manual ``cp .env.example .env`` leaves the shipped placeholder — it
    must not count as configured or setup could never run."""
    persisted_env.write_text("SECRET_KEY=change_this_to_a_random_secret_key\n")
    with _client() as c:
        resp = c.post("/config/setup", json={"auth_password": GOOD_PASSPHRASE})
    assert resp.status_code == 200


# ---------------------------------------------------------------------------
# #1284 — password policy
# ---------------------------------------------------------------------------


def test_setup_short_password_400():
    with _client() as c:
        resp = c.post("/config/setup", json={"auth_password": "123"})
    assert resp.status_code == 400


def test_setup_empty_password_400():
    with _client() as c:
        resp = c.post("/config/setup", json={"auth_password": ""})
    assert resp.status_code == 400


@pytest.mark.parametrize(
    "password",
    ["root", "password1234", "PASSWORD1234", "1q2w3e4r5t6y", "administrator", "aaaaaaaaaaaa"],
)
def test_setup_simple_passwords_accepted(persisted_env, password):
    """Product decision: the minimum length (4) is the only hard rule — common
    passwords, classic top-passwords and single-char repeats are all accepted.
    The wizard's strength meter is guidance, never a gate."""
    with _client() as c:
        resp = c.post("/config/setup", json={"auth_password": password})
    assert resp.status_code == 200


# ---------------------------------------------------------------------------
# Successful setup — persistence + secret rotation
# ---------------------------------------------------------------------------


def test_setup_success_200_and_persists(persisted_env):
    with _client() as c:
        resp = c.post(
            "/config/setup",
            json={"auth_password": GOOD_PASSPHRASE, "vault_path": "/tmp/vault"},
        )
    assert resp.status_code == 200
    env = read_env()
    assert env["AUTH_PASSWORD"].startswith("$2b$")  # bcrypt hash, not plaintext
    assert env["JOIDY_VAULT_PATH"] == "/tmp/vault"
    assert env["SECRET_KEY"] and env["SECRET_KEY"] != "change_this_to_a_random_secret_key"
    assert len(env["SECRET_KEY"]) >= 32
    # In-memory settings follow the persisted values.
    assert config_router.settings.secret_key == env["SECRET_KEY"]
    assert config_router.settings.auth_password == env["AUTH_PASSWORD"]


def test_setup_seeds_admin_user_row(persisted_env, db_session):
    """First boot binds the users-table admin (id=1) to the credential just
    persisted (#2586) — the row the users-table migration seeds may exist
    already (empty password_hash) or not, either way setup leaves id=1 as a
    working ``admin`` account named ``user``."""
    from models.user import User, UserRole
    from services.auth_service import verify_password

    with _client() as c:
        resp = c.post("/config/setup", json={"auth_password": GOOD_PASSPHRASE})
    assert resp.status_code == 200

    env_hash = read_env()["AUTH_PASSWORD"]
    user = db_session.get(User, 1)
    assert user is not None
    assert user.username == "user"  # default the login form/CLI already send
    assert user.role == UserRole.ADMIN
    assert user.must_set_password is False
    assert user.password_hash == env_hash
    assert verify_password(GOOD_PASSPHRASE, user.password_hash)


@pytest.mark.real_commit
def test_setup_updates_preseeded_admin_row(persisted_env, db_session):
    """The migration seeds id=1 with an empty hash at API boot (AUTH_PASSWORD
    unset yet); setup must update that row, not fail on it or insert a
    duplicate (#2586). ``real_commit`` because the endpoint's own session runs
    on a different connection and must see the pre-seeded row."""
    from models.user import User

    db_session.add(User(id=1, username="user", password_hash=""))
    db_session.commit()

    with _client() as c:
        resp = c.post("/config/setup", json={"auth_password": GOOD_PASSPHRASE})
    assert resp.status_code == 200

    db_session.expire_all()
    assert db_session.query(User).count() == 1
    user = db_session.get(User, 1)
    assert user.password_hash == read_env()["AUTH_PASSWORD"]


def test_setup_rotates_placeholder_secret_key(persisted_env):
    """Rotation on success: tokens signed under the shipped placeholder (or any
    pre-setup secret) are invalidated by the fresh key."""
    persisted_env.write_text("SECRET_KEY=change_this_to_a_random_secret_key\n")
    with _client() as c:
        resp = c.post("/config/setup", json={"auth_password": GOOD_PASSPHRASE})
    assert resp.status_code == 200
    env = read_env()
    assert env["SECRET_KEY"] != "change_this_to_a_random_secret_key"


def test_setup_second_run_forbidden(persisted_env):
    """Once setup succeeds, a second run must 403 (full-config now exists)."""
    with _client() as c:
        first = c.post("/config/setup", json={"auth_password": GOOD_PASSPHRASE})
        assert first.status_code == 200
        second = c.post("/config/setup", json={"auth_password": "another-strong-passphrase-77"})
        assert second.status_code == 403


# ---------------------------------------------------------------------------
# setup-status — placeholder awareness
# ---------------------------------------------------------------------------


def test_setup_status_placeholder_not_configured(persisted_env):
    persisted_env.write_text("SECRET_KEY=change_this_to_a_random_secret_key\n")
    with _client() as c:
        resp = c.get("/config/setup-status")
    assert resp.status_code == 200
    assert resp.json()["needs_setup"] is True


def test_setup_status_full_config(persisted_env):
    persisted_env.write_text("AUTH_PASSWORD=$2b$04$x\nSECRET_KEY=real-secret\n")
    with _client() as c:
        resp = c.get("/config/setup-status")
    assert resp.status_code == 200
    assert resp.json()["needs_setup"] is False


def test_setup_accepts_deprecated_obsidian_vault_path_key(persisted_env):
    """The deprecated setup body key still reaches JOIDY_VAULT_PATH (#2492)."""
    with _client() as c:
        resp = c.post(
            "/config/setup",
            json={"auth_password": GOOD_PASSPHRASE, "obsidian_vault_path": "/tmp/legacy-vault"},
        )
    assert resp.status_code == 200
    assert read_env()["JOIDY_VAULT_PATH"] == "/tmp/legacy-vault"
