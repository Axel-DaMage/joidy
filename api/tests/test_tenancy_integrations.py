"""Per-user tenancy tests for the integrations & KV-settings domain (#2594).

Covers the cross-user isolation contracts this issue introduces:
``integration_tokens`` per ``(user_id, provider)``, the
``user_settings:{user_id}:*`` namespace in ``system_config``, per-user
``github_repos``/``github_events`` scoping, and multi-secret webhook
attribution.
"""

import hashlib
import hmac
import json
from unittest.mock import AsyncMock, patch

import pytest
from database import get_db
from fastapi import HTTPException
from fastapi.testclient import TestClient
from main import app
from models.config import SystemConfig
from models.github import GitHubEvent, GitHubRepo
from models.integration_token import IntegrationToken
from models.note import Note
from models.sync_state import SyncState
from services import github_service as ghs
from services import integration_token_service as its
from services import kv_settings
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

    # The stored grant wins for its owner; the env credential is the
    # bootstrap user's fallback only — never lent to other tenants.
    assert ghs.resolve_github_token(db_session, 2) == "u2-token"
    assert ghs.resolve_github_token(db_session, 1) == "env-token"
    assert ghs.resolve_github_token(db_session, 3) is None


def test_env_github_token_is_bootstrap_only(db_session, monkeypatch):
    """A tenant without a stored grant gets *no* credential, not the
    deployment's GITHUB_TOKEN — otherwise they could act with the bootstrap
    account's GitHub identity (#2594 security review)."""
    import config

    monkeypatch.setattr(config.settings, "github_token", "env-token")

    assert ghs.resolve_github_token(db_session, 1) == "env-token"
    assert ghs.resolve_github_token(db_session, 2) is None
    assert ghs.resolve_github_token(db_session, 3) is None


def test_github_request_helpers_fail_closed_without_token(monkeypatch):
    """Low-level helpers must not re-inject GITHUB_TOKEN when the resolved
    per-user credential is None — the env fallback decision lives solely in
    ``resolve_github_token`` (#2594 security review)."""
    import config

    monkeypatch.setattr(config.settings, "github_token", "env-token")

    with pytest.raises(HTTPException) as exc:
        ghs._api_headers(None)
    assert exc.value.status_code == 400

    from routers.integrations import github as gh_router

    assert "Authorization" not in gh_router._headers(optional=True, token=None)
    with pytest.raises(HTTPException) as exc2:
        gh_router._headers(token=None)
    assert exc2.value.status_code == 400

    assert gh_router._headers(token="user-grant")["Authorization"] == "Bearer user-grant"


def test_github_orgs_endpoint_refuses_env_token_for_user2(user_client, db_session, monkeypatch):
    """User 2 with no stored grant must not list the bootstrap account's
    orgs via the env token — the request fails closed with no upstream call."""
    monkeypatch.setattr("routers.integrations.github.settings.github_token", "env-token")
    monkeypatch.setattr("services.github_service.settings.github_token", "env-token")

    get = AsyncMock()
    with patch("httpx.AsyncClient.get", new=get):
        resp = user_client(2).get("/integrations/github/orgs")

    assert resp.status_code == 400
    get.assert_not_called()


def test_github_orgs_endpoint_uses_stored_grant_for_user2(user_client, db_session, monkeypatch):
    """A user-2 stored grant reaches the wire as their own identity."""
    monkeypatch.setattr("routers.integrations.github.settings.github_token", "env-token")
    monkeypatch.setattr("services.github_service.settings.github_token", "env-token")
    its.store_tokens(db_session, its.PROVIDER_GITHUB, access_token="u2-token", user_id=2)

    from unittest.mock import MagicMock

    r = MagicMock()
    r.json.return_value = []
    r.raise_for_status.return_value = None
    r.headers = {}
    get = AsyncMock(return_value=r)
    with patch("httpx.AsyncClient.get", new=get):
        resp = user_client(2).get("/integrations/github/orgs")

    assert resp.status_code == 200
    assert get.call_args.kwargs["headers"]["Authorization"] == "Bearer u2-token"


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


def test_webhook_global_secret_fans_out_to_all_repo_owners(client, db_session, monkeypatch):
    """PR #2661 review: a delivery verified by the global
    GITHUB_WEBHOOK_SECRET is shared repo state — every tenant tracking the
    repo gets their own event row, not just ``rows[0].user_id``."""
    monkeypatch.setattr("routers.integrations.github.settings.github_webhook_secret", "global-secret")
    repo1 = _add_repo(db_session, 1, "org/fanout-2661")
    repo2 = _add_repo(db_session, 2, "org/fanout-2661")

    payload = {
        "repository": {"full_name": "org/fanout-2661"},
        "sender": {"login": "alice", "id": 42},
        "action": "opened",
        "issue": {"number": 9, "id": 9009},
    }
    resp = _signed_webhook(client, "global-secret", payload)
    assert resp.status_code == 200
    assert resp.json()["status"] == "received"
    assert resp.json()["event_id"] is not None

    # Scoped by repo name: earlier tests may leave committed event rows.
    events = (
        db_session.query(GitHubEvent)
        .join(GitHubRepo, GitHubEvent.repo_id == GitHubRepo.id)
        .filter(GitHubRepo.full_name == "org/fanout-2661")
        .all()
    )
    by_user = {e.user_id: e for e in events}
    assert sorted(by_user) == [1, 2]
    assert by_user[1].repo_id == repo1.id
    assert by_user[2].repo_id == repo2.id


def test_webhook_per_repo_secret_does_not_fan_out(client, db_session, monkeypatch):
    """The fan-out is scoped to the global secret: a delivery verified by one
    tenant's per-repo secret still lands in that tenancy only — each user's
    own hook delivers separately, so recording for every owner would
    double-count when both hooks exist."""
    monkeypatch.setattr("routers.integrations.github.settings.github_webhook_secret", "global-secret")
    _add_repo(db_session, 1, "org/single-2661", secret="secret-u1")
    repo2 = _add_repo(db_session, 2, "org/single-2661", secret="secret-u2")

    payload = {
        "repository": {"full_name": "org/single-2661"},
        "sender": {"login": "alice", "id": 42},
        "action": "opened",
        "issue": {"number": 3, "id": 9003},
    }
    resp = _signed_webhook(client, "secret-u2", payload)
    assert resp.status_code == 200

    events = (
        db_session.query(GitHubEvent)
        .join(GitHubRepo, GitHubEvent.repo_id == GitHubRepo.id)
        .filter(GitHubRepo.full_name == "org/single-2661")
        .all()
    )
    assert len(events) == 1
    assert events[0].user_id == 2
    assert events[0].repo_id == repo2.id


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
