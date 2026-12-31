import asyncio
import hashlib
import hmac
import json
import logging
import re
import time
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from config import settings
from database import get_db
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from models.github import (
    GitHubEvent,
    GitHubEventType,
    GitHubItem,
    GitHubItemType,
    GitHubRepo,
)
from pydantic import BaseModel, Field
from services import github_service as gh_svc
from services import integration_token_service as its
from services import oauth_state
from services.auth_service import get_current_user
from services.env_file import validate_env_value, write_env
from services.http_client import http_client
from services.vault_paths import DEFAULT_VAULT_ID, vault_id_for_user
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/integrations/github", tags=["integrations"])

# GitHub's servers cannot present a JWT, so the delivery endpoint lives on a
# separate router mounted WITHOUT the auth dependency (see main.py). It
# authenticates each call via the X-Hub-Signature-256 HMAC instead (#1318).
webhook_router = APIRouter(prefix="/integrations/github", tags=["integrations"])

GITHUB_API = "https://api.github.com"

# GitHub owner/repo names are interpolated into api.github.com request paths;
# anything outside this charset could smuggle extra path segments, queries or
# traversal into the upstream URL (#1318). Bare "." and ".." are rejected too
# because they resolve to a different endpoint after normalization.
_REPO_PART_RE = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")
_FULL_NAME_RE = r"^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$"


def _repo_part(value: str) -> str:
    """Return ``value`` when it is a safe GitHub owner/repo name, else 400."""
    if not _REPO_PART_RE.fullmatch(value) or value in (".", ".."):
        raise HTTPException(status_code=400, detail="Invalid owner or repository name")
    return value


def _repo_full_name_parts(full_name: str) -> tuple[str, str]:
    """Split and validate an ``owner/repo`` string."""
    parts = full_name.split("/")
    if len(parts) != 2:
        raise HTTPException(status_code=400, detail="Invalid format. Use owner/repo")
    return _repo_part(parts[0]), _repo_part(parts[1])


class GitHubRepoCreate(BaseModel):
    full_name: str = Field(..., pattern=_FULL_NAME_RE, description="Owner/repo format")
    auto_sync: bool = Field(default=False, description="Enable auto-sync for this repo")


class GitHubIssueCreate(BaseModel):
    repo_full_name: str = Field(..., pattern=_FULL_NAME_RE, description="Owner/repo format")
    title: str = Field(..., min_length=1, max_length=500)
    body: str = Field(default="", max_length=65536)
    labels: list[str] = Field(default_factory=list, max_length=20)


class DevicePollRequest(BaseModel):
    """Redemption handle minted by ``/oauth/device/start`` (#1318).

    The raw ``device_code`` never leaves the server; polling submits this
    HMAC-sealed token so a leaked value cannot redeem a different code and
    no secret ever travels in a query string.
    """

    poll_token: str = Field(..., min_length=1, max_length=2048)


class RevokeTokenRequest(BaseModel):
    token: str | None = Field(
        default=None,
        max_length=512,
        description="Token to revoke; defaults to the configured token",
    )


class GitHubIssueUpdate(BaseModel):
    title: str | None = None
    body: str | None = None
    state: str | None = None
    labels: list[str] | None = None


class GitHubGoalLink(BaseModel):
    goal_id: int = Field(..., description="Goal ID to link")


class CreateIssueRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=500)
    body: str | None = Field(default=None, max_length=65536)
    labels: list[str] = Field(default_factory=list, max_length=20)


class CreateCommentRequest(BaseModel):
    body: str = Field(..., min_length=1, max_length=65536)


_INIT_REPO_NAME_RE = r"^[a-z0-9]([a-z0-9-])*[a-z0-9]$"
_BRANCH_NAME_RE = r"^[A-Za-z0-9][A-Za-z0-9._/-]*$"

# init-repo failure contract (#2277): the worker's ``failedStep`` values are
# whitelisted and each maps to a fixed, client-safe message — the raw worker
# ``detail`` (git stderr, filesystem paths) stays in server logs only.
_INIT_REPO_FAILED_STEPS = ("init", "remote", "gitignore", "commit", "push")
_INIT_REPO_STEP_MESSAGES = {
    "init": "Vault git initialization failed",
    "remote": "Failed to configure the vault git remote",
    "gitignore": "Failed to write the vault .gitignore",
    "commit": "Failed to create the initial commit",
    "push": "Failed to push the initial commit to GitHub",
}


class InitVaultRepoRequest(BaseModel):
    name: str = Field(
        ...,
        min_length=2,
        max_length=100,
        pattern=_INIT_REPO_NAME_RE,
        description="Repository name (lowercase alphanumeric and hyphens, no spaces)",
    )
    description: str | None = Field(default=None, max_length=350)
    private: bool = Field(default=True, description="Create a private repository (default: true)")
    org: str | None = Field(default=None, max_length=100, description="Optional GitHub organization login")
    branch: str = Field(
        default="main",
        min_length=1,
        max_length=200,
        pattern=_BRANCH_NAME_RE,
        description="Initial branch name (default: main)",
    )
    commit_message: str = Field(
        default="Initial commit from Joidy",
        min_length=1,
        max_length=500,
        description="Initial commit message",
    )
    auto_push: bool = Field(
        default=True,
        description="Push initial commit to GitHub; false creates repo and local commit without pushing",
    )


def _headers(optional: bool = False, token: str | None = None) -> dict[str, str]:
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "Joidy-App",
    }
    # ``token`` is the caller's resolved per-user credential (#2594): the
    # env-token fallback decision lives in resolve_github_token (bootstrap
    # user only). Re-injecting GITHUB_TOKEN here would lend the bootstrap
    # identity to any tenant with no grant — fail closed instead.
    if token:
        headers["Authorization"] = f"Bearer {token}"
    elif not optional:
        raise HTTPException(status_code=400, detail="GitHub token not configured")
    return headers


async def _fetch(
    url: str,
    params: dict | None = None,
    optional_auth: bool = False,
    token: str | None = None,
) -> Any:
    async with http_client(timeout=30.0) as client:
        r = await client.get(
            f"{GITHUB_API}{url}",
            headers=_headers(optional=optional_auth, token=token),
            params=params or {},
        )
        gh_svc.check_response(r, token)
        return r.json()


async def _post(
    url: str,
    data: dict[str, Any] | None = None,
    token: str | None = None,
) -> dict[str, Any]:
    async with http_client(timeout=30.0) as client:
        r = await client.post(f"{GITHUB_API}{url}", headers=_headers(token=token), json=data)
        gh_svc.check_response(r, token)
        return dict(r.json())


async def _patch(url: str, data: dict[str, Any], token: str | None = None) -> dict[str, Any]:
    async with http_client(timeout=30.0) as client:
        r = await client.patch(f"{GITHUB_API}{url}", headers=_headers(token=token), json=data)
        gh_svc.check_response(r, token)
        return dict(r.json())


async def _delete(url: str, token: str | None = None) -> None:
    async with http_client(timeout=30.0) as client:
        r = await client.delete(f"{GITHUB_API}{url}", headers=_headers(token=token))
        gh_svc.check_response(r, token)


async def _resolve_token(db: Session, user_id: int) -> str | None:
    """The caller's effective GitHub credential (#2594), read off the loop."""
    return await asyncio.to_thread(gh_svc.resolve_github_token, db, user_id)


# ── Upstream response cache (#1512) ──────────────────────────────────────
# A dashboard mount used to fan out into ~70 concurrent api.github.com calls
# (status + repos + per-endpoint gathers over repos[:15], no caching). The
# Search API below plus this short TTL keep repeat mounts from re-hitting
# GitHub — the layout status bar and the dashboard widget request different
# filters, so the client's in-flight GET dedup can't dedup them.
_CACHE_TTL_S = 120.0
_CACHE_MAX_ENTRIES = 64
_cache: dict[str, tuple[float, Any]] = {}
_cache_lock = asyncio.Lock()


def clear_github_cache() -> None:
    _cache.clear()


def _cache_ns(token: str | None) -> str:
    """Credential-scoped cache namespace (#2594).

    Responses are keyed by identity — a cached page fetched under one user's
    grant must never be served to another caller's request.
    """
    effective = token or "anon"
    return hashlib.sha256(effective.encode()).hexdigest()[:12]


async def _cached_fetch(
    key: str,
    url: str,
    params: dict | None = None,
    ttl: float = _CACHE_TTL_S,
    optional_auth: bool = False,
    token: str | None = None,
) -> Any:
    key = f"{_cache_ns(token)}:{key}"
    now = time.monotonic()
    async with _cache_lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < ttl:
            return hit[1]
    data = await _fetch(url, params, optional_auth=optional_auth, token=token)
    async with _cache_lock:
        _cache[key] = (now, data)
        if len(_cache) > _CACHE_MAX_ENTRIES:
            _cache.clear()
    return data


# ── Search-based issue/PR listing (#1512) ────────────────────────────────
# One /search/issues call replaces the previous per-repo gather (up to 15
# concurrent calls with state=all&per_page=50 each — tens of MB parsed on the
# single uvicorn event loop, stalling every other endpoint). `involves:`
# covers authored/assigned/mentioned items for filter=all.


def _search_query(filter_: str, state: str, item_type: str, login: str) -> str:
    q = f"type:{item_type}"
    if filter_ == "created":
        # `author:` — `creator:` resolves differently in the Search API and
        # returns zero results for this use case (#1512).
        q += f" author:{login}"
    elif filter_ == "assigned":
        q += f" assignee:{login}"
    else:
        q += f" involves:{login}"
    if state in ("open", "closed"):
        q += f" is:{state}"
    return q


async def _search_issues(
    query: str,
    per_page: int,
    sort: str = "created",
    token: str | None = None,
) -> dict[str, Any]:
    return dict(
        await _cached_fetch(
            f"search:{query}:{per_page}:{sort}",
            "/search/issues",
            {"q": query, "per_page": per_page, "sort": sort, "order": "desc"},
            optional_auth=not token,
            token=token,
        )
    )


def _item_repo(item: dict) -> str:
    repo_url = item.get("repository_url", "")
    return repo_url.split("/repos/")[-1] if "/repos/" in repo_url else ""


async def _github_login(token: str | None = None) -> str | None:
    """Resolve the login used for search qualifiers, cached for 5 min."""
    if token:
        user = await _cached_fetch("user", "/user", ttl=300.0, token=token)
        login = user.get("login")
        return str(login) if login is not None else None
    return settings.github_username or None


@router.get("/status")
async def github_status(db: Session = Depends(get_db), user_id: int = Depends(get_current_user)) -> Any:
    token = await _resolve_token(db, user_id)
    if token:
        try:
            user = await _cached_fetch("user", "/user", ttl=60.0, token=token)
            return {"connected": True, "username": user.get("login")}
        except Exception as e:  # noqa: BLE001 — status must not fail on upstream errors
            if isinstance(e, HTTPException) and e.status_code == 428:
                raise  # missing read:org → surface the re-auth signal (#766)
            logger.warning("github status: /user fetch failed", exc_info=True)
            return {"connected": False, "username": None}

    if settings.github_username:
        try:
            user = await _cached_fetch(
                f"user:{settings.github_username}",
                f"/users/{settings.github_username}",
                ttl=60.0,
                optional_auth=True,
            )
            return {"connected": True, "username": user.get("login") or settings.github_username}
        except Exception as e:  # noqa: BLE001 — status must not fail on upstream errors
            if isinstance(e, HTTPException) and e.status_code == 428:
                raise  # missing read:org → surface the re-auth signal (#766)
            logger.warning("github status: /users/%s fetch failed", settings.github_username, exc_info=True)
            return {"connected": False, "username": None}

    return {"connected": False, "username": None}


@router.get("/user")
async def github_connected_user(db: Session = Depends(get_db), user_id: int = Depends(get_current_user)) -> Any:
    """The GitHub profile behind the caller's credential (#2594)."""
    token = await _resolve_token(db, user_id)
    if token:
        return await _fetch("/user", token=token)
    if settings.github_username:
        return await _fetch(f"/users/{settings.github_username}", optional_auth=True, token=token)
    raise HTTPException(status_code=400, detail="GitHub token or username not configured")


# Paletas de colores para repos (tema oscuro = colores claros, tema claro = colores oscuros)
REPO_PALETTES = [
    ["#7C3AED", "#A78BFA", "#C4B5FD"],  # Violeta
    ["#0EA5E9", "#38BDF8", "#7DD3FC"],  # Cyan
    ["#F59E0B", "#FBBF24", "#FCD34D"],  # Amber
    ["#10B981", "#34D399", "#6EE7B7"],  # Emerald
    ["#EF4444", "#F87171", "#FCA5A5"],  # Red
    ["#EC4899", "#F472B6", "#F9A8D4"],  # Pink
    ["#8B5CF6", "#A78BFA", "#C4B5FD"],  # Purple
    ["#06B6D4", "#22D3EE", "#67E8F9"],  # Teal
    ["#F97316", "#FB923C", "#FDBA74"],  # Orange
    ["#6366F1", "#818CF8", "#A5B4FC"],  # Indigo
]


def get_repo_color(repo_name: str, is_dark: bool = True) -> str:
    """Genera un color consistente para un repo basado en su nombre."""
    hash_val = sum(ord(c) * (idx + 1) for idx, c in enumerate(repo_name))
    palette_idx = hash_val % len(REPO_PALETTES)
    color_idx = 0 if is_dark else 2
    return REPO_PALETTES[palette_idx][color_idx]


@router.get("/repos")
async def list_repos(
    page: int = Query(1, ge=1),
    per_page: int = Query(30, ge=1, le=100),
    sort: str = Query("updated", pattern="^(created|updated|pushed|full_name)$"),
    type: str = Query("all", pattern="^(all|owner|public|private|member)$"),
    affiliation: str = Query(
        "owner,collaborator,organization_member",
        pattern="^(owner|collaborator|organization_member)(,(owner|collaborator|organization_member))*$",
    ),
    is_dark: bool = Query(True, description="Usar colores claros para tema oscuro"),
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Any:
    token = await _resolve_token(db, user_id)
    if token:
        # ``type``/``affiliation`` are /user/repos-only knobs (#2505): with the
        # ``repo`` scope they surface private and collaborator/org-member
        # repositories that the default owner-only listing hides.
        repos = await _cached_fetch(
            f"repos:{page}:{per_page}:{sort}:{type}:{affiliation}",
            "/user/repos",
            {
                "page": page,
                "per_page": per_page,
                "sort": sort,
                "type": type,
                "affiliation": affiliation,
            },
            token=token,
        )
    elif settings.github_username:
        repos = await _cached_fetch(
            f"repos:{settings.github_username}:{page}:{per_page}:{sort}",
            f"/users/{settings.github_username}/repos",
            {"page": page, "per_page": per_page, "sort": sort},
            optional_auth=True,
            token=token,
        )
    else:
        repos = []

    return {
        "repos": [
            {
                "id": r["id"],
                "name": r["name"],
                "full_name": r["full_name"],
                "description": r.get("description"),
                "private": r.get("private", False),
                "url": r["html_url"],
                "default_branch": r.get("default_branch", "main"),
                "stargazers_count": r.get("stargazers_count", 0),
                "updated_at": r["updated_at"],
                "color": get_repo_color(r["full_name"], is_dark),
            }
            for r in repos
        ]
    }


@router.get("/repos/{owner}/{repo}")
async def get_repo(
    owner: str,
    repo: str,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Any:
    owner, repo = _repo_part(owner), _repo_part(repo)
    token = await _resolve_token(db, user_id)
    return await _fetch(f"/repos/{owner}/{repo}", optional_auth=True, token=token)


@router.post("/repos/db")
async def add_repo_to_db(
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
    full_name: str = Query(..., max_length=201, description="owner/repo"),
) -> Any:
    owner, name = _repo_full_name_parts(full_name)
    token = await _resolve_token(db, user_id)

    try:
        gh_repo = await _fetch(f"/repos/{owner}/{name}", token=token)
    except HTTPException:
        raise  # upstream-mapped errors (428/403/404/429) keep their envelope
    except Exception:
        raise HTTPException(status_code=404, detail="Repo not found") from None

    return await asyncio.to_thread(_add_repo_row, db, full_name, name, gh_repo, user_id)


def _add_repo_row(db: Session, full_name: str, name: str, gh_repo: dict, user_id: int) -> dict:
    """Dedup-check + insert a tracked repo — runs off the event loop."""
    # Two users may legitimately track the same upstream repo (#2594).
    existing = db.execute(
        select(GitHubRepo).where(GitHubRepo.full_name == full_name, GitHubRepo.user_id == user_id)
    ).scalar_one_or_none()
    if existing:
        raise HTTPException(status_code=400, detail="Repo already tracked")

    repo = GitHubRepo(
        user_id=user_id,
        name=name,
        full_name=gh_repo["full_name"],
        description=gh_repo.get("description"),
        url=gh_repo["html_url"],
        default_branch=gh_repo.get("default_branch", "main"),
        is_private=gh_repo.get("private", False),
    )
    db.add(repo)
    db.commit()
    db.refresh(repo)

    return {"id": repo.id, "full_name": repo.full_name, "status": repo.status.value}


@router.get("/repos/db")
def list_repos_in_db(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Any:
    repos = (
        db.execute(select(GitHubRepo).where(GitHubRepo.user_id == user_id).offset(offset).limit(limit)).scalars().all()
    )
    return {
        "repos": [
            {
                "id": r.id,
                "name": r.name,
                "full_name": r.full_name,
                "status": r.status.value,
                "org_id": r.org_id,
                "removed": r.removed,
                "last_synced_at": r.last_synced_at.isoformat() if r.last_synced_at else None,
            }
            for r in repos
        ]
    }


@router.delete("/repos/db/{repo_id}")
def remove_repo_from_db(
    repo_id: int,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Any:
    repo = db.get(GitHubRepo, repo_id)
    if not repo or repo.user_id != user_id:
        raise HTTPException(status_code=404, detail="Repo not found")

    # One DELETE statement instead of a duplicate SELECT + per-row db.delete()
    # (#1526). Repo-scoped rows also carry ondelete="CASCADE", but deleting
    # explicitly keeps the route correct even where FK enforcement is off.
    db.execute(delete(GitHubItem).where(GitHubItem.repo_id == repo_id))

    db.delete(repo)
    db.commit()

    return {"status": "deleted", "repo_id": repo_id}


# ── Organizations (#766) ────────────────────────────────────────────────
# Org browsing needs the read:org scope; tokens minted before #766 get a
# 428 + reauth_required signal from the X-OAuth-Scopes check inside
# github_service instead of a silent downgrade.


def _upsert_org_commit(db: Session, data: dict, user_id: int) -> None:
    """Best-effort org upsert + commit — runs off the event loop."""
    gh_svc.upsert_org(db, data, user_id=user_id)
    db.commit()


def _org_shape(o: dict) -> dict:
    """Map a ``/user/orgs`` or ``/orgs/{org}`` payload to the org shape."""
    avatar = o.get("avatar_url")
    return {
        "login": o["login"],
        "id": o["id"],
        # Both spellings: avatar_url keeps the snake_case convention of the
        # sibling endpoints; avatarUrl matches the #766 contract verbatim.
        "avatar_url": avatar,
        "avatarUrl": avatar,
        "name": o.get("name"),
        "description": o.get("description"),
        "url": o.get("html_url") or o.get("url"),
    }


@router.get("/orgs")
async def list_orgs(db: Session = Depends(get_db), user_id: int = Depends(get_current_user)) -> Any:
    """List the organizations the authenticated GitHub user belongs to."""
    token = await _resolve_token(db, user_id)
    orgs = await gh_svc.get_orgs(token=token)
    try:
        await asyncio.to_thread(gh_svc.sync_orgs_to_db, db, orgs, user_id)
    except Exception:
        logger.warning("github_orgs sync failed", exc_info=True)
    return {"orgs": [_org_shape(o) for o in orgs]}


@router.get("/orgs/{org}")
async def get_org_details(
    org: str,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Any:
    """Details for a single organization."""
    org = _repo_part(org)
    token = await _resolve_token(db, user_id)
    data = await gh_svc.get_org(org, token=token)
    try:
        await asyncio.to_thread(_upsert_org_commit, db, data, user_id)
    except Exception:
        logger.warning("github_orgs upsert failed", exc_info=True)
    org_shape = _org_shape(data)
    org_shape.update(
        {
            "html_url": data.get("html_url"),
            "blog": data.get("blog"),
            "location": data.get("location"),
            "email": data.get("email"),
            "public_repos": data.get("public_repos"),
            "created_at": data.get("created_at"),
            "updated_at": data.get("updated_at"),
        }
    )
    return {"org": org_shape}


@router.get("/orgs/{org}/repos")
async def list_org_repos(
    org: str,
    page: int = Query(1, ge=1),
    per_page: int = Query(30, ge=1, le=100),
    type: str = Query("all", pattern="^(all|public|private|forks|sources|member)$"),
    sort: str = Query("updated", pattern="^(created|updated|pushed|full_name)$"),
    is_dark: bool = Query(True, description="Usar colores claros para tema oscuro"),
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Any:
    """Repos of an org — same repo shape as ``GET /repos``, pass-through pagination."""
    org = _repo_part(org)
    token = await _resolve_token(db, user_id)
    repos = await gh_svc.get_org_repos(org, page=page, per_page=per_page, type_=type, sort=sort, token=token)
    try:
        # Stale-flagging is only safe once the org's entire repo set has been
        # seen: a short first page means no later pages exist.
        await asyncio.to_thread(
            gh_svc.sync_repos_to_db,
            db,
            repos,
            org_login=org,
            complete=(page == 1 and len(repos) < per_page),
            user_id=user_id,
        )
    except Exception:
        logger.warning("github_repos sync failed for org %s", org, exc_info=True)
    return {
        "repos": [
            {
                "id": r["id"],
                "name": r["name"],
                "full_name": r["full_name"],
                "description": r.get("description"),
                "private": r.get("private", False),
                "url": r["html_url"],
                "default_branch": r.get("default_branch", "main"),
                "stargazers_count": r.get("stargazers_count", 0),
                "updated_at": r["updated_at"],
                "color": get_repo_color(r["full_name"], is_dark),
            }
            for r in repos
        ]
    }


@router.get("/orgs/{org}/repos/{repo}/branches")
async def list_org_repo_branches(
    org: str,
    repo: str,
    page: int = Query(1, ge=1),
    per_page: int = Query(30, ge=1, le=100),
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Any:
    """Branch list for an org repo."""
    org, repo = _repo_part(org), _repo_part(repo)
    token = await _resolve_token(db, user_id)
    branches = await gh_svc.get_org_repo_branches(org, repo, page=page, per_page=per_page, token=token)
    return {
        "branches": [
            {
                "name": b["name"],
                "protected": b.get("protected", False),
                "commit_sha": b.get("commit", {}).get("sha"),
            }
            for b in branches
        ]
    }


@router.post("/vault/init-repo")
async def init_vault_repo_endpoint(
    payload: InitVaultRepoRequest,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> dict[str, Any]:
    """Create a GitHub repo, initialize git in the vault, commit, and push (#770).

    When ``auto_push`` is false, creates the GitHub repo and local commit
    without pushing. When GitHub repo creation succeeds but local git init or
    push fails, leaves the created repo in place and returns ``partial: true``
    with the failed step in ``detail`` (no destructive auto-delete).
    """
    if ".." in payload.branch or payload.branch.endswith(("/", ".lock")):
        raise HTTPException(status_code=422, detail="Invalid branch name")

    org = _repo_part(payload.org.strip()) if payload.org and payload.org.strip() else None

    # The init runs in the caller's own tenancy root (#2595) — the worker
    # resolves ``vault_id`` to ``{mount}/.users/{id}`` for non-bootstrap
    # users and links the repo under the scoped vault_id below.
    vault_id = vault_id_for_user(user_id)
    # Fail closed for members (#2595 review): ``create_repo`` would
    # otherwise mint the repo under the *owner's* GitHub account for any
    # authenticated user — credential lending at the API layer, the same
    # hole the worker-side token gate below closed for git push.
    # ``_resolve_token`` hands a member their own stored grant or ``None``
    # — never the bootstrap ``env:GITHUB_TOKEN`` (#2594) — so a member
    # with no grant cannot proceed.
    token = await _resolve_token(db, user_id)
    if vault_id != DEFAULT_VAULT_ID and token is None:
        raise HTTPException(
            status_code=403,
            detail="init-repo requires a per-user GitHub credential, which is not configured",
        )

    created = await gh_svc.create_repo(
        name=payload.name,
        description=payload.description,
        private=payload.private,
        org=org,
        token=token,
    )
    clear_github_cache()

    repo_url = created.get("html_url") or ""
    clone_url = created.get("clone_url") or (f"{repo_url}.git" if repo_url else "")
    full_name = created.get("full_name") or (f"{org}/{payload.name}" if org else payload.name)

    try:
        gh_svc.sync_repos_to_db(db, [created], org_login=org, complete=False, user_id=user_id)
    except Exception:
        logger.warning("github_repos sync failed after create_repo for %s", full_name, exc_info=True)

    # The worker receives the same vault-scoped credential resolved above —
    # the bootstrap PAT only ever rides along for the ``default`` vault,
    # never for ``user:{id}`` (private-repo read, vault exfiltration; same
    # hole as routers.vault._resolve_git_token).
    init_result = await gh_svc.init_vault_repo(
        clone_url,
        payload.branch,
        commit_message=payload.commit_message,
        auto_push=payload.auto_push,
        # ``token`` is the caller's resolved credential (#2594): the env
        # ``GITHUB_TOKEN`` only ever reaches the worker for the bootstrap
        # user — i.e. the ``default`` vault (#2595). A member's ``user:{id}``
        # init runs under their own stored grant or unauthenticated, never
        # the owner's PAT (private-repo read, vault exfiltration — same hole
        # as routers/vault._resolve_git_token).
        token=token,
        vault_id=vault_id,
    )

    if not init_result.get("ok"):
        failed_step = init_result.get("failedStep")
        if failed_step not in _INIT_REPO_FAILED_STEPS:
            failed_step = "init"
        # The repo was created on GitHub but a local/worker step failed —
        # a 502, not a 200 riding on ``ok: false``. The raw worker detail
        # (git stderr, paths) is logged server-side only; the client gets a
        # fixed per-step message plus the non-sensitive partial state (#2277).
        logger.warning(
            "init-repo partial failure for %s at step %s: %s",
            full_name,
            failed_step,
            init_result.get("detail"),
        )
        raise HTTPException(
            status_code=502,
            detail={
                "ok": False,
                "partial": True,
                "repoUrl": repo_url,
                "cloneUrl": clone_url,
                "fullName": full_name,
                "branch": init_result.get("branch") or payload.branch,
                "commitSha": init_result.get("commitSha"),
                "pushed": False,
                "remote": init_result.get("remote") or "origin",
                "gitignoreCreated": bool(init_result.get("gitignoreCreated", False)),
                "failedStep": failed_step,
                "message": _INIT_REPO_STEP_MESSAGES[failed_step],
            },
        )

    try:
        from models.vault_git import VaultGitLink

        from routers.vault import _notify_worker_reload

        link = db.query(VaultGitLink).filter(VaultGitLink.vault_id == vault_id).first()
        if link is None:
            link = VaultGitLink(vault_id=vault_id, repo_url=clone_url)
            db.add(link)
        else:
            link.repo_url = clone_url
        link.branch = init_result.get("branch") or payload.branch
        link.auth_ref = "env:GITHUB_TOKEN"
        db.commit()
        await _notify_worker_reload()
    except Exception:
        logger.warning("vault_git_link update failed after init-repo for %s", full_name, exc_info=True)

    return {
        "ok": True,
        "partial": False,
        "repoUrl": repo_url,
        "cloneUrl": clone_url,
        "fullName": full_name,
        "branch": init_result.get("branch") or payload.branch,
        "commitSha": init_result.get("commitSha"),
        "pushed": bool(init_result.get("pushed", False)),
        "remote": init_result.get("remote") or "origin",
        "gitignoreCreated": bool(init_result.get("gitignoreCreated", False)),
        "failedStep": None,
        "detail": init_result.get("detail") or "",
    }


async def _run_item_searches(
    filter_: str,
    item_state: str,
    item_type: str,
    login: str,
    per_page: int,
    token: str | None = None,
) -> tuple[dict, dict, dict]:
    """Fetch the items page plus total/open counts — ≤3 search calls (#1512).

    Duplicate queries (e.g. item_state == 'all' → items query == total query)
    are fetched once and reused.
    """
    item_q = _search_query(filter_, item_state, item_type, login)
    all_q = _search_query(filter_, "all", item_type, login)
    open_q = _search_query(filter_, "open", item_type, login)
    to_fetch = [(q, per_page if q == item_q else 1) for q in dict.fromkeys((item_q, all_q, open_q))]
    responses = await asyncio.gather(*(_search_issues(q, pp, token=token) for q, pp in to_fetch))
    by_q = dict(zip((q for q, _ in to_fetch), responses, strict=True))
    return by_q[item_q], by_q[all_q], by_q[open_q]


@router.get("/issues")
async def get_my_issues(
    state: str = Query("open", pattern="^(open|closed|all)$"),
    per_page: int = Query(30, le=100),
    filter: str = Query("created", pattern="^(all|created|assigned)$"),
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Any:
    empty = {
        "issues": [],
        "stats": {"total": 0, "open": 0, "closed": 0},
        "filter": filter,
    }
    try:
        token = await _resolve_token(db, user_id)
        login = await _github_login(token)
        if not login:
            return empty

        # created/assigned historically ignored `state` — the widget filters
        # client-side. Search makes keeping that contract cheap (#1512).
        item_state = "all" if filter in ("created", "assigned") else state
        items_res, total_res, open_res = await _run_item_searches(filter, item_state, "issue", login, per_page, token)
        total = total_res.get("total_count", 0)
        open_count = open_res.get("total_count", 0)
        return {
            "issues": [
                {
                    "id": i["id"],
                    "number": i["number"],
                    "title": i["title"],
                    "repo": _item_repo(i),
                    "url": i["html_url"],
                    "state": i["state"],
                    "labels": [lbl["name"] for lbl in i.get("labels", [])],
                    "author": i.get("user", {}).get("login", ""),
                    "created_at": i["created_at"],
                    "updated_at": i["updated_at"],
                }
                for i in items_res.get("items", [])
            ],
            "stats": {
                "total": total,
                "open": open_count,
                "closed": max(total - open_count, 0),
            },
            "filter": filter,
        }
    except Exception as e:
        if isinstance(e, HTTPException) and e.status_code == 428:
            raise  # missing read:org → surface the re-auth signal (#766)
        logger.exception("Error in get_my_issues")
        return empty


@router.get("/pulls")
async def get_my_pulls(
    state: str = Query("open", pattern="^(open|closed|all)$"),
    per_page: int = Query(30, le=100),
    filter: str = Query("created", pattern="^(all|created|assigned)$"),
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Any:
    empty = {
        "pulls": [],
        "stats": {"total": 0, "open": 0, "closed": 0, "draft": 0},
        "filter": filter,
    }
    try:
        token = await _resolve_token(db, user_id)
        login = await _github_login(token)
        if not login:
            return empty

        item_state = "all" if filter in ("created", "assigned") else state
        items_res, total_res, open_res = await _run_item_searches(filter, item_state, "pr", login, per_page, token)
        total = total_res.get("total_count", 0)
        open_count = open_res.get("total_count", 0)
        items = items_res.get("items", [])
        return {
            "pulls": [
                {
                    "id": p["id"],
                    "number": p["number"],
                    "title": p["title"],
                    "repo": _item_repo(p),
                    "url": p["html_url"],
                    "state": p["state"],
                    "draft": p.get("draft", False),
                    "merged_at": p.get("pull_request", {}).get("merged_at"),
                    "author": p.get("user", {}).get("login", ""),
                    "created_at": p.get("created_at"),
                    "updated_at": p["updated_at"],
                }
                for p in items
            ],
            "stats": {
                "total": total,
                "open": open_count,
                "closed": max(total - open_count, 0),
                "draft": len([p for p in items if p.get("draft")]),
            },
            "filter": filter,
        }
    except Exception as e:
        if isinstance(e, HTTPException) and e.status_code == 428:
            raise  # missing read:org → surface the re-auth signal (#766)
        logger.exception("Error in get_my_pulls")
        return empty


@router.get("/activity")
async def get_github_activity(
    since: str = Query(..., min_length=10),
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Any:
    """PRs/issues that changed state (closed/merged) at/after `since`.

    Backs the status-bar digest pill. Unlike /issues|/pulls — which list the
    newest *created* items for one filter — this searches `involves:` (covers
    authored, assigned, mentioned and commented items, i.e. the user's own
    merged PRs too) with a `closed:>=` qualifier sorted by update, so state
    changes on older items are actually visible. `closed:` is date-granular,
    so the client still filters by exact timestamp.
    """
    try:
        token = await _resolve_token(db, user_id)
        login = await _github_login(token)
        if not login:
            return {"prs": [], "issues": []}

        try:
            day = datetime.fromisoformat(since.replace("Z", "+00:00")).date().isoformat()
        except ValueError:
            day = (datetime.now(UTC) - timedelta(days=1)).date().isoformat()

        pr_q = f"type:pr involves:{login} is:closed closed:>={day}"
        issue_q = f"type:issue involves:{login} is:closed closed:>={day}"
        pr_res, issue_res = await asyncio.gather(
            _search_issues(pr_q, 50, sort="updated", token=token),
            _search_issues(issue_q, 50, sort="updated", token=token),
        )
    except Exception as e:
        if isinstance(e, HTTPException) and e.status_code == 428:
            raise  # missing read:org → surface the re-auth signal (#766)
        logger.exception("Error in get_github_activity")
        raise HTTPException(status_code=502, detail="GitHub activity unavailable") from e

    return {
        "prs": [
            {
                "id": p["id"],
                "number": p["number"],
                "title": p["title"],
                "repo": _item_repo(p),
                "url": p["html_url"],
                "state": p["state"],
                "draft": p.get("draft", False),
                "merged_at": p.get("pull_request", {}).get("merged_at"),
                "closed_at": p.get("closed_at"),
                "updated_at": p["updated_at"],
                "author": p.get("user", {}).get("login", ""),
            }
            for p in pr_res.get("items", [])
        ],
        "issues": [
            {
                "id": i["id"],
                "number": i["number"],
                "title": i["title"],
                "repo": _item_repo(i),
                "url": i["html_url"],
                "state": i["state"],
                "closed_at": i.get("closed_at"),
                "updated_at": i["updated_at"],
                "author": i.get("user", {}).get("login", ""),
            }
            for i in issue_res.get("items", [])
        ],
    }


@router.get("/repos/{owner}/{repo}/issues")
async def get_repo_issues(
    owner: str,
    repo: str,
    state: str = Query("open", pattern="^(open|closed|all)$"),
    per_page: int = Query(30, le=100),
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Any:
    owner, repo = _repo_part(owner), _repo_part(repo)
    token = await _resolve_token(db, user_id)
    issues = await _fetch(
        f"/repos/{owner}/{repo}/issues",
        {"state": state, "per_page": per_page, "sort": "updated"},
        token=token,
    )
    return {
        "issues": [
            {
                "id": i["id"],
                "number": i["number"],
                "title": i["title"],
                "body": i.get("body", ""),
                "state": i["state"],
                "url": i["html_url"],
                "labels": [lbl["name"] for lbl in i.get("labels", [])],
                "author": i.get("user", {}).get("login", ""),
                "assignee": (i.get("assignee", {}).get("login") if i.get("assignee") else None),
                "created_at": i["created_at"],
                "updated_at": i["updated_at"],
            }
            for i in issues
        ]
    }


@router.get("/repos/{owner}/{repo}/issues/{issue_number}")
async def get_issue(
    owner: str,
    repo: str,
    issue_number: int,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Any:
    owner, repo = _repo_part(owner), _repo_part(repo)
    token = await _resolve_token(db, user_id)
    issue = await _fetch(f"/repos/{owner}/{repo}/issues/{issue_number}", token=token)
    return {
        "id": issue["id"],
        "number": issue["number"],
        "title": issue["title"],
        "body": issue.get("body", ""),
        "state": issue["state"],
        "url": issue["html_url"],
        "labels": [lbl["name"] for lbl in issue.get("labels", [])],
        "author": issue.get("user", {}).get("login", ""),
        "assignee": (issue.get("assignee", {}).get("login") if issue.get("assignee") else None),
        "created_at": issue["created_at"],
        "updated_at": issue["updated_at"],
    }


@router.post("/repos/{owner}/{repo}/issues")
async def create_issue(
    owner: str,
    repo: str,
    request: CreateIssueRequest,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Any:
    owner, repo = _repo_part(owner), _repo_part(repo)
    token = await _resolve_token(db, user_id)
    data: dict[str, Any] = {"title": request.title}
    if request.body:
        data["body"] = request.body
    if request.labels:
        data["labels"] = request.labels

    issue = await _post(f"/repos/{owner}/{repo}/issues", data, token=token)
    return {
        "id": issue["id"],
        "number": issue["number"],
        "title": issue["title"],
        "url": issue["html_url"],
        "state": issue["state"],
    }


@router.patch("/repos/{owner}/{repo}/issues/{issue_number}")
async def update_issue(
    owner: str,
    repo: str,
    issue_number: int,
    title: str | None = Query(None, max_length=500),
    body: str | None = Query(None, max_length=65536),
    state: str | None = Query(None, pattern="^(open|closed)$"),
    labels: list[str] | None = Query(None, max_length=20),
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Any:
    owner, repo = _repo_part(owner), _repo_part(repo)
    token = await _resolve_token(db, user_id)
    data: dict[str, Any] = {}
    if title is not None:
        data["title"] = title
    if body is not None:
        data["body"] = body
    if state is not None:
        data["state"] = state
    if labels is not None:
        data["labels"] = labels

    issue = await _patch(f"/repos/{owner}/{repo}/issues/{issue_number}", data, token=token)
    return {
        "id": issue["id"],
        "number": issue["number"],
        "title": issue["title"],
        "state": issue["state"],
    }


@router.post("/repos/{owner}/{repo}/issues/{issue_number}/close")
async def close_issue(
    owner: str,
    repo: str,
    issue_number: int,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Any:
    owner, repo = _repo_part(owner), _repo_part(repo)
    token = await _resolve_token(db, user_id)
    issue = await _patch(f"/repos/{owner}/{repo}/issues/{issue_number}", {"state": "closed"}, token=token)
    return {"number": issue["number"], "state": issue["state"]}


@router.get("/repos/{owner}/{repo}/issues/{issue_number}/comments")
async def get_comments(
    owner: str,
    repo: str,
    issue_number: int,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Any:
    owner, repo = _repo_part(owner), _repo_part(repo)
    token = await _resolve_token(db, user_id)
    comments = await _fetch(f"/repos/{owner}/{repo}/issues/{issue_number}/comments", token=token)
    return {
        "comments": [
            {
                "id": c["id"],
                "body": c["body"],
                "author": c["user"]["login"],
                "created_at": c["created_at"],
            }
            for c in comments
        ]
    }


@router.post("/repos/{owner}/{repo}/issues/{issue_number}/comments")
async def add_comment(
    owner: str,
    repo: str,
    issue_number: int,
    request: CreateCommentRequest,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Any:
    owner, repo = _repo_part(owner), _repo_part(repo)
    token = await _resolve_token(db, user_id)
    comment = await _post(
        f"/repos/{owner}/{repo}/issues/{issue_number}/comments",
        {"body": request.body},
        token=token,
    )
    return {"id": comment["id"], "body": comment["body"]}


@router.get("/repos/{owner}/{repo}/pulls")
async def get_pulls(
    owner: str,
    repo: str,
    state: str = Query("open", pattern="^(open|closed|all)$"),
    per_page: int = Query(30, le=100),
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Any:
    owner, repo = _repo_part(owner), _repo_part(repo)
    token = await _resolve_token(db, user_id)
    pulls = await _fetch(
        f"/repos/{owner}/{repo}/pulls",
        {"state": state, "per_page": per_page, "sort": "updated"},
        token=token,
    )
    return {
        "pulls": [
            {
                "id": p["id"],
                "number": p["number"],
                "title": p["title"],
                "state": p["state"],
                "url": p["html_url"],
                "author": p["user"]["login"],
                "draft": p.get("draft", False),
                "created_at": p["created_at"],
                "updated_at": p["updated_at"],
            }
            for p in pulls
        ]
    }


@router.get("/repos/{owner}/{repo}/commits")
async def get_commits(
    owner: str,
    repo: str,
    per_page: int = Query(30, le=100),
    sha: str | None = Query(None, max_length=128, pattern=r"^[A-Za-z0-9_./-]+$"),
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Any:
    owner, repo = _repo_part(owner), _repo_part(repo)
    token = await _resolve_token(db, user_id)
    params: dict[str, Any] = {"per_page": per_page}
    if sha:
        params["sha"] = sha

    commits = await _fetch(f"/repos/{owner}/{repo}/commits", params, token=token)
    return {
        "commits": [
            {
                "sha": c["sha"],
                "message": c["commit"]["message"],
                "author": c["commit"]["author"]["name"],
                "date": c["commit"]["author"]["date"],
                "url": c["html_url"],
            }
            for c in commits
        ]
    }


@router.get("/db/items")
def get_items_in_db(
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
    repo_id: int | None = Query(None),
    goal_id: int | None = Query(None),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> Any:
    query = select(GitHubItem).where(GitHubItem.user_id == user_id)
    if repo_id:
        query = query.where(GitHubItem.repo_id == repo_id)
    if goal_id:
        query = query.where(GitHubItem.goal_id == goal_id)

    items = db.execute(query.offset(offset).limit(limit)).scalars().all()
    return {
        "items": [
            {
                "id": i.id,
                "repo_id": i.repo_id,
                "external_id": i.external_id,
                "item_type": i.item_type.value,
                "number": i.number,
                "title": i.title,
                "state": i.state,
                "goal_id": i.goal_id,
                "url": i.html_url,
            }
            for i in items
        ]
    }


@router.post("/db/items/{item_id}/link-goal")
def link_goal(
    item_id: int,
    goal_id: int = Query(...),
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Any:
    item = db.get(GitHubItem, item_id)
    if not item or item.user_id != user_id:
        raise HTTPException(status_code=404, detail="Item not found in DB")

    item.goal_id = goal_id
    db.commit()

    return {"item_id": item.id, "goal_id": item.goal_id}


@router.delete("/db/items/{item_id}/link-goal")
def unlink_goal(
    item_id: int,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Any:
    item = db.get(GitHubItem, item_id)
    if not item or item.user_id != user_id:
        raise HTTPException(status_code=404, detail="Item not found in DB")

    item.goal_id = None
    db.commit()

    return {"item_id": item.id, "goal_id": None}


@router.get("/db/events")
def get_events(
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
    repo_id: int | None = Query(None),
    limit: int = Query(50, le=100),
) -> Any:
    query = (
        select(GitHubEvent).where(GitHubEvent.user_id == user_id).order_by(GitHubEvent.created_at.desc()).limit(limit)
    )
    if repo_id:
        query = query.where(GitHubEvent.repo_id == repo_id)

    events = db.execute(query).scalars().all()
    return {
        "events": [
            {
                "id": e.id,
                "repo_id": e.repo_id,
                "event_type": e.event_type.value,
                "action": e.action,
                "sender": e.sender,
                "item_number": e.item_number,
                "processed": e.processed,
                "created_at": e.created_at.isoformat(),
            }
            for e in events
        ]
    }


def _webhook_candidates(db: Session, repo_full_name: str) -> tuple[list[tuple[str, int | None]], list[int]]:
    """``(secret, owner_user_id | None)`` pairs a delivery may be signed with (#2594).

    Several users can now track the same upstream repo, so every per-repo
    secret on a matching ``GitHubRepo`` row is a candidate — the row's
    ``user_id`` tells us which tenant the event belongs to. The global
    ``GITHUB_WEBHOOK_SECRET`` still covers manually configured hooks; it is
    paired with ``None`` because a globally verified delivery is shared repo
    state — the caller fans it out over ``owner_ids`` (every tenant tracking
    the repo) instead of attributing it to the first row only (#2661).
    """
    rows: list[GitHubRepo] = []
    if repo_full_name:
        rows = list(db.execute(select(GitHubRepo).where(GitHubRepo.full_name == repo_full_name)).scalars().all())
    candidates: list[tuple[str, int | None]] = [(r.webhook_secret, r.user_id) for r in rows if r.webhook_secret]
    # Every tenant tracking this repo — fan-out targets for the global secret.
    owner_ids = list(dict.fromkeys(r.user_id for r in rows))
    if settings.github_webhook_secret:
        candidates.append((settings.github_webhook_secret, None))
    return candidates, owner_ids


@webhook_router.post("/webhook")
async def receive_webhook(
    request: Request,
    db: Session = Depends(get_db),
    x_github_event: str | None = Header(None),
    x_hub_signature_256: str | None = Header(None),
) -> Any:
    """Receive webhook events from GitHub.

    Mounted without the router-level JWT dependency (``webhook_router`` —
    GitHub's servers cannot hold a token), so every delivery is authenticated
    by verifying ``X-Hub-Signature-256`` (HMAC-SHA256 over the raw body)
    against the per-repo or global shared secret. When no secret is
    configured the endpoint fails closed (#1318).
    """
    body = await request.body()
    try:
        payload = json.loads(body) if body else {}
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="Invalid JSON payload") from None
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Invalid webhook payload")

    repo_full_name = ""
    sender = ""
    if isinstance(payload.get("repository"), dict):
        repo_full_name = payload["repository"].get("full_name", "")
    if isinstance(payload.get("sender"), dict):
        sender = payload["sender"].get("login", "")

    candidates, owner_ids = await asyncio.to_thread(_webhook_candidates, db, repo_full_name)
    if not candidates or not x_hub_signature_256:
        raise HTTPException(status_code=401, detail="Invalid webhook signature")
    matched_user_id: int | None = None
    signature_ok = False
    for secret, candidate_user_id in candidates:
        expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
        if hmac.compare_digest(expected, x_hub_signature_256):
            matched_user_id = candidate_user_id
            signature_ok = True
            break
    if not signature_ok:
        raise HTTPException(status_code=401, detail="Invalid webhook signature")

    if matched_user_id is not None:
        # A per-repo secret verified — the delivery lands in that tenant only.
        event_user_ids = [matched_user_id]
    elif owner_ids:
        # The global secret verified: one shared hook serves the whole
        # deployment, so the event fans out to every tenant tracking the
        # repo — attributing it to rows[0].user_id starved the other
        # owners (#2661 review).
        event_user_ids = owner_ids
    else:
        # The global secret verified a repo nobody tracks — attribute the
        # event to the sender's linked account when known (#2594), else the
        # bootstrap user.
        event_user_ids = [1]
        if isinstance(payload.get("sender"), dict):
            sender_id = payload["sender"].get("id")
            if sender_id is not None:
                token_row = await asyncio.to_thread(its.get_token_by_account, db, its.PROVIDER_GITHUB, sender_id)
                if token_row:
                    event_user_ids = [token_row.user_id]

    event_type = x_github_event or "unknown"
    action = payload.get("action", "")

    try:
        gh_event_type = GitHubEventType(event_type)
    except ValueError:
        # Authenticated but not actionable (e.g. the "ping" sent on hook
        # creation): acknowledge without recording a bogus event.
        return {"status": "ignored", "event_type": event_type}

    event = None
    for uid in event_user_ids:
        processed = await asyncio.to_thread(
            gh_svc.process_webhook_event,
            db,
            repo_full_name,
            gh_event_type,
            action,
            sender,
            payload,
            uid,
        )
        if event is None:
            event = processed

    return {"status": "received", "event_id": event.id if event else None}


@router.post("/sync/repo/{repo_id}")
async def sync_repo(
    repo_id: int,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Any:
    repo = await asyncio.to_thread(db.get, GitHubRepo, repo_id)
    if not repo or repo.user_id != user_id:
        raise HTTPException(status_code=404, detail="Repo not found")

    parts = repo.full_name.split("/")
    if len(parts) != 2:
        raise HTTPException(status_code=400, detail="Invalid repo full_name")
    owner, name = parts

    token = await _resolve_token(db, user_id)
    try:
        gh_issues = await _fetch(f"/repos/{owner}/{name}/issues", {"state": "all", "per_page": 100}, token=token)
    except HTTPException:
        raise  # upstream-mapped errors (428/403/404/429) keep their envelope
    except Exception:
        raise HTTPException(status_code=502, detail="GitHub API error") from None

    return await asyncio.to_thread(_apply_issue_sync, db, repo, gh_issues)


def _apply_issue_sync(db: Session, repo: GitHubRepo, gh_issues: list) -> dict:
    """Upsert the fetched issues into ``github_items`` and stamp the repo's
    ``last_synced_at`` — runs off the event loop."""
    synced_count = 0
    for issue_data in gh_issues:
        external_id = issue_data["id"]
        existing = db.execute(
            select(GitHubItem).where(GitHubItem.repo_id == repo.id, GitHubItem.external_id == external_id)
        ).scalar_one_or_none()

        labels_str = ",".join([lbl["name"] for lbl in issue_data.get("labels", [])])

        if existing:
            existing.title = issue_data.get("title", "")
            existing.body = issue_data.get("body", "")
            existing.state = issue_data.get("state", "open")
            existing.labels = labels_str
            existing.updated_at = datetime.now(UTC)
        else:
            item = GitHubItem(
                repo_id=repo.id,
                user_id=repo.user_id,
                external_id=external_id,
                item_type=GitHubItemType.ISSUE,
                number=issue_data["number"],
                title=issue_data.get("title", ""),
                body=issue_data.get("body", ""),
                state=issue_data.get("state", "open"),
                author=issue_data.get("user", {}).get("login", ""),
                assignee=(issue_data.get("assignee", {}).get("login") if issue_data.get("assignee") else None),
                labels=labels_str,
                url=issue_data.get("url", ""),
                html_url=issue_data.get("html_url", ""),
                synced_at=datetime.now(UTC),
            )
            db.add(item)
        synced_count += 1

    repo.last_synced_at = datetime.now(UTC)
    db.commit()

    return {
        "repo_id": repo.id,
        "synced": synced_count,
        "last_synced_at": repo.last_synced_at.isoformat(),
    }


# ``repo`` (#2505): vault-git sync links and pushes to the user's vault
# repository — frequently private — which ``public_repo`` (#1318's
# least-privilege pick) cannot see, leaving private vault repos un-linkable
# through the repo picker. ``repo`` restores read/write on private repos;
# ``workflow`` is still NOT requested — vault commits never touch Actions
# files, so CI control remains outside the grant.
# ``read:org`` (#766) is read-only: it lists the user's organization
# memberships and lets the integration browse org repositories. Tokens minted
# before #766/#2505 lack the new grants — the X-OAuth-Scopes check in
# github_service answers 428 + reauth_required on the next call so the user
# re-authorizes.
GITHUB_OAUTH_SCOPES = [
    "repo",
    "read:user",
    "user:email",
    "read:org",
]

# Human-readable docs surfaced by GET /oauth/scopes.
_GITHUB_SCOPE_DESCRIPTIONS = {
    "repo": "Full read/write access to repositories, including private",
    "read:user": "Read the authenticated user's profile",
    "user:email": "Read the authenticated user's email addresses",
    "read:org": "Read organization membership and organization repositories",
}

# GitHub device codes expire ~15 min after issuance; the sealed poll token
# minted alongside them shares that bound.
DEVICE_CODE_TTL_SECONDS = 900


async def _persist_github_token(
    db: Session,
    access_token: str | None,
    user_id: int,
    *,
    scope: str | None = None,
) -> None:
    """Persist an OAuth-minted token server-side (#2144, per-user #2594).

    The grant lands in ``integration_tokens`` under the caller's tenancy —
    that row is the credential of record read by ``resolve_github_token``.
    For the bootstrap user the token also keeps flowing through the locked
    ``write_env`` path into GITHUB_TOKEN so single-user installs behave
    exactly as before (the .env value stays the deployment-level fallback
    for callers without a stored grant — writing another user's token there
    would leak it to every unlinked account). The raw token never leaves
    the backend — echoing it to the browser parked a long-lived credential
    in localStorage, one DOM-XSS away from exfiltration.
    """
    if not access_token:
        raise HTTPException(status_code=502, detail="GitHub did not return an access token")
    try:
        stored = validate_env_value("GITHUB_TOKEN", access_token)
    except ValueError as exc:
        logger.exception("Refusing to persist the GitHub OAuth token")
        raise HTTPException(status_code=502, detail="Failed to store the GitHub token") from exc

    # Best-effort /user lookup — the GitHub account id lets inbound webhooks
    # map a delivery's ``sender.id`` back to this grant's owner (#2594).
    account_id: str | None = None
    try:
        viewer = await _fetch("/user", token=stored)
        if viewer.get("id") is not None:
            account_id = str(viewer["id"])
    except Exception:
        logger.warning("github /user lookup failed while persisting token", exc_info=True)

    await asyncio.to_thread(
        its.store_tokens,
        db,
        its.PROVIDER_GITHUB,
        access_token=stored,
        scope=scope,
        account_id=account_id,
        user_id=user_id,
    )

    if user_id == 1:
        try:
            write_env({"GITHUB_TOKEN": stored})
        except ValueError as exc:
            logger.exception("Refusing to persist the GitHub OAuth token")
            raise HTTPException(status_code=502, detail="Failed to store the GitHub token") from exc
        settings.github_token = stored
    # A new credential must not keep serving responses cached under the
    # previous identity/scope.
    clear_github_cache()


@router.get("/oauth/device/start")
async def start_device_flow() -> Any:
    """
    Inicia el Device Flow de OAuth para GitHub.
    Retorna el device_code y user_code para que el usuario autorice.
    """
    if not settings.github_client_id:
        raise HTTPException(status_code=400, detail="GitHub OAuth not configured. Set GITHUB_CLIENT_ID in .env")

    device_auth_url = "https://github.com/login/device/code"

    try:
        async with http_client(timeout=30.0) as client:
            r = await client.post(
                device_auth_url,
                headers={
                    "Accept": "application/json",
                    "Content-Type": "application/json",
                },
                json={
                    "client_id": settings.github_client_id,
                    "scope": " ".join(GITHUB_OAUTH_SCOPES),
                },
            )
            r.raise_for_status()
            data = r.json()
    except httpx.HTTPStatusError as e:
        error_msg = f"GitHub device auth failed: {e.response.status_code}"
        try:
            err_json = e.response.json()
            error_msg = err_json.get("error_description") or err_json.get("error") or error_msg
        except Exception:  # noqa: S110 — non-JSON error body; keep status-code fallback message
            pass
        raise HTTPException(status_code=400, detail=error_msg) from None
    except Exception as e:
        logger.exception("Failed to communicate with GitHub")
        raise HTTPException(status_code=502, detail="Failed to communicate with GitHub") from e

    if data.get("error"):
        raise HTTPException(
            status_code=400,
            detail=data.get("error_description") or data.get("error"),
        )

    device_code = data.get("device_code")
    if not device_code:
        raise HTTPException(status_code=502, detail="GitHub did not return a device code")

    # Seal the device_code into an opaque handle (#1318): the raw code never
    # leaves the server, and /oauth/device/polling only redeems codes this
    # instance issued — a leaked query string or token cannot be swapped for
    # a different device_code.
    try:
        poll_token = oauth_state.seal_value("github-device", device_code)
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return {
        "poll_token": poll_token,
        "user_code": data.get("user_code"),
        "verification_uri": data.get("verification_uri"),
        "verification_uri_secondary": data.get("verification_uri_secondary"),
        "expires_in": data.get("expires_in"),
        "interval": data.get("interval"),
    }


@router.post("/oauth/device/polling")
async def poll_device_code(
    payload: DevicePollRequest,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Any:
    """
    Hace polling del device_code para obtener el token de acceso.
    Usuario debe autorizar en otro dispositivo first.

    The ``device_code`` travels sealed inside ``poll_token`` (JSON body) —
    never in a query string — and is bound to the flow this instance
    started (#1318).
    """
    if not settings.github_client_id:
        raise HTTPException(status_code=400, detail="GitHub OAuth not configured")

    device_code = oauth_state.unseal_value("github-device", payload.poll_token, max_age=DEVICE_CODE_TTL_SECONDS)
    if not device_code:
        raise HTTPException(status_code=403, detail="Invalid or expired poll token")

    token_url = "https://github.com/login/oauth/access_token"  # noqa: S105 — OAuth endpoint URL, not a password

    try:
        async with http_client(timeout=30.0) as client:
            r = await client.post(
                token_url,
                headers={
                    "Accept": "application/json",
                    "Content-Type": "application/json",
                },
                json={
                    "client_id": settings.github_client_id,
                    "client_secret": settings.github_client_secret,
                    "device_code": device_code,
                    "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
                },
            )
            r.raise_for_status()
            data = r.json()
    except httpx.HTTPStatusError as e:
        error_msg = f"GitHub token polling failed: {e.response.status_code}"
        try:
            err_json = e.response.json()
            error_msg = err_json.get("error_description") or err_json.get("error") or error_msg
        except Exception:  # noqa: S110 — non-JSON error body; keep status-code fallback message
            pass
        raise HTTPException(status_code=400, detail=error_msg) from None
    except Exception as e:
        logger.exception("Failed to communicate with GitHub")
        raise HTTPException(status_code=502, detail="Failed to communicate with GitHub") from e

    error = data.get("error")
    if error == "authorization_pending":
        return {"status": "pending", "message": "User has not authorized yet"}
    elif error == "slowdown":
        return {"status": "slowdown", "message": "Wait longer between requests"}
    elif error == "expired_token":
        return {"status": "expired", "message": "Device code expired. Start new flow"}
    elif error == "access_denied":
        return {"status": "denied", "message": "User denied access"}
    elif error:
        return {"status": "error", "message": data.get("error_description") or error}

    # #2144: persist server-side; only non-secret metadata goes to the browser.
    await _persist_github_token(db, data.get("access_token"), user_id, scope=data.get("scope"))

    return {
        "status": "authorized",
        "token_type": data.get("token_type", "bearer"),
        "scope": data.get("scope", ""),
    }


# ── Web Flow (OAuth callback) ──────────────────────────────────────────────────


@router.get("/oauth/web/start")
def start_web_flow(user_id: int = Depends(get_current_user)) -> Any:
    """
    Inicia el Web Flow de OAuth para GitHub.
    Redirige al usuario a la página de autorización de GitHub.
    Tras autorizar, GitHub redirige a la URL configurada (github_oauth_web_url).
    """
    if not settings.github_client_id:
        raise HTTPException(status_code=400, detail="GitHub OAuth not configured. Set GITHUB_CLIENT_ID in .env")

    if not settings.github_oauth_web_url:
        raise HTTPException(
            status_code=400, detail="GitHub OAuth redirect URI not configured. Set GITHUB_OAUTH_WEB_URL in .env"
        )

    try:
        # The callback is an unauthenticated browser redirect, so the caller's
        # tenancy travels inside the signed state (#2594).
        state = oauth_state.generate_state("github", extra=str(user_id))
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    redirect_uri = settings.github_oauth_web_url
    authorize_url = (
        f"https://github.com/login/oauth/authorize"
        f"?client_id={settings.github_client_id}"
        f"&redirect_uri={redirect_uri}"
        f"&scope={'%20'.join(GITHUB_OAUTH_SCOPES)}"
        f"&state={state}"
    )
    return {"authorize_url": authorize_url, "redirect_uri": redirect_uri, "state": state}


@router.get("/oauth/callback")
async def oauth_callback(
    code: str = Query(..., description="Authorization code from GitHub"),
    state: str | None = Query(None, description="State parameter for CSRF protection"),
    error: str | None = Query(None, description="Error from GitHub"),
    db: Session = Depends(get_db),
) -> Any:
    """
    Callback endpoint para el Web Flow de GitHub OAuth.
    GitHub redirige aquí tras la autorización del usuario.
    Intercambia el código por un access_token, que se persiste en
    GITHUB_TOKEN server-side — nunca se devuelve al navegador (#2144).
    """
    if error:
        raise HTTPException(status_code=400, detail=f"OAuth error: {error}")

    # CSRF gate (#1280): the state must be one this instance signed in
    # /oauth/web/start. Verified before any token exchange so a forged
    # callback cannot bind an attacker's GitHub account here.
    if not state or not oauth_state.verify_state(state, "github"):
        raise HTTPException(status_code=403, detail="Invalid or expired OAuth state")

    # Tenancy travels in the verified state segment (#2594); states minted
    # before this field existed default to the bootstrap user.
    extra = oauth_state.get_state_extra(state, "github")
    user_id = int(extra) if extra else 1

    if not settings.github_client_id or not settings.github_client_secret:
        raise HTTPException(
            status_code=400, detail="GitHub OAuth not configured. Set GITHUB_CLIENT_ID and GITHUB_CLIENT_SECRET in .env"
        )

    token_url = "https://github.com/login/oauth/access_token"  # noqa: S105 — OAuth endpoint URL, not a password

    async with http_client(timeout=30.0) as client:
        r = await client.post(
            token_url,
            headers={
                "Accept": "application/json",
                "Content-Type": "application/json",
            },
            json={
                "client_id": settings.github_client_id,
                "client_secret": settings.github_client_secret,
                "code": code,
                "redirect_uri": settings.github_oauth_web_url,
            },
        )
        r.raise_for_status()
        data = r.json()

    if data.get("error"):
        raise HTTPException(
            status_code=400, detail=f"Token exchange failed: {data.get('error_description', data['error'])}"
        )

    # #2144: persist server-side; only non-secret metadata goes to the browser.
    await _persist_github_token(db, data.get("access_token"), user_id, scope=data.get("scope"))

    return {
        "status": "authorized",
        "token_type": data.get("token_type", "bearer"),
        "scope": data.get("scope", ""),
    }


@router.post("/oauth/revoke")
async def revoke_token(
    payload: RevokeTokenRequest | None = None,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Any:
    """
    Revoca el token de acceso GitHub configurado.

    The token rides in the JSON body, never in the URL (#1318). When the
    body is omitted the caller's effective credential (#2594) is revoked —
    the Settings "Disconnect" flow relies on that default.
    """
    token = (payload.token if payload else None) or await _resolve_token(db, user_id)
    if not token:
        raise HTTPException(status_code=400, detail="No GitHub token to revoke")

    revoke_url = "https://github.com/login/oauth/revoke"

    async with http_client(timeout=30.0) as client:
        r = await client.post(
            revoke_url,
            headers={
                "Accept": "application/json",
                "Content-Type": "application/x-www-form-urlencoded",
            },
            data={
                "client_id": settings.github_client_id,
                "client_secret": settings.github_client_secret,
                "access_token": token,
            },
        )
        r.raise_for_status()

    # Drop the caller's stored grant when it was the revoked credential, so
    # "Disconnect" actually detaches their account (#2594).
    def _clear_revoked() -> None:
        row = its.get_stored_token(db, its.PROVIDER_GITHUB, user_id)
        if row and row.access_token == token:
            its.clear_tokens(db, its.PROVIDER_GITHUB, user_id)

    await asyncio.to_thread(_clear_revoked)

    # The revoked credential must not keep serving cached upstream data.
    clear_github_cache()
    return {"status": "revoked"}


@router.get("/oauth/scopes")
def list_oauth_scopes() -> Any:
    """
    Lista los scopes solicitados durante OAuth (incluye read:org, #766).
    """
    return {
        "scopes": GITHUB_OAUTH_SCOPES,
        "descriptions": {s: _GITHUB_SCOPE_DESCRIPTIONS[s] for s in GITHUB_OAUTH_SCOPES},
    }
