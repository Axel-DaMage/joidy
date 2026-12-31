"""Per-user tenancy tests for the integrations & KV-settings domain (#2594).

Covers the cross-user isolation contracts this issue introduces:
``integration_tokens`` per ``(user_id, provider)``, the
``user_settings:{user_id}:*`` namespace in ``system_config``, per-user
``github_repos``/``github_events`` scoping, multi-secret webhook
attribution, and the ``telegram_user_links`` sender→account map.
"""

import hashlib
import hmac
import json

import pytest
from database import get_db
from fastapi.testclient import TestClient
from main import app
from models.config import SystemConfig
from models.github import GitHubEvent, GitHubRepo
from models.integration_token import IntegrationToken
from models.note import Note
from models.sync_state import SyncState
from models.telegram_user_link import TelegramUserLink
from services import github_service as ghs
from services import integration_token_service as its
from services import kv_settings, telegram_service
from services.auth_service import create_access_token

# Non-loopback peer: the dev auth bypass answers user 1 for loopback
# clients unconditionally, so tenancy tests must authenticate via a real
# JWT from a routable-looking address (same pattern as test_auth_loopback).
_NON_LOOPBACK_PEER = ("203.0.113.10", 4002)


@pytest.fixture
def user_client(db_session):
    """Factory: an authenticated TestClient acting as the given joidy user.

    Only ``get_db`` is overridden — requests exercise the real
    ``get_current_user`` dependency with a minted JWT, so cross-user
    assertions can't be masked by a dependency override shared between
    clients.
    """

    def override_get_db():
        yield db_session

    original = dict(app.dependency_overrides)
    app.dependency_overrides[get_db] = override_get_db
    try:

        def _make(user_id: int) -> TestClient:
            token = create_access_token(user_id, f"user{user_id}")
            return TestClient(
                app,
                client=_NON_LOOPBACK_PEER,
                headers={"Authorization": f"Bearer {token}"},
            )

        yield _make
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(original)


# ── KV namespacing ──────────────────────────────────────────────────────


def test_kv_settings_namespaced_per_user(db_session):
    kv_settings.set(db_session, 1, "alarms", "one")
    kv_settings.set(db_session, 2, "alarms", "two")

    keys = {r.key for r in db_session.query(SystemConfig).all()}
    assert "user_settings:1:alarms" in keys
    assert "user_settings:2:alarms" in keys
    assert "user_settings:alarms" not in keys

    assert kv_settings.get(db_session, 1, "alarms") == "one"
    assert kv_settings.get(db_session, 2, "alarms") == "two"
    assert kv_settings.get(db_session, 3, "alarms") is None


def test_kv_settings_legacy_fallback_is_bootstrap_only(db_session):
    """Pre-#2594 ``user_settings:{key}`` rows belong to user 1 — other users
    must not inherit the legacy blob."""
    db_session.add(SystemConfig(key="user_settings:legacy", value="old"))
    db_session.commit()

    assert kv_settings.get(db_session, 1, "legacy") == "old"
    assert kv_settings.get(db_session, 2, "legacy") is None


def test_user_settings_endpoint_scoped_per_user(user_client, db_session):
    c1, c2 = user_client(1), user_client(2)
    resp = c1.put("/user-settings/alarms", json={"value": [1, 2]})
    assert resp.status_code == 200

    # The same key on the other tenancy is unset, not leaked.
    assert c2.get("/user-settings/alarms").json()["value"] is None

    row = db_session.query(SystemConfig).filter(SystemConfig.key == "user_settings:1:alarms").first()
    assert row is not None and json.loads(row.value) == [1, 2]


# ── integration_tokens ─────────────────────────────────────────────────


def test_integration_tokens_isolated_per_user(db_session):
    its.store_tokens(db_session, its.PROVIDER_STRAVA, access_token="t1", user_id=1)
    its.store_tokens(db_session, its.PROVIDER_STRAVA, access_token="t2", user_id=2)

    rows = db_session.query(IntegrationToken).filter(IntegrationToken.provider == its.PROVIDER_STRAVA).all()
    assert len(rows) == 2
    assert its.get_stored_token(db_session, its.PROVIDER_STRAVA, 1).access_token == "t1"
    assert its.get_stored_token(db_session, its.PROVIDER_STRAVA, 2).access_token == "t2"
    assert its.get_stored_token(db_session, its.PROVIDER_STRAVA, 3) is None


def test_get_token_by_account_resolves_owner(db_session):
    """Webhook deliveries learn only the provider-side id — it must map back
    to the owning tenant."""
    its.store_tokens(db_session, its.PROVIDER_STRAVA, access_token="t2", account_id="ath-2", user_id=2)
    row = its.get_token_by_account(db_session, its.PROVIDER_STRAVA, "ath-2")
    assert row is not None and row.user_id == 2
    assert its.get_token_by_account(db_session, its.PROVIDER_STRAVA, "ath-9") is None


def test_resolve_github_token_prefers_user_grant(db_session, monkeypatch):
    import config

    monkeypatch.setattr(config.settings, "github_token", "env-token")
    its.store_tokens(db_session, its.PROVIDER_GITHUB, access_token="u2-token", user_id=2)

    # The stored grant wins for its owner; everyone else falls back to env.
    assert ghs.resolve_github_token(db_session, 2) == "u2-token"
    assert ghs.resolve_github_token(db_session, 1) == "env-token"
    assert ghs.resolve_github_token(db_session, 3) == "env-token"


# ── github repos / events / webhook ─────────────────────────────────────


def _add_repo(db, user_id: int, full_name: str, secret: str | None = None) -> GitHubRepo:
    repo = GitHubRepo(
        user_id=user_id,
        name=full_name.split("/")[-1],
        full_name=full_name,
        url=f"https://github.com/{full_name}",
        webhook_secret=secret,
    )
    db.add(repo)
    db.commit()
    db.refresh(repo)
    return repo


def test_same_repo_tracked_per_user(user_client, db_session):
    """Two tenants may track the same upstream repo; each sees only their row."""
    _add_repo(db_session, 1, "org/shared")
    _add_repo(db_session, 2, "org/shared")

    r1 = user_client(1).get("/integrations/github/repos/db")
    r2 = user_client(2).get("/integrations/github/repos/db")
    assert r1.status_code == 200 and r2.status_code == 200
    assert [r["full_name"] for r in r1.json()["repos"]] == ["org/shared"]
    assert [r["full_name"] for r in r2.json()["repos"]] == ["org/shared"]
    assert r1.json()["repos"][0]["id"] != r2.json()["repos"][0]["id"]


def _signed_webhook(client, secret: str, payload: dict, event: str = "issues"):
    body = json.dumps(payload).encode()
    sig = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return client.post(
        "/integrations/github/webhook",
        content=body,
        headers={
            "Content-Type": "application/json",
            "X-GitHub-Event": event,
            "X-Hub-Signature-256": sig,
        },
    )


def test_webhook_attributes_event_to_secret_owner(client, db_session):
    """When two users track the same repo, the matching per-repo secret
    decides which tenancy the delivery lands in (#2594)."""
    _add_repo(db_session, 1, "org/shared", secret="secret-u1")
    repo2 = _add_repo(db_session, 2, "org/shared", secret="secret-u2")

    payload = {
        "repository": {"full_name": "org/shared"},
        "sender": {"login": "alice", "id": 42},
        "action": "opened",
        "issue": {"number": 7, "id": 9001},
    }
    resp = _signed_webhook(client, "secret-u2", payload)
    assert resp.status_code == 200
    assert resp.json()["status"] == "received"

    events = db_session.query(GitHubEvent).all()
    assert len(events) == 1
    assert events[0].user_id == 2
    assert events[0].repo_id == repo2.id


def test_webhook_rejects_unknown_signature(client, db_session):
    _add_repo(db_session, 1, "org/repo", secret="secret-u1")

    payload = {"repository": {"full_name": "org/repo"}, "action": "opened"}
    resp = _signed_webhook(client, "wrong-secret", payload)
    assert resp.status_code == 401


# ── telegram links ──────────────────────────────────────────────────────


def test_telegram_link_claim_and_routing(db_session):
    link = telegram_service.create_link_code(db_session, 2)
    assert link.link_code and len(link.link_code) == 8

    claimed = telegram_service.claim_link_code(db_session, link.link_code, telegram_user_id=555, chat_id=777)
    assert claimed is not None
    assert claimed.telegram_user_id == 555
    assert claimed.chat_id == 777

    # The sender now maps to user 2's account and outbound chat.
    assert telegram_service.get_link_by_telegram_id(db_session, 555).user_id == 2
    assert telegram_service.chat_id_for_user(db_session, 2) == 777

    # Codes are single-use; a second claim of the cleared code fails.
    assert telegram_service.claim_link_code(db_session, "DEADBEEF", 999, 999) is None

    assert telegram_service.delete_link(db_session, 2) is True
    assert telegram_service.get_link_by_telegram_id(db_session, 555) is None


def test_telegram_link_code_is_single_pending_per_user(db_session):
    first = telegram_service.create_link_code(db_session, 2)
    first_code = first.link_code
    second = telegram_service.create_link_code(db_session, 2)
    # Minting again replaces the previous unclaimed code.
    pending = (
        db_session.query(TelegramUserLink)
        .filter(TelegramUserLink.user_id == 2, TelegramUserLink.telegram_user_id.is_(None))
        .all()
    )
    assert len(pending) == 1
    assert second.link_code != first_code


def test_telegram_link_endpoints(user_client, db_session):
    c2 = user_client(2)
    resp = c2.get("/telegram/link")
    assert resp.status_code == 200 and resp.json()["linked"] is False

    resp = c2.post("/telegram/link")
    assert resp.status_code == 200
    code = resp.json()["code"]

    claimed = telegram_service.claim_link_code(db_session, code, 4242, 555)
    assert claimed is not None and claimed.user_id == 2

    resp = c2.get("/telegram/link")
    assert resp.json()["linked"] is True

    resp = c2.delete("/telegram/link")
    assert resp.status_code == 200 and resp.json()["linked"] is False


# ── sync conflicts ──────────────────────────────────────────────────────


def test_sync_conflicts_scoped_per_user(user_client, db_session):
    n1 = Note(title="a", content="x", source="obsidian")
    n2 = Note(title="b", content="y", source="obsidian")
    db_session.add_all([n1, n2])
    db_session.commit()
    db_session.add(SyncState(note_id=n1.id, user_id=1, conflict=True))
    db_session.add(SyncState(note_id=n2.id, user_id=2, conflict=True))
    db_session.commit()

    r1 = user_client(1).get("/sync/conflicts").json()
    r2 = user_client(2).get("/sync/conflicts").json()
    assert r1["count"] == 1 and r1["conflicts"][0]["note_id"] == n1.id
    assert r2["count"] == 1 and r2["conflicts"][0]["note_id"] == n2.id
