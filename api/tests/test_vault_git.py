"""Tests for the /vault/git/* endpoints (#768).

The worker control surface itself is mocked (``routers.vault._worker_git``);
the git execution lives in the worker and is covered by worker/tests.
"""

from unittest.mock import AsyncMock, patch

import routers.vault as vault_router
from fastapi.testclient import TestClient
from models.vault_git import VaultGitLink, VaultGitSyncState

REPO_URL = "https://github.com/owner/vault.git"


def test_link_creates_row(client: TestClient, db_session):
    with patch.object(vault_router, "_worker_git", new=AsyncMock(return_value={"ok": True})):
        resp = client.post("/vault/git/link", json={"repo_url": REPO_URL, "branch": "main"})
    assert resp.status_code == 201
    body = resp.json()
    assert body["ok"] is True
    link = db_session.query(VaultGitLink).filter(VaultGitLink.vault_id == "default").first()
    assert link is not None
    assert link.repo_url == REPO_URL
    assert link.branch == "main"
    assert link.auth_ref == "env:GITHUB_TOKEN"


def test_link_rejects_invalid_url(client: TestClient):
    resp = client.post("/vault/git/link", json={"repo_url": "http://169.254.169.254/x"})
    assert resp.status_code == 422
    resp = client.post("/vault/git/link", json={"repo_url": "notaurl"})
    assert resp.status_code == 422


def test_link_rejects_non_allowlisted_host(client: TestClient):
    """#768 review: public HTTPS alone is not enough — the worker attaches
    GITHUB_TOKEN to remote calls, so linking any public host would leak the
    PAT. Only GIT_SYNC_ALLOWED_HOSTS (default github.com) hosts may link."""
    for url in (
        "https://gitlab.com/owner/vault.git",
        "https://git.example.com/owner/vault.git",
        "https://github.com.evil.example/owner/vault.git",  # suffix spoof
        "https://user@evil.example.com/owner/vault.git",
    ):
        resp = client.post("/vault/git/link", json={"repo_url": url})
        assert resp.status_code == 422, url


def test_link_allowlist_configurable(client: TestClient, db_session, monkeypatch):
    """A self-hosted git host links when added to GIT_SYNC_ALLOWED_HOSTS."""
    monkeypatch.setattr(vault_router.settings, "git_sync_allowed_hosts", "github.com,gitlab.com")
    with patch.object(vault_router, "_worker_git", new=AsyncMock(return_value={"ok": True})):
        resp = client.post("/vault/git/link", json={"repo_url": "https://gitlab.com/o/r.git"})
    assert resp.status_code == 201


def test_relink_replaces_row(client: TestClient, db_session):
    with patch.object(vault_router, "_worker_git", new=AsyncMock(return_value={"ok": True})):
        client.post("/vault/git/link", json={"repo_url": REPO_URL})
        resp = client.post("/vault/git/link", json={"repo_url": "https://github.com/o/other.git", "branch": "dev"})
    assert resp.status_code == 201
    rows = db_session.query(VaultGitLink).all()
    assert len(rows) == 1
    assert rows[0].repo_url == "https://github.com/o/other.git"
    assert rows[0].branch == "dev"


def test_unlink(client: TestClient, db_session):
    with patch.object(vault_router, "_worker_git", new=AsyncMock(return_value={"ok": True})):
        client.post("/vault/git/link", json={"repo_url": REPO_URL})
        resp = client.delete("/vault/git/link")
    assert resp.status_code == 200
    assert resp.json()["ok"] is True
    assert db_session.query(VaultGitLink).count() == 0


def test_unlink_missing_returns_404(client: TestClient):
    assert client.delete("/vault/git/link").status_code == 404


def test_status_unlinked(client: TestClient):
    with patch.object(vault_router, "_worker_git", new=AsyncMock(side_effect=Exception("down"))):
        resp = client.get("/vault/git/status")
    assert resp.status_code == 200
    body = resp.json()
    assert body["linked"] is False
    assert body["lastSync"]["ahead"] == 0


def test_status_includes_state_and_live(client: TestClient, db_session):
    db_session.add(VaultGitLink(vault_id="default", repo_url=REPO_URL))
    db_session.add(VaultGitSyncState(vault_id="default", branch="main", commits_ahead=2, dirty=True))
    db_session.commit()
    live = {"enabled": True, "branch": "main"}
    with patch.object(vault_router, "_worker_git", new=AsyncMock(return_value=live)):
        resp = client.get("/vault/git/status")
    body = resp.json()
    assert body["linked"] is True
    assert body["lastSync"]["ahead"] == 2
    assert body["lastSync"]["dirty"] is True
    assert body["worker"] == live


def test_manual_pull_proxy(client: TestClient):
    worker = {"ok": True, "detail": "pulled", "lastSync": {"branch": "main"}}
    with patch.object(vault_router, "_worker_git", new=AsyncMock(return_value=worker)) as mock:
        resp = client.post("/vault/git/pull")
    assert resp.status_code == 200
    assert resp.json() == {"ok": True, "detail": "pulled", "lastSync": {"branch": "main"}}
    mock.assert_awaited_once_with("/git/pull", payload={})


def test_manual_commit_passes_message(client: TestClient):
    worker = {"ok": True, "detail": "committed", "lastSync": {}}
    with patch.object(vault_router, "_worker_git", new=AsyncMock(return_value=worker)) as mock:
        resp = client.post("/vault/git/commit", json={"message": "manual"})
    assert resp.status_code == 200
    mock.assert_awaited_once_with("/git/commit", payload={"message": "manual"})


def test_manual_op_worker_down_returns_503(client: TestClient):
    with patch.object(vault_router, "_worker_git", new=AsyncMock(side_effect=Exception("conn refused"))):
        resp = client.post("/vault/git/push")
    assert resp.status_code == 503


def test_internal_link_requires_service_token(client: TestClient, db_session):
    db_session.add(VaultGitLink(vault_id="default", repo_url=REPO_URL))
    db_session.commit()
    # Plain client (no Bearer internal token) must not read credentials.
    resp = client.get("/vault/git/internal/link")
    assert resp.status_code == 403


def test_internal_link_unlinked(client: TestClient, worker_headers):
    resp = client.get("/vault/git/internal/link", headers=worker_headers)
    assert resp.status_code == 200
    assert resp.json() == {"linked": False}


def test_internal_link_returns_token(client: TestClient, worker_headers, db_session, monkeypatch):
    db_session.add(VaultGitLink(vault_id="default", repo_url=REPO_URL, branch="main"))
    db_session.commit()
    monkeypatch.setattr(vault_router.settings, "github_token", "ghp_test")
    resp = client.get("/vault/git/internal/link", headers=worker_headers)
    assert resp.status_code == 200
    body = resp.json()
    assert body == {"linked": True, "repo_url": REPO_URL, "branch": "main", "token": "ghp_test"}


def test_internal_state_upsert_and_broadcast(client: TestClient, worker_headers, db_session):
    report = {
        "vault_id": "default",
        "branch": "main",
        "ahead": 3,
        "behind": 1,
        "dirty": True,
        "conflict_state": "conflict",
        "detail": "pull stopped on conflicts",
        "last_commit_at": "2026-12-30T10:00:00+00:00",
    }
    with patch.object(vault_router.websocket, "broadcast_vault_git_status") as bcast:
        resp = client.post("/vault/git/internal/state", json=report, headers=worker_headers)
    assert resp.status_code == 200
    st = db_session.query(VaultGitSyncState).filter(VaultGitSyncState.vault_id == "default").first()
    assert st is not None
    assert st.commits_ahead == 3
    assert st.conflict_state == "conflict"
    bcast.assert_called_once()
    event = bcast.call_args[0][0]
    assert event["vault_id"] == "default"
    assert event["state"]["ahead"] == 3

    # Second report updates the same row (one state per vault).
    report["conflict_state"] = None
    report["detail"] = "resolved"
    with patch.object(vault_router.websocket, "broadcast_vault_git_status"):
        resp = client.post("/vault/git/internal/state", json=report, headers=worker_headers)
    assert resp.status_code == 200
    assert db_session.query(VaultGitSyncState).count() == 1
    assert st.conflict_state is None


def test_internal_state_rejects_user_token(client: TestClient):
    resp = client.post("/vault/git/internal/state", json={})
    assert resp.status_code == 403
