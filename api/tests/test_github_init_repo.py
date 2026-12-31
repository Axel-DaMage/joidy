"""Tests for one-click GitHub vault repo initialization (#770).

Covers ``github_service.create_repo``, ``github_service.init_vault_repo``,
and ``POST /integrations/github/vault/init-repo`` including personal/org
creation, validation, ``auto_push=False``, partial-failure reporting (remote
created, local init/push failed — no destructive auto-delete), and JWT auth.
"""

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from database import get_db
from fastapi import HTTPException
from fastapi.testclient import TestClient
from main import app
from models.github import GitHubOrg, GitHubRepo
from models.vault_git import VaultGitLink
from services import github_service as gh_svc
from services.auth_service import get_current_user, get_current_user_or_internal
from sqlalchemy import delete

ENDPOINT = "/integrations/github/vault/init-repo"
_SCOPES = "repo,read:org"


@pytest.fixture(autouse=True)
def _clear_github_cache():
    from routers.integrations import github as gh_router

    gh_router.clear_github_cache()
    yield
    gh_router.clear_github_cache()


@pytest.fixture(autouse=True)
def _purge_rows(db_session):
    yield
    try:
        db_session.rollback()
        bind = db_session.get_bind()
        bind.execute(delete(VaultGitLink))
        bind.execute(delete(GitHubRepo))
        bind.execute(delete(GitHubOrg))
        bind.commit()
    except Exception:  # noqa: S110 — teardown best-effort
        pass


@pytest.fixture
def token_mode(monkeypatch):
    monkeypatch.setattr("routers.integrations.github.settings.github_token", "tok")
    monkeypatch.setattr("services.github_service.settings.github_token", "tok")


def _resp(json_data, status_code: int = 201, headers=None):
    r = MagicMock()
    r.status_code = status_code
    r.json.return_value = json_data
    r.raise_for_status.return_value = None
    r.headers = httpx.Headers(headers or {"x-oauth-scopes": _SCOPES})
    return r


def _error_resp(status_code: int, json_data=None, headers=None):
    request = MagicMock()
    response = MagicMock()
    response.status_code = status_code
    response.headers = httpx.Headers(headers or {})
    if json_data is not None:
        response.json.return_value = json_data
    else:
        response.json.side_effect = ValueError("not json")
    r = MagicMock()
    r.status_code = status_code
    r.headers = response.headers
    if json_data is not None:
        r.json.return_value = json_data
    else:
        r.json.side_effect = ValueError("not json")
    r.raise_for_status.side_effect = httpx.HTTPStatusError(
        f"status {status_code}",
        request=request,
        response=response,
    )
    return r


def _created_repo(name="my-vault", owner="alice", owner_type="User", private=True):
    full_name = f"{owner}/{name}"
    return {
        "id": 999,
        "name": name,
        "full_name": full_name,
        "description": "Vault notes",
        "private": private,
        "html_url": f"https://github.com/{full_name}",
        "clone_url": f"https://github.com/{full_name}.git",
        "default_branch": "main",
        "owner": {
            "id": 7,
            "login": owner,
            "type": owner_type,
            "avatar_url": "https://avatars.githubusercontent.com/u/7",
        },
    }


def _mock_http_client(post_return):
    mock_client = AsyncMock()
    mock_client.post.return_value = post_return
    cm = AsyncMock()
    cm.__aenter__.return_value = mock_client
    cm.__aexit__.return_value = False
    return mock_client, cm


@contextmanager
def as_user(db_session, user_id: int) -> Iterator[TestClient]:
    """Yield a TestClient authenticated as ``user_id`` (same override pattern
    as test_vault_tenancy.as_user) for tenancy assertions."""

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


# ── Service unit tests: create_repo ─────────────────────────────────────


@pytest.mark.asyncio
async def test_create_repo_personal(token_mode):
    mock_client, cm = _mock_http_client(_resp(_created_repo("notes-vault", "alice")))
    with patch("services.github_service.http_client", return_value=cm):
        repo = await gh_svc.create_repo("notes-vault", description="My notes", private=True, token="tok")

    assert repo["full_name"] == "alice/notes-vault"
    call = mock_client.post.call_args
    assert call.args[0] == "https://api.github.com/user/repos"
    assert call.kwargs["json"] == {
        "name": "notes-vault",
        "private": True,
        "auto_init": False,
        "description": "My notes",
    }


@pytest.mark.asyncio
async def test_create_repo_does_not_strand_on_missing_read_org_scope(token_mode):
    """A 201 Created response from a legacy repo-only token must not raise 428."""
    mock_client, cm = _mock_http_client(
        _resp(_created_repo("notes-vault", "alice"), headers={"x-oauth-scopes": "repo"})
    )
    with patch("services.github_service.http_client", return_value=cm):
        repo = await gh_svc.create_repo("notes-vault", private=True, token="tok")

    assert repo["full_name"] == "alice/notes-vault"


@pytest.mark.asyncio
async def test_create_repo_org(token_mode):
    mock_client, cm = _mock_http_client(_resp(_created_repo("team-vault", "acme-org", owner_type="Organization")))
    with patch("services.github_service.http_client", return_value=cm):
        repo = await gh_svc.create_repo("team-vault", private=False, org="acme-org", token="tok")

    assert repo["full_name"] == "acme-org/team-vault"
    call = mock_client.post.call_args
    assert call.args[0] == "https://api.github.com/orgs/acme-org/repos"
    assert call.kwargs["json"] == {
        "name": "team-vault",
        "private": False,
        "auto_init": False,
    }


@pytest.mark.asyncio
async def test_create_repo_already_exists_maps_to_409(token_mode):
    err = _error_resp(
        422,
        json_data={
            "message": "Repository creation failed.",
            "errors": [{"resource": "Repository", "field": "name", "message": "name already exists on this account"}],
        },
    )
    _, cm = _mock_http_client(err)
    with patch("services.github_service.http_client", return_value=cm):
        with pytest.raises(HTTPException) as exc_info:
            await gh_svc.create_repo("existing-vault", token="tok")
    assert exc_info.value.status_code == 409
    assert "already exists" in str(exc_info.value.detail).lower()


# ── Service unit tests: init_vault_repo ─────────────────────────────────


@pytest.mark.asyncio
async def test_init_vault_repo_delegates_to_worker(token_mode, monkeypatch):
    monkeypatch.setattr("services.github_service.settings.worker_url", "http://worker:8001")
    monkeypatch.setattr("services.github_service.settings.internal_secret", "sec123")
    worker_payload = {
        "ok": True,
        "branch": "main",
        "commitSha": "abc1234",
        "pushed": True,
        "remote": "origin",
        "gitignoreCreated": True,
        "failedStep": None,
        "detail": "pushed",
    }
    mock_client, cm = _mock_http_client(_resp(worker_payload, status_code=200))
    with patch("services.github_service.httpx.AsyncClient", return_value=cm):
        result = await gh_svc.init_vault_repo(
            "https://github.com/alice/my-vault.git",
            "main",
            commit_message="Initial commit from Joidy",
            auto_push=True,
            token="tok",
        )

    assert result["ok"] is True
    assert result["commitSha"] == "abc1234"
    assert result["pushed"] is True
    call = mock_client.post.call_args
    assert call.args[0] == "http://worker:8001/git/init-repo"
    assert call.kwargs["headers"] == {"X-Internal-Secret": "sec123"}
    assert call.kwargs["json"]["repo_url"] == "https://github.com/alice/my-vault.git"
    assert call.kwargs["json"]["auto_push"] is True
    # The caller's resolved credential is forwarded verbatim — no env re-injection (#2594).
    assert call.kwargs["json"]["token"] == "tok"


@pytest.mark.asyncio
async def test_init_vault_repo_worker_unreachable_returns_structured_failure(token_mode):
    mock_client = AsyncMock()
    mock_client.post.side_effect = httpx.ConnectError("connection refused")
    cm = AsyncMock()
    cm.__aenter__.return_value = mock_client
    cm.__aexit__.return_value = False
    with patch("services.github_service.httpx.AsyncClient", return_value=cm):
        result = await gh_svc.init_vault_repo("https://github.com/alice/my-vault.git", "main")

    assert result["ok"] is False
    assert result["failedStep"] == "init"
    assert "unreachable" in result["detail"].lower()


@pytest.mark.asyncio
async def test_init_vault_repo_worker_unreachable_logs_warning(token_mode, caplog):
    """#2277: worker transport failures are logged (exception type, not the
    transport message) instead of degrading silently."""
    mock_client = AsyncMock()
    mock_client.post.side_effect = httpx.ConnectError("connection refused")
    cm = AsyncMock()
    cm.__aenter__.return_value = mock_client
    cm.__aexit__.return_value = False
    with (
        caplog.at_level(logging.WARNING, logger="services.github_service"),
        patch("services.github_service.httpx.AsyncClient", return_value=cm),
    ):
        result = await gh_svc.init_vault_repo("https://github.com/alice/my-vault.git", "main")

    assert result["ok"] is False
    assert "ConnectError" in caplog.text
    assert any(r.exc_info is not None for r in caplog.records)


# ── Endpoint tests: POST /integrations/github/vault/init-repo ───────────


def test_init_repo_endpoint_requires_jwt(client_no_auth):
    resp = client_no_auth.post(ENDPOINT, json={"name": "my-vault"})
    assert resp.status_code == 401


@pytest.mark.parametrize("bad_name", ["a", "My-Vault", "-leading", "trailing-", "has space", "bad_name", "bad.name"])
def test_init_repo_endpoint_rejects_invalid_repo_names(client, token_mode, bad_name):
    resp = client.post(ENDPOINT, json={"name": bad_name})
    assert resp.status_code == 422


def test_init_repo_endpoint_success_personal(client, db_session, token_mode):
    created = _created_repo("my-vault", "alice")
    init_res = {
        "ok": True,
        "branch": "main",
        "commitSha": "deadbeef1234",
        "pushed": True,
        "remote": "origin",
        "gitignoreCreated": True,
        "failedStep": None,
        "detail": "pushed",
    }
    with (
        patch("routers.integrations.github.gh_svc.create_repo", new=AsyncMock(return_value=created)) as mock_create,
        patch("routers.integrations.github.gh_svc.init_vault_repo", new=AsyncMock(return_value=init_res)) as mock_init,
        patch("routers.vault._notify_worker_reload", new=AsyncMock()),
    ):
        resp = client.post(
            ENDPOINT,
            json={
                "name": "my-vault",
                "description": "Vault notes",
                "private": True,
                "branch": "main",
                "commit_message": "Initial commit from Joidy",
                "auto_push": True,
            },
        )

    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["partial"] is False
    assert body["repoUrl"] == "https://github.com/alice/my-vault"
    assert body["branch"] == "main"
    assert body["commitSha"] == "deadbeef1234"
    assert body["pushed"] is True
    assert body["gitignoreCreated"] is True
    mock_create.assert_awaited_once_with(
        name="my-vault", description="Vault notes", private=True, org=None, token="tok"
    )
    mock_init.assert_awaited_once()
    link = db_session.query(VaultGitLink).filter(VaultGitLink.vault_id == "default").first()
    assert link is not None
    assert link.repo_url == "https://github.com/alice/my-vault.git"


def test_init_repo_endpoint_org_and_auto_push_false(client, token_mode):
    created = _created_repo("org-vault", "acme-org", owner_type="Organization", private=False)
    init_res = {
        "ok": True,
        "branch": "notes",
        "commitSha": "111222333",
        "pushed": False,
        "remote": "origin",
        "gitignoreCreated": True,
        "failedStep": None,
        "detail": "committed",
    }
    with (
        patch("routers.integrations.github.gh_svc.create_repo", new=AsyncMock(return_value=created)) as mock_create,
        patch("routers.integrations.github.gh_svc.init_vault_repo", new=AsyncMock(return_value=init_res)) as mock_init,
        patch("routers.vault._notify_worker_reload", new=AsyncMock()),
    ):
        resp = client.post(
            ENDPOINT,
            json={
                "name": "org-vault",
                "private": False,
                "org": "acme-org",
                "branch": "notes",
                "commit_message": "First snapshot",
                "auto_push": False,
            },
        )

    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["pushed"] is False
    assert body["commitSha"] == "111222333"
    assert body["branch"] == "notes"
    mock_create.assert_awaited_once_with(name="org-vault", description=None, private=False, org="acme-org", token="tok")
    assert mock_init.call_args.kwargs["auto_push"] is False
    assert mock_init.call_args.kwargs["commit_message"] == "First snapshot"


def test_init_repo_endpoint_partial_failure_returns_502_with_sanitized_detail(client, token_mode, caplog):
    """#2277: a worker-side failure is a 502, not a 200 riding on ``ok: false``.

    The created repo stays in place and the client still gets the
    non-sensitive partial state under ``detail`` (failedStep enum + fixed
    message), but the raw worker detail (git stderr, paths) is only logged
    server-side.
    """
    created = _created_repo("partial-vault", "alice")
    init_res = {
        "ok": False,
        "branch": "main",
        "commitSha": "abc999",
        "pushed": False,
        "remote": "origin",
        "gitignoreCreated": True,
        "failedStep": "push",
        "detail": "push: remote rejected /srv/private/vault-path",
    }
    with (
        caplog.at_level(logging.WARNING, logger="routers.integrations.github"),
        patch("routers.integrations.github.gh_svc.create_repo", new=AsyncMock(return_value=created)),
        patch("routers.integrations.github.gh_svc.init_vault_repo", new=AsyncMock(return_value=init_res)),
    ):
        resp = client.post(ENDPOINT, json={"name": "partial-vault"})

    assert resp.status_code == 502
    detail = resp.json()["detail"]
    assert detail["ok"] is False
    assert detail["partial"] is True
    assert detail["repoUrl"] == "https://github.com/alice/partial-vault"
    assert detail["commitSha"] == "abc999"
    assert detail["pushed"] is False
    assert detail["failedStep"] == "push"
    assert detail["message"] == "Failed to push the initial commit to GitHub"
    # Raw worker detail never reaches the client — it is logged server-side.
    assert "remote rejected" not in resp.text
    assert "vault-path" not in resp.text
    assert "remote rejected" in caplog.text


def test_init_repo_endpoint_partial_failure_unknown_step_maps_to_init(client, token_mode):
    """#2277: an unexpected ``failedStep`` is coerced to the ``init`` enum."""
    created = _created_repo("weird-vault", "alice")
    init_res = {
        "ok": False,
        "branch": "main",
        "commitSha": None,
        "pushed": False,
        "remote": "origin",
        "gitignoreCreated": False,
        "failedStep": "rm-rf-vault",
        "detail": "unexpected: leaked internals",
    }
    with (
        patch("routers.integrations.github.gh_svc.create_repo", new=AsyncMock(return_value=created)),
        patch("routers.integrations.github.gh_svc.init_vault_repo", new=AsyncMock(return_value=init_res)),
    ):
        resp = client.post(ENDPOINT, json={"name": "weird-vault"})

    assert resp.status_code == 502
    detail = resp.json()["detail"]
    assert detail["failedStep"] == "init"
    assert detail["message"] == "Vault git initialization failed"
    assert "leaked internals" not in resp.text


def test_init_repo_endpoint_member_fails_closed_before_create(db_session, token_mode):
    """#2595: a non-bootstrap user must not mint repos under the owner's
    GitHub account — no per-user credential source exists, so init-repo
    fails closed (403) before any upstream call."""
    with (
        as_user(db_session, 2) as member,
        patch("routers.integrations.github.gh_svc.create_repo", new=AsyncMock()) as mock_create,
        patch("routers.integrations.github.gh_svc.init_vault_repo", new=AsyncMock()) as mock_init,
    ):
        resp = member.post(ENDPOINT, json={"name": "member-vault"})

    assert resp.status_code == 403
    assert "credential" in resp.json()["detail"].lower()
    mock_create.assert_not_awaited()
    mock_init.assert_not_awaited()


def test_init_repo_endpoint_member_cannot_use_org_escape(db_session, token_mode):
    """#2595: the org path must fail closed too — a member naming an org the
    owner's PAT belongs to would otherwise mint repos under that account."""
    with (
        as_user(db_session, 7) as member,
        patch("routers.integrations.github.gh_svc.create_repo", new=AsyncMock()) as mock_create,
    ):
        resp = member.post(ENDPOINT, json={"name": "member-org-vault", "org": "acme-org"})

    assert resp.status_code == 403
    mock_create.assert_not_awaited()


def test_init_repo_endpoint_already_exists_returns_409(client, token_mode):
    with patch(
        "routers.integrations.github.gh_svc.create_repo",
        new=AsyncMock(side_effect=HTTPException(status_code=409, detail="Repository 'dup-vault' already exists")),
    ):
        resp = client.post(ENDPOINT, json={"name": "dup-vault"})
    assert resp.status_code == 409
    assert "already exists" in resp.json()["detail"].lower()
