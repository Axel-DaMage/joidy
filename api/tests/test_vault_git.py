"""Tests for the /vault/git/* endpoints (#768).

The worker control surface itself is mocked (``routers.vault._worker_git``);
the git execution lives in the worker and is covered by worker/tests.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import AsyncMock, patch

import routers.vault as vault_router
from database import get_db
from fastapi.testclient import TestClient
from main import app
from models.vault_git import VaultGitLink, VaultGitSyncState
from services.auth_service import get_current_user, get_current_user_or_internal
from sqlalchemy.orm import Session

REPO_URL = "https://github.com/owner/vault.git"


@contextmanager
def as_user(db_session: Session, user_id: int) -> Iterator[TestClient]:
    """Yield a TestClient authenticated as ``user_id`` (same pattern as
    test_vault_tenancy.as_user)."""

    def override_db():
        yield db_session

    def override_user():
        return user_id

    original = dict(app.dependency_overrides)
    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_current_user] = override_user
    app.dependency_overrides[get_current_user_or_internal] = override_user
    try:
        with TestClient(app, client=("127.0.0.1", 50000)) as other:
            yield other
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(original)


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
    mock.assert_awaited_once_with("/git/pull", payload={"vault_id": "default"})


def test_manual_commit_passes_message(client: TestClient):
    worker = {"ok": True, "detail": "committed", "lastSync": {}}
    with patch.object(vault_router, "_worker_git", new=AsyncMock(return_value=worker)) as mock:
        resp = client.post("/vault/git/commit", json={"message": "manual"})
    assert resp.status_code == 200
    mock.assert_awaited_once_with("/git/commit", payload={"message": "manual", "vault_id": "default"})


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
    assert resp.json() == {"linked": False, "conditions": None, "explicit_fields": []}


def test_internal_link_unlinked_includes_fallback_conditions(client: TestClient, worker_headers):
    """#772: conditions configured before linking still drive the worker status preview."""
    with patch.object(vault_router, "_worker_git", new=AsyncMock(return_value={"ok": True})):
        put = client.put("/vault/git/conditions", json={"autoCommit": {"intervalMin": 7}})
        assert put.status_code == 200
    resp = client.get("/vault/git/internal/link", headers=worker_headers)
    assert resp.status_code == 200
    body = resp.json()
    assert body["linked"] is False
    assert body["conditions"]["autoCommit"]["intervalMin"] == 7
    assert "autoCommit.intervalMin" in body["explicit_fields"]


def test_internal_link_returns_token(client: TestClient, worker_headers, db_session, monkeypatch):
    db_session.add(VaultGitLink(vault_id="default", repo_url=REPO_URL, branch="main"))
    db_session.commit()
    monkeypatch.setattr(vault_router.settings, "github_token", "ghp_test")
    resp = client.get("/vault/git/internal/link", headers=worker_headers)
    assert resp.status_code == 200
    body = resp.json()
    assert body == {
        "linked": True,
        "repo_url": REPO_URL,
        "branch": "main",
        "token": "ghp_test",
        "conditions": None,
        "explicit_fields": [],
    }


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
    with (
        patch.object(vault_router.websocket, "broadcast_vault_git_status") as bcast,
        patch.object(vault_router.websocket, "broadcast_git_conflict") as conflict_bcast,
    ):
        resp = client.post("/vault/git/internal/state", json=report, headers=worker_headers)
    assert resp.status_code == 200
    st = db_session.query(VaultGitSyncState).filter(VaultGitSyncState.vault_id == "default").first()
    assert st is not None
    assert st.commits_ahead == 3
    assert st.conflict_state == "conflict"
    bcast.assert_called_once()
    conflict_bcast.assert_called_once()
    event = bcast.call_args[0][0]
    assert event["vault_id"] == "default"
    assert event["state"]["ahead"] == 3
    conflict_event = conflict_bcast.call_args[0][0]
    assert conflict_event["vault_id"] == "default"
    assert "conflict" in conflict_event["detail"]

    # Second report updates the same row (one state per vault) and does not emit conflict.
    report["conflict_state"] = None
    report["detail"] = "resolved"
    with (
        patch.object(vault_router.websocket, "broadcast_vault_git_status"),
        patch.object(vault_router.websocket, "broadcast_git_conflict") as conflict_bcast2,
    ):
        resp = client.post("/vault/git/internal/state", json=report, headers=worker_headers)
    assert resp.status_code == 200
    assert db_session.query(VaultGitSyncState).count() == 1
    assert st.conflict_state is None
    conflict_bcast2.assert_not_called()


def test_internal_state_rejects_user_token(client: TestClient):
    resp = client.post("/vault/git/internal/state", json={})
    assert resp.status_code == 403


# ── Git Sync Conditions (#772) ───────────────────────────────────────────


def test_conditions_get_defaults_when_unlinked(client: TestClient):
    resp = client.get("/vault/git/conditions")
    assert resp.status_code == 200
    body = resp.json()
    assert body["autoCommit"]["enabled"] is True
    assert body["autoCommit"]["intervalMin"] == 15
    assert body["autoCommit"]["onChanges"] == 5
    assert body["autoPush"]["enabled"] is True
    assert body["autoPush"]["intervalMin"] == 60
    assert body["autoPull"]["onStartup"] is True
    assert body["autoPull"]["beforePush"] is True
    assert body["commitMessage"] == "vault sync: {{date}}"
    assert body["ignoreObsidianGitConfig"] is False


def test_conditions_put_persists_in_vault_git_link(client: TestClient, db_session, worker_headers):
    db_session.add(VaultGitLink(vault_id="default", repo_url=REPO_URL, branch="main"))
    db_session.commit()

    with patch.object(vault_router, "_worker_git", new=AsyncMock(return_value={"ok": True})) as reload_mock:
        resp = client.put(
            "/vault/git/conditions",
            json={
                "autoCommit": {"enabled": True, "intervalMin": 10, "onChanges": 3},
                "autoPush": {"enabled": False},
                "commitMessage": "notes: {{date}}",
            },
        )
    assert resp.status_code == 200
    body = resp.json()
    assert body["autoCommit"]["intervalMin"] == 10
    assert body["autoCommit"]["onChanges"] == 3
    assert body["autoPush"]["enabled"] is False
    # Untouched nested field preserves default (60), disabled is enabled:false not 0.
    assert body["autoPush"]["intervalMin"] == 60
    assert body["commitMessage"] == "notes: {{date}}"
    reload_mock.assert_awaited_once_with("/git/reload", payload={}, timeout=5.0)

    # Persisted on vault_git_link.conditions and exposed to worker with explicit_fields.
    link = db_session.query(VaultGitLink).filter(VaultGitLink.vault_id == "default").first()
    assert link is not None and isinstance(link.conditions, dict)
    assert link.conditions["autoCommit"]["intervalMin"] == 10
    assert "_explicit" not in body

    internal = client.get("/vault/git/internal/link", headers=worker_headers)
    assert internal.status_code == 200
    ibody = internal.json()
    assert ibody["conditions"]["autoCommit"]["intervalMin"] == 10
    assert "autoCommit.intervalMin" in ibody["explicit_fields"]
    assert "autoPush.enabled" in ibody["explicit_fields"]
    assert "autoPush.intervalMin" not in ibody["explicit_fields"]


def test_conditions_put_unlinked_returns_200_and_migrates_on_link(client: TestClient, db_session):
    with patch.object(vault_router, "_worker_git", new=AsyncMock(return_value={"ok": True})):
        resp = client.put("/vault/git/conditions", json={"autoCommit": {"intervalMin": 7}})
        assert resp.status_code == 200
        assert resp.json()["autoCommit"]["intervalMin"] == 7

        # GET returns the stored value even before linking.
        assert client.get("/vault/git/conditions").json()["autoCommit"]["intervalMin"] == 7

        # Linking migrates conditions onto vault_git_link.conditions.
        link_resp = client.post("/vault/git/link", json={"repo_url": REPO_URL, "branch": "main"})
        assert link_resp.status_code == 201

    link = db_session.query(VaultGitLink).filter(VaultGitLink.vault_id == "default").first()
    assert link is not None and link.conditions is not None
    assert link.conditions["autoCommit"]["intervalMin"] == 7


def test_conditions_rejects_zero_interval(client: TestClient):
    resp = client.put("/vault/git/conditions", json={"autoCommit": {"intervalMin": 0}})
    assert resp.status_code == 422


def test_conditions_reset_restores_defaults(client: TestClient, db_session):
    db_session.add(VaultGitLink(vault_id="default", repo_url=REPO_URL))
    db_session.commit()
    with patch.object(vault_router, "_worker_git", new=AsyncMock(return_value={"ok": True})):
        client.put("/vault/git/conditions", json={"autoCommit": {"enabled": False}, "commitMessage": "custom"})
        resp = client.post("/vault/git/conditions/reset")
    assert resp.status_code == 200
    body = resp.json()
    assert body["autoCommit"]["enabled"] is True
    assert body["autoCommit"]["intervalMin"] == 15
    assert body["commitMessage"] == "vault sync: {{date}}"
    link = db_session.query(VaultGitLink).filter(VaultGitLink.vault_id == "default").first()
    assert link is not None and link.conditions is None


# ── Vault .gitignore quick editor (#772 review) ─────────────────────────


def test_gitignore_roundtrip(client: TestClient):
    resp = client.get("/vault/git/gitignore")
    assert resp.status_code == 200
    assert resp.json() == {"content": "", "exists": False}

    content = ".obsidian/\n*.tmp\n"
    put = client.put("/vault/git/gitignore", json={"content": content})
    assert put.status_code == 200
    assert put.json() == {"content": content, "exists": True}

    vault = Path(vault_router.settings.vault_path)
    assert (vault / ".gitignore").read_text(encoding="utf-8") == content
    assert client.get("/vault/git/gitignore").json() == {"content": content, "exists": True}


def test_gitignore_rejects_symlinked_file(client: TestClient):
    vault = Path(vault_router.settings.vault_path)
    outside = vault.parent / "outside-gitignore-target"
    outside.write_text("outside\n", encoding="utf-8")
    (vault / ".gitignore").symlink_to(outside)

    assert client.get("/vault/git/gitignore").status_code == 503
    assert client.put("/vault/git/gitignore", json={"content": "replacement\n"}).status_code == 503
    assert outside.read_text(encoding="utf-8") == "outside\n"


def test_gitignore_failed_write_preserves_existing_file(client: TestClient, monkeypatch):
    vault = Path(vault_router.settings.vault_path)
    (vault / ".gitignore").write_text("original-rules\n", encoding="utf-8")

    def boom(*_args, **_kwargs):
        raise OSError("No space left on device")

    monkeypatch.setattr(vault_router.os, "fsync", boom)
    resp = client.put("/vault/git/gitignore", json={"content": "replacement\n"})
    assert resp.status_code == 503
    assert (vault / ".gitignore").read_text(encoding="utf-8") == "original-rules\n"
    assert list(vault.glob(".gitignore.tmp.*")) == []


# ── env:GITHUB_TOKEN tenancy gate (#2595 review) ─────────────────────────
#
# env:GITHUB_TOKEN is the bootstrap credential: it resolves only for the
# ``default`` vault. A ``user:{id}`` link must never receive the owner's
# PAT — otherwise any authenticated member could link a repo and have the
# worker clone/push with it (private-repo read, vault exfiltration).


def test_resolve_git_token_default_vault_only(db_session, monkeypatch):
    """Direct unit check: only the ``default`` link resolves env:GITHUB_TOKEN."""
    monkeypatch.setattr(vault_router.settings, "github_token", "ghp_boot")
    default_link = VaultGitLink(vault_id="default", repo_url=REPO_URL, auth_ref="env:GITHUB_TOKEN")
    user_link = VaultGitLink(vault_id="user:7", repo_url=REPO_URL, auth_ref="env:GITHUB_TOKEN")
    assert vault_router._resolve_git_token(default_link) == "ghp_boot"
    assert vault_router._resolve_git_token(user_link) is None


def test_internal_link_user_vault_returns_no_token(client, worker_headers, db_session, monkeypatch):
    """A member-vault link must never hand the bootstrap PAT to the worker."""
    db_session.add(VaultGitLink(vault_id="user:7", repo_url=REPO_URL, branch="main", auth_ref="env:GITHUB_TOKEN"))
    db_session.commit()
    monkeypatch.setattr(vault_router.settings, "github_token", "ghp_boot")
    resp = client.get("/vault/git/internal/link?vault_id=user:7", headers=worker_headers)
    assert resp.status_code == 200
    body = resp.json()
    assert body["linked"] is True
    assert body["token"] is None


def test_internal_links_discovery_keeps_default_token_only(client, worker_headers, db_session, monkeypatch):
    """Worker discovery: ``default`` resolves the PAT, ``user:*`` does not."""
    db_session.add(VaultGitLink(vault_id="default", repo_url=REPO_URL, auth_ref="env:GITHUB_TOKEN"))
    db_session.add(VaultGitLink(vault_id="user:7", repo_url=REPO_URL, auth_ref="env:GITHUB_TOKEN"))
    db_session.commit()
    monkeypatch.setattr(vault_router.settings, "github_token", "ghp_boot")
    resp = client.get("/vault/git/internal/links", headers=worker_headers)
    assert resp.status_code == 200
    by_vault = {entry["vault_id"]: entry for entry in resp.json()["links"]}
    assert by_vault["default"]["token"] == "ghp_boot"
    assert by_vault["user:7"]["token"] is None


def test_member_link_scoped_to_own_vault_and_gets_no_token(client, worker_headers, db_session, monkeypatch):
    """#2595: a member's link lands on ``user:{id}`` and resolves no PAT."""
    monkeypatch.setattr(vault_router.settings, "github_token", "ghp_boot")
    with (
        patch.object(vault_router, "_worker_git", new=AsyncMock(return_value={"ok": True})),
        as_user(db_session, 7) as member,
    ):
        resp = member.post("/vault/git/link", json={"repo_url": REPO_URL, "branch": "main"})
        assert resp.status_code == 201
    link = db_session.query(VaultGitLink).filter(VaultGitLink.vault_id == "user:7").first()
    assert link is not None and link.repo_url == REPO_URL
    assert db_session.query(VaultGitLink).filter(VaultGitLink.vault_id == "default").first() is None
    resp = client.get("/vault/git/internal/link?vault_id=user:7", headers=worker_headers)
    assert resp.status_code == 200
    assert resp.json()["token"] is None


def test_member_requested_default_vault_id_stays_scoped(db_session):
    """A member explicitly passing ``vault_id=default`` is still pinned to
    ``user:{id}`` — they can never plant a link onto the bootstrap vault."""
    with (
        patch.object(vault_router, "_worker_git", new=AsyncMock(return_value={"ok": True})),
        as_user(db_session, 7) as member,
    ):
        resp = member.post("/vault/git/link", json={"repo_url": REPO_URL, "vault_id": "default"})
        assert resp.status_code == 201
    assert db_session.query(VaultGitLink).filter(VaultGitLink.vault_id == "default").first() is None
    assert db_session.query(VaultGitLink).filter(VaultGitLink.vault_id == "user:7").first() is not None
