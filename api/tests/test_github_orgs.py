"""Tests for GitHub Organizations access (#766).

Covers the new /integrations/github/orgs* endpoints, the read:org OAuth
scope, the X-OAuth-Scopes → 428 re-auth signal, the upstream error mapping,
and the DB sync helpers (GitHubOrg/GitHubRepo.org_id/removed). All GitHub
HTTP is mocked.
"""

from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from models.github import GitHubEvent, GitHubItem, GitHubOrg, GitHubRepo
from services import github_service as gh_svc
from sqlalchemy import delete, select

GH = "/integrations/github"

_ORG_SCOPES = "repo,read:user,user:email,read:org"


@pytest.fixture(autouse=True)
def _clear_github_cache():
    """The router caches upstream responses (#1512) — isolate each test."""
    from routers.integrations import github as gh_router

    gh_router.clear_github_cache()
    yield
    gh_router.clear_github_cache()


@pytest.fixture(autouse=True)
def _purge_github_rows(db_session):
    """Purge github_* rows written by endpoint commits.

    Endpoint-driven ``db.commit()`` calls run inside the ASGI portal thread
    and can durably commit under the SQLite StaticPool test engine (same
    hazard the webhook fixture documents in test_github.py) — delete at the
    Connection level so no residue leaks into the next test.
    """
    yield
    try:
        db_session.rollback()
        bind = db_session.get_bind()
        bind.execute(delete(GitHubEvent))
        bind.execute(delete(GitHubItem))
        bind.execute(delete(GitHubRepo))
        bind.execute(delete(GitHubOrg))
        bind.commit()
    except Exception:  # noqa: S110 — teardown best-effort; conftest wipes residue anyway
        pass


@pytest.fixture
def token_mode(monkeypatch):
    monkeypatch.setattr("routers.integrations.github.settings.github_token", "tok")
    monkeypatch.setattr("routers.integrations.github.settings.github_username", "")


def _resp(json_data, headers=None):
    r = MagicMock()
    r.json.return_value = json_data
    r.raise_for_status.return_value = None
    r.headers = httpx.Headers(headers or {})
    return r


def _error_resp(status: int, headers=None):
    request = MagicMock()
    response = MagicMock()
    response.status_code = status
    response.headers = httpx.Headers(headers or {})
    response.json.side_effect = ValueError("not json")
    r = MagicMock()
    r.raise_for_status.side_effect = httpx.HTTPStatusError(f"status {status}", request=request, response=response)
    r.headers = response.headers
    return r


def _org(login="joidy-org", org_id=42, **kw):
    return {
        "login": login,
        "id": org_id,
        "avatar_url": f"https://avatars.githubusercontent.com/u/{org_id}",
        "description": "An org",
        "url": f"https://api.github.com/orgs/{login}",
        **kw,
    }


def _gh_repo(full_name, owner_login="joidy-org", repo_id=1, owner_type="Organization", **kw):
    owner, name = full_name.split("/")
    return {
        "id": repo_id,
        "name": name,
        "full_name": full_name,
        "description": "desc",
        "private": False,
        "html_url": f"https://github.com/{full_name}",
        "default_branch": "main",
        "updated_at": "2026-01-01T00:00:00Z",
        "owner": {
            "login": owner_login,
            "id": 42,
            "avatar_url": "https://avatars.githubusercontent.com/u/42",
            "type": owner_type,
        },
        **kw,
    }


# ─── OAuth scope ─────────────────────────────────────────────────────────────


def test_oauth_scopes_include_read_org(client):
    resp = client.get(f"{GH}/oauth/scopes")
    assert resp.status_code == 200
    data = resp.json()
    assert "read:org" in data["scopes"]
    assert data["descriptions"]["read:org"]
    # #2505: vault-git needs private repos — "repo" is now granted; only
    # "workflow" (GitHub Actions) remains outside the scope set.
    assert "repo" in data["scopes"]
    assert data["descriptions"]["repo"]
    assert "workflow" not in data["scopes"]


def test_device_flow_requests_read_org_scope(client, monkeypatch):
    monkeypatch.setattr("routers.integrations.github.settings.github_client_id", "my-client-id")
    monkeypatch.setattr("config.settings.secret_key", "test-secret")

    post = AsyncMock(
        return_value=_resp(
            {
                "device_code": "dev123",
                "user_code": "ABCD-1234",
                "verification_uri": "https://github.com/login/device",
                "expires_in": 900,
                "interval": 5,
            }
        )
    )
    with patch("httpx.AsyncClient.post", new=post):
        resp = client.get(f"{GH}/oauth/device/start")
    assert resp.status_code == 200
    assert "read:org" in post.call_args.kwargs["json"]["scope"].split()


# ─── GET /orgs ────────────────────────────────────────────────────────────────


def test_orgs_requires_token(client, monkeypatch):
    monkeypatch.setattr("routers.integrations.github.settings.github_token", "")
    monkeypatch.setattr("routers.integrations.github.settings.github_username", "")
    resp = client.get(f"{GH}/orgs")
    assert resp.status_code == 400


def test_orgs_requires_auth(client_no_auth, token_mode):
    resp = client_no_auth.get(f"{GH}/orgs")
    assert resp.status_code == 401


def test_orgs_lists_user_orgs(client, db_session, token_mode):
    get = AsyncMock(return_value=_resp([_org(), _org("other-org", 77)]))
    with patch("httpx.AsyncClient.get", new=get):
        resp = client.get(f"{GH}/orgs")

    assert resp.status_code == 200
    orgs = resp.json()["orgs"]
    assert [o["login"] for o in orgs] == ["joidy-org", "other-org"]
    assert orgs[0]["id"] == 42
    assert orgs[0]["avatarUrl"].endswith("/u/42")
    assert orgs[0]["avatar_url"].endswith("/u/42")
    assert get.call_args.args[0].endswith("/user/orgs")

    # The listing is upserted into github_orgs.
    rows = db_session.execute(select(GitHubOrg).order_by(GitHubOrg.login)).scalars().all()
    assert [r.login for r in rows] == ["joidy-org", "other-org"]
    assert rows[0].external_id == 42


# ─── GET /orgs/{org} ──────────────────────────────────────────────────────────


def test_org_details(client, db_session, token_mode):
    payload = _org(
        name="Joidy Org",
        html_url="https://github.com/joidy-org",
        blog="https://joidy.dev",
        location="Earth",
        email="hi@joidy.dev",
        public_repos=3,
        created_at="2020-01-01T00:00:00Z",
        updated_at="2026-01-01T00:00:00Z",
    )
    get = AsyncMock(return_value=_resp(payload))
    with patch("httpx.AsyncClient.get", new=get):
        resp = client.get(f"{GH}/orgs/joidy-org")

    assert resp.status_code == 200
    org = resp.json()["org"]
    assert org["login"] == "joidy-org"
    assert org["name"] == "Joidy Org"
    assert org["public_repos"] == 3
    assert get.call_args.args[0].endswith("/orgs/joidy-org")

    row = db_session.execute(select(GitHubOrg).where(GitHubOrg.login == "joidy-org")).scalar_one()
    assert row.name == "Joidy Org"


def test_org_name_validation(client, token_mode):
    resp = client.get(f"{GH}/orgs/bad%20name")
    assert resp.status_code == 400
    # Bare ".." would resolve to a different endpoint upstream after
    # normalization; encoded so the router sees the literal segment (#1318).
    resp = client.get(f"{GH}/orgs/%2E%2E")
    assert resp.status_code == 400


# ─── GET /orgs/{org}/repos ────────────────────────────────────────────────────


def test_org_repos_shape_and_pagination_passthrough(client, token_mode):
    repos = [_gh_repo("joidy-org/notes", repo_id=10), _gh_repo("joidy-org/wiki", repo_id=11)]
    get = AsyncMock(return_value=_resp(repos))
    with patch("httpx.AsyncClient.get", new=get):
        resp = client.get(
            f"{GH}/orgs/joidy-org/repos",
            params={"page": 2, "per_page": 5, "type": "public", "sort": "pushed"},
        )

    assert resp.status_code == 200
    data = resp.json()["repos"]
    assert [r["full_name"] for r in data] == ["joidy-org/notes", "joidy-org/wiki"]
    # Same shape as GET /repos — including the palette color
    assert data[0]["color"].startswith("#")
    assert data[0]["default_branch"] == "main"

    assert get.call_args.args[0].endswith("/orgs/joidy-org/repos")
    params = get.call_args.kwargs["params"]
    assert params == {"page": 2, "per_page": 5, "type": "public", "sort": "pushed"}


def test_org_repos_invalid_sort(client, token_mode):
    resp = client.get(f"{GH}/orgs/joidy-org/repos", params={"sort": "nope"})
    assert resp.status_code == 422


def test_org_repos_syncs_to_db_and_flags_stale(client, db_session, token_mode):
    # First fetch: two repos, complete listing (short first page).
    repos = [_gh_repo("joidy-org/notes", repo_id=10), _gh_repo("joidy-org/wiki", repo_id=11)]
    with patch("httpx.AsyncClient.get", new=AsyncMock(return_value=_resp(repos))):
        resp = client.get(f"{GH}/orgs/joidy-org/repos")
    assert resp.status_code == 200

    org_row = db_session.execute(select(GitHubOrg).where(GitHubOrg.login == "joidy-org")).scalar_one()
    rows = db_session.execute(select(GitHubRepo).order_by(GitHubRepo.full_name)).scalars().all()
    assert [r.full_name for r in rows] == ["joidy-org/notes", "joidy-org/wiki"]
    assert all(r.org_id == org_row.id for r in rows)
    assert all(r.removed is False for r in rows)

    # Second fetch: 'wiki' gone upstream → flagged removed, never hard-deleted.
    with patch("httpx.AsyncClient.get", new=AsyncMock(return_value=_resp([_gh_repo("joidy-org/notes", repo_id=10)]))):
        resp = client.get(f"{GH}/orgs/joidy-org/repos")
    assert resp.status_code == 200

    db_session.expire_all()
    wiki = db_session.execute(select(GitHubRepo).where(GitHubRepo.full_name == "joidy-org/wiki")).scalar_one()
    assert wiki.removed is True
    notes = db_session.execute(select(GitHubRepo).where(GitHubRepo.full_name == "joidy-org/notes")).scalar_one()
    assert notes.removed is False


# ─── GET /orgs/{org}/repos/{repo}/branches ────────────────────────────────────


def test_org_repo_branches(client, token_mode):
    branches = [
        {"name": "main", "protected": True, "commit": {"sha": "abc123"}},
        {"name": "dev", "protected": False, "commit": {"sha": "def456"}},
    ]
    get = AsyncMock(return_value=_resp(branches))
    with patch("httpx.AsyncClient.get", new=get):
        resp = client.get(f"{GH}/orgs/joidy-org/repos/notes/branches")

    assert resp.status_code == 200
    data = resp.json()["branches"]
    assert data == [
        {"name": "main", "protected": True, "commit_sha": "abc123"},
        {"name": "dev", "protected": False, "commit_sha": "def456"},
    ]
    assert get.call_args.args[0].endswith("/repos/joidy-org/notes/branches")


# ─── Upstream error mapping (#766) ────────────────────────────────────────────


def test_upstream_401_signals_reauth(client, token_mode):
    get = AsyncMock(return_value=_error_resp(401))
    with patch("httpx.AsyncClient.get", new=get):
        resp = client.get(f"{GH}/orgs")
    assert resp.status_code == 428
    assert resp.json()["detail"]["reauth_required"] is True


def test_upstream_403_forbidden(client, token_mode):
    get = AsyncMock(return_value=_error_resp(403))
    with patch("httpx.AsyncClient.get", new=get):
        resp = client.get(f"{GH}/orgs/joidy-org/repos")
    assert resp.status_code == 403
    assert resp.json()["detail"] == "forbidden"


def test_upstream_404_not_found(client, token_mode):
    get = AsyncMock(return_value=_error_resp(404))
    with patch("httpx.AsyncClient.get", new=get):
        resp = client.get(f"{GH}/orgs/ghost-org")
    assert resp.status_code == 404
    assert resp.json()["detail"] == "org or repo not found"


def test_upstream_429_rate_limited(client, token_mode):
    get = AsyncMock(return_value=_error_resp(429, {"retry-after": "60"}))
    with patch("httpx.AsyncClient.get", new=get):
        resp = client.get(f"{GH}/orgs")
    assert resp.status_code == 429
    assert resp.json()["detail"] == "rate limited"
    assert resp.headers["retry-after"] == "60"


# ─── X-OAuth-Scopes → 428 re-auth enforcement (#766) ──────────────────────────


def test_missing_read_org_scope_signals_reauth(client, token_mode):
    """A token minted before #766 lacks read:org → 428, no silent downgrade."""
    stale_headers = {"x-oauth-scopes": "public_repo,read:user,user:email"}
    get = AsyncMock(return_value=_resp([_org()], headers=stale_headers))
    with patch("httpx.AsyncClient.get", new=get):
        resp = client.get(f"{GH}/orgs")
    assert resp.status_code == 428
    detail = resp.json()["detail"]
    assert detail["reauth_required"] is True
    assert detail["required_scope"] == "read:org, repo"


def test_missing_repo_scope_signals_reauth(client, token_mode):
    """A token minted before #2505 lacks repo → private vault repos need re-auth."""
    stale_headers = {"x-oauth-scopes": "public_repo,read:user,user:email,read:org"}
    get = AsyncMock(return_value=_resp([_org()], headers=stale_headers))
    with patch("httpx.AsyncClient.get", new=get):
        resp = client.get(f"{GH}/orgs")
    assert resp.status_code == 428
    assert resp.json()["detail"]["reauth_required"] is True


def test_scope_enforcement_applies_to_existing_endpoints(client, token_mode):
    """The re-auth signal fires on the next integration call, not just /orgs."""
    stale_headers = {"x-oauth-scopes": "public_repo,read:user,user:email"}
    repo = {
        "id": 1,
        "name": "r",
        "full_name": "octocat/r",
        "html_url": "u",
        "updated_at": "2026-01-01T00:00:00Z",
    }
    get = AsyncMock(return_value=_resp([repo], headers=stale_headers))
    with patch("httpx.AsyncClient.get", new=get):
        resp = client.get(f"{GH}/repos")
    assert resp.status_code == 428


def test_granted_read_org_scope_passes(client, token_mode):
    get = AsyncMock(return_value=_resp([_org()], headers={"x-oauth-scopes": _ORG_SCOPES}))
    with patch("httpx.AsyncClient.get", new=get):
        resp = client.get(f"{GH}/orgs")
    assert resp.status_code == 200


def test_no_scopes_header_skips_check(client, token_mode):
    """Fine-grained PATs / App tokens omit X-OAuth-Scopes → no false 428."""
    get = AsyncMock(return_value=_resp([_org()], headers={}))
    with patch("httpx.AsyncClient.get", new=get):
        resp = client.get(f"{GH}/orgs")
    assert resp.status_code == 200


# ─── Service-layer sync helpers ───────────────────────────────────────────────


def test_sync_orgs_to_db_upserts(db_session):
    assert gh_svc.sync_orgs_to_db(db_session, [_org(), _org("other", 77)]) == 2
    # Re-sync updates existing rows instead of duplicating
    assert gh_svc.sync_orgs_to_db(db_session, [_org(description="new desc")]) == 1
    rows = db_session.execute(select(GitHubOrg).order_by(GitHubOrg.login)).scalars().all()
    assert len(rows) == 2
    mine = next(r for r in rows if r.login == "joidy-org")
    assert mine.description == "new desc"


def test_sync_repos_to_db_links_org_and_flags_stale(db_session):
    repos = [_gh_repo("joidy-org/a", repo_id=1), _gh_repo("joidy-org/b", repo_id=2)]
    stats = gh_svc.sync_repos_to_db(db_session, repos, org_login="joidy-org", complete=True)
    assert stats["created"] == 2 and stats["removed"] == 0
    assert stats["org_id"] is not None

    # Partial page: no stale flagging without `complete`.
    stats = gh_svc.sync_repos_to_db(db_session, [repos[0]], org_login="joidy-org", complete=False)
    assert stats["updated"] == 1 and stats["removed"] == 0
    b = db_session.execute(select(GitHubRepo).where(GitHubRepo.full_name == "joidy-org/b")).scalar_one()
    assert b.removed is False

    # Complete listing missing 'b' → soft-removed, row still present.
    stats = gh_svc.sync_repos_to_db(db_session, [repos[0]], org_login="joidy-org", complete=True)
    assert stats["removed"] == 1
    db_session.expire_all()
    b = db_session.execute(select(GitHubRepo).where(GitHubRepo.full_name == "joidy-org/b")).scalar_one()
    assert b.removed is True


def test_sync_repos_to_db_personal_repos_have_no_org(db_session):
    stats = gh_svc.sync_repos_to_db(db_session, [_gh_repo("octocat/solo", owner_login="octocat", owner_type="User")])
    assert stats["org_id"] is None
    row = db_session.execute(select(GitHubRepo).where(GitHubRepo.full_name == "octocat/solo")).scalar_one()
    assert row.org_id is None
