import logging
from datetime import UTC, datetime
from typing import Any

import httpx
from config import settings
from fastapi import HTTPException
from models.github import (
    GitHubEvent,
    GitHubEventType,
    GitHubItemType,
    GitHubOrg,
    GitHubRepo,
)
from services.http_client import http_client
from sqlalchemy import select
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)


def record_event(
    db: Session,
    repo_id: int,
    event_type: GitHubEventType,
    action: str,
    sender: str,
    payload: dict,
    item_type: GitHubItemType | None = None,
    item_number: int | None = None,
    item_external_id: int | None = None,
    user_id: int = 1,
) -> GitHubEvent:
    event = GitHubEvent(
        user_id=user_id,
        repo_id=repo_id,
        event_type=event_type,
        action=action,
        sender=sender,
        payload=payload,
        item_type=item_type,
        item_number=item_number,
        item_external_id=item_external_id,
    )
    db.add(event)
    db.commit()
    return event


def process_webhook_event(
    db: Session,
    repo_full_name: str,
    event_type: GitHubEventType,
    action: str,
    sender: str,
    payload: dict,
    user_id: int = 1,
) -> GitHubEvent | None:
    repo = db.execute(
        select(GitHubRepo).where(
            GitHubRepo.full_name == repo_full_name,
            GitHubRepo.user_id == user_id,
        )
    ).scalar_one_or_none()
    if not repo:
        logger.warning(f"Repo not found in DB: {repo_full_name}")
        return None

    item_type: GitHubItemType | None = None
    item_number: int | None = None
    item_external_id: int | None = None

    if event_type == GitHubEventType.ISSUES and "issue" in payload:
        issue = payload["issue"]
        item_type = GitHubItemType.ISSUE
        item_number = issue["number"]
        item_external_id = issue["id"]
    elif event_type == GitHubEventType.PULL_REQUEST and "pull_request" in payload:
        pr = payload["pull_request"]
        item_type = GitHubItemType.PR
        item_number = pr["number"]
        item_external_id = pr["id"]

    event = record_event(
        db,
        repo.id,
        event_type,
        action,
        sender,
        payload,
        item_type,
        item_number,
        item_external_id,
        user_id,
    )
    return event


# The deployment-level ``GITHUB_TOKEN`` env credential belongs to the
# bootstrap user only — lending it to another tenant would let them act
# with the bootstrap account's GitHub identity (#2594 security review).
BOOTSTRAP_USER_ID = 1


def resolve_github_token(db: Session, user_id: int = 1) -> str | None:
    """The effective GitHub credential for ``user_id`` (#2594).

    Per-user OAuth grants stored via ``POST /integrations/github/token``
    (or the connect flow) win; the deployment-level ``GITHUB_TOKEN`` env is
    the fallback — for the bootstrap user only. Other tenants get ``None``
    and must connect their own account.
    """
    from services import integration_token_service as its

    row = its.get_stored_token(db, its.PROVIDER_GITHUB, user_id)
    if row and row.access_token:
        return row.access_token
    if user_id == BOOTSTRAP_USER_ID:
        return settings.github_token or None
    return None


# ── GitHub REST client — organization access (#766) ─────────────────────
GITHUB_API = "https://api.github.com"

# Scopes the current deployment requires on the stored GitHub token. Tokens
# minted before #766 lack ``read:org`` and tokens minted before #2505 lack
# ``repo`` (vault-git sync needs private-repo read/write); GitHub echoes
# granted scopes in the ``X-OAuth-Scopes`` response header on every
# authenticated call, which lets us detect the gap and signal re-auth instead
# of failing org endpoints with a bare 403/404 (no silent downgrade).
REQUIRED_OAUTH_SCOPES = frozenset({"repo", "read:org"})


class ReauthRequired(HTTPException):
    """HTTP 428 — the stored GitHub token is missing a required scope (#766).

    The structured ``detail`` carries ``reauth_required: true`` so the
    frontend can route the user through the OAuth flow again.
    """

    def __init__(self) -> None:
        required = ", ".join(sorted(REQUIRED_OAUTH_SCOPES))
        super().__init__(
            status_code=428,
            detail={
                "reauth_required": True,
                "required_scope": required,
                "message": (
                    "GitHub re-authorization required — the stored token "
                    f"lacks the {required} scope. Reconnect the integration."
                ),
            },
        )


def enforce_required_scopes(response: httpx.Response, token: str | None = None) -> None:
    """Raise :class:`ReauthRequired` when the configured token lags (#766).

    ``X-OAuth-Scopes`` is sent for OAuth tokens and classic PATs. Fine-grained
    PATs and GitHub App tokens omit the header — the granted scopes cannot be
    determined there, so the check is skipped rather than guessing.
    """
    if not token:
        return
    granted = response.headers.get("x-oauth-scopes")
    if not isinstance(granted, str):
        return
    scopes = {s.strip() for s in granted.split(",") if s.strip()}
    if not REQUIRED_OAUTH_SCOPES.issubset(scopes):
        raise ReauthRequired()


def map_upstream_error(exc: httpx.HTTPStatusError) -> HTTPException:
    """Translate a GitHub API error to the standard envelope (#766).

    401 → 428 reauth signal; 403 → forbidden; 404 → org or repo not found;
    429 → rate limited (+ Retry-After when GitHub sends one); anything else →
    502 bad gateway.
    """
    status = exc.response.status_code if exc.response is not None else 502
    if status == 401:
        return ReauthRequired()
    if status == 403:
        return HTTPException(status_code=403, detail="forbidden")
    if status == 404:
        return HTTPException(status_code=404, detail="org or repo not found")
    if status == 429:
        retry_after = exc.response.headers.get("retry-after") if exc.response is not None else None
        return HTTPException(
            status_code=429,
            detail="rate limited",
            headers={"Retry-After": retry_after} if retry_after else None,
        )
    return HTTPException(status_code=502, detail="GitHub API error")


def check_response(response: httpx.Response, token: str | None = None) -> None:
    """Map a failed GitHub response, then enforce required token scopes."""
    try:
        response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        raise map_upstream_error(exc) from exc
    enforce_required_scopes(response, token)


def _api_headers(token: str | None = None) -> dict[str, str]:
    # ``token`` is the caller's resolved per-user credential — falling back
    # to the env token here would lend the bootstrap identity to any tenant
    # (#2594 security review). Fail closed instead.
    if not token:
        raise HTTPException(status_code=400, detail="GitHub token not configured")
    return {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "Joidy-App",
        "Authorization": f"Bearer {token}",
    }


async def _api_get(url: str, params: dict | None = None, token: str | None = None) -> Any:
    async with http_client(timeout=30.0) as client:
        r = await client.get(f"{GITHUB_API}{url}", headers=_api_headers(token), params=params or {})
        check_response(r, token)
        return r.json()


async def get_orgs(token: str | None = None) -> list[dict[str, Any]]:
    """Organizations the authenticated user belongs to (``GET /user/orgs``)."""
    return list(await _api_get("/user/orgs", {"per_page": 100}, token=token))


async def get_org(org: str, token: str | None = None) -> dict[str, Any]:
    """Organization details (``GET /orgs/{org}``)."""
    return dict(await _api_get(f"/orgs/{org}", token=token))


async def get_org_repos(
    org: str,
    *,
    page: int = 1,
    per_page: int = 30,
    type_: str = "all",
    sort: str = "updated",
    token: str | None = None,
) -> list[dict[str, Any]]:
    """Organization repos (``GET /orgs/{org}/repos``), pass-through pagination."""
    return list(
        await _api_get(
            f"/orgs/{org}/repos",
            {"page": page, "per_page": per_page, "type": type_, "sort": sort},
            token=token,
        )
    )


async def get_org_repo_branches(
    org: str,
    repo: str,
    *,
    page: int = 1,
    per_page: int = 30,
    token: str | None = None,
) -> list[dict[str, Any]]:
    """Branch list for an org repo (``GET /repos/{org}/{repo}/branches``)."""
    return list(
        await _api_get(
            f"/repos/{org}/{repo}/branches",
            {"page": page, "per_page": per_page},
            token=token,
        )
    )


# ── One-click vault repo initialization (#770) ──────────────────────────
_WORKER_INIT_TIMEOUT = 130.0


async def create_repo(
    name: str,
    description: str | None = None,
    private: bool = True,
    org: str | None = None,
    *,
    token: str | None = None,
) -> dict:
    """Create a GitHub repository for the authenticated user or an org (#770).

    ``token`` selects the credential the call acts under (#2594/#2595):
    ``None`` fails closed in ``_api_headers`` — it never falls back to the
    bootstrap ``env:GITHUB_TOKEN``, so callers must resolve the caller's
    credential (``resolve_github_token``) or reject before reaching here.

    Calls ``POST /user/repos`` when ``org`` is omitted or
    ``POST /orgs/{org}/repos`` when ``org`` is provided. Maps GitHub 422
    ``already exists`` responses to HTTP 409 so callers can distinguish
    duplicate repository names from other validation errors.
    """
    payload: dict[str, Any] = {
        "name": name,
        "private": private,
        "auto_init": False,
    }
    if description is not None and description.strip():
        payload["description"] = description.strip()

    url = f"/orgs/{org}/repos" if org else "/user/repos"
    async with http_client(timeout=30.0) as client:
        r = await client.post(f"{GITHUB_API}{url}", headers=_api_headers(token), json=payload)
        if r.status_code == 422:
            msg = "Repository creation failed"
            try:
                body = r.json()
                errors = body.get("errors") or []
                for err in errors:
                    err_msg = str(err.get("message") or "")
                    if "already exists" in err_msg.lower():
                        raise HTTPException(
                            status_code=409,
                            detail=f"Repository '{name}' already exists",
                        )
                if body.get("message"):
                    msg = str(body["message"])
            except HTTPException:
                raise
            except Exception as exc:
                logger.debug("Could not parse 422 response from GitHub create_repo: %s", type(exc).__name__)
            raise HTTPException(status_code=422, detail=msg)
        if r.status_code >= 400:
            check_response(r, token)
        return dict(r.json())


async def init_vault_repo(
    repo_url: str,
    branch: str = "main",
    *,
    commit_message: str = "Initial commit from Joidy",
    auto_push: bool = True,
    token: str | None = None,
    vault_id: str = "default",
) -> dict:
    """Initialize git in the vault, commit, and optionally push via worker (#770).

    ``vault_id`` selects the caller's tenancy root (#2595): the worker maps it
    to ``{mount}/.users/{id}`` for non-bootstrap users.

    Delegates git execution to the worker's ``POST /git/init-repo`` (which runs
    ``GitService.init_vault_repo`` where ``git`` and ``/vault`` live). Returns
    a structured dict with ``ok``, ``branch``, ``commitSha``, ``pushed``,
    ``remote``, ``gitignoreCreated``, ``failedStep``, and ``detail`` so partial
    failures can be surfaced without deleting the remote repository.
    """
    headers: dict[str, str] = {}
    if settings.internal_secret:
        headers["X-Internal-Secret"] = settings.internal_secret
    payload = {
        "repo_url": repo_url,
        "branch": branch,
        "commit_message": commit_message,
        "auto_push": auto_push,
        # Forward the caller's resolved credential verbatim — the env
        # token must not leak into other tenants' git pushes (#2594).
        "token": token,
        # The caller's tenancy root (#2595) — the worker maps it to
        # ``{mount}/.users/{id}`` for non-bootstrap users.
        "vault_id": vault_id,
    }
    try:
        async with httpx.AsyncClient(timeout=_WORKER_INIT_TIMEOUT) as client:
            r = await client.post(
                f"{settings.worker_url}/git/init-repo",
                json=payload,
                headers=headers,
            )
            r.raise_for_status()
            data = r.json()
            if not isinstance(data, dict):
                logger.warning("Worker init-repo returned a non-dict response: %s", type(data).__name__)
                return {
                    "ok": False,
                    "branch": branch,
                    "commitSha": None,
                    "pushed": False,
                    "remote": "origin",
                    "gitignoreCreated": False,
                    "failedStep": "init",
                    "detail": "init: unexpected worker response",
                }
            return dict(data)
    except httpx.HTTPStatusError as exc:
        detail = f"worker returned HTTP {exc.response.status_code}"
        try:
            err_body = exc.response.json()
            if isinstance(err_body, dict) and err_body.get("detail"):
                detail = str(err_body["detail"])
        except Exception as parse_exc:
            logger.debug("Could not parse worker error response: %s", type(parse_exc).__name__)
        logger.warning("Worker init-repo failed: %s", detail)
        return {
            "ok": False,
            "branch": branch,
            "commitSha": None,
            "pushed": False,
            "remote": "origin",
            "gitignoreCreated": False,
            "failedStep": "init",
            "detail": detail,
        }
    except Exception as exc:  # noqa: BLE001 — transport failures degrade to a structured failure, logged
        logger.warning("Worker init-repo call failed: %s", type(exc).__name__, exc_info=True)
        return {
            "ok": False,
            "branch": branch,
            "commitSha": None,
            "pushed": False,
            "remote": "origin",
            "gitignoreCreated": False,
            "failedStep": "init",
            "detail": f"init: worker unreachable ({type(exc).__name__})",
        }


# ── DB sync (#766) ───────────────────────────────────────────────────────


def upsert_org(db: Session, data: dict, user_id: int = 1) -> GitHubOrg:
    """Insert or refresh a ``github_orgs`` row from a GitHub org payload.

    Accepts both the ``/user/orgs`` and ``/orgs/{org}`` shapes and the
    ``owner`` object embedded in repo payloads (which carries ``id``,
    ``login`` and ``avatar_url`` but no ``name``/``description``). Rows are
    per-user (#2594): the same GitHub org can exist once per joidy account.
    """
    external_id = data.get("id")
    login = data.get("login") or ""

    row = None
    if external_id is not None:
        row = db.execute(
            select(GitHubOrg).where(
                GitHubOrg.external_id == external_id,
                GitHubOrg.user_id == user_id,
            )
        ).scalar_one_or_none()
    if row is None and login:
        row = db.execute(
            select(GitHubOrg).where(
                GitHubOrg.login == login,
                GitHubOrg.user_id == user_id,
            )
        ).scalar_one_or_none()
    if row is None:
        row = GitHubOrg(user_id=user_id, external_id=external_id or 0, login=login)
        db.add(row)

    if login:
        row.login = login
    if data.get("name") is not None:
        row.name = data["name"]
    if data.get("avatar_url") is not None:
        row.avatar_url = data["avatar_url"]
    if data.get("description") is not None:
        row.description = data["description"]
    db.flush()
    return row


def sync_orgs_to_db(db: Session, orgs: list[dict], user_id: int = 1) -> int:
    """Upsert the ``/user/orgs`` listing so ``github_orgs`` stays fresh."""
    for data in orgs:
        if isinstance(data, dict) and data.get("login"):
            upsert_org(db, data, user_id)
    db.commit()
    return len(orgs)


def sync_repos_to_db(
    db: Session,
    repos: list[dict],
    *,
    org_login: str | None = None,
    complete: bool = False,
    user_id: int = 1,
) -> dict:
    """Upsert a fetched page of org repos; flag stale rows, never delete (#766).

    The owning org is upserted from the ``owner`` object embedded in each
    repo payload (falling back to an existing ``github_orgs`` row matching
    ``org_login``), and synced repos get ``org_id`` linked to it.

    Rows flagged ``removed=True`` are those owned by the org but absent from
    ``repos`` — only meaningful when ``complete`` is true, i.e. the caller
    fetched the org's *entire* repo set (single short page). Marking stale on
    a partial page would false-flag repos living on later pages.
    """
    org_row: GitHubOrg | None = None
    owner = next((r.get("owner") for r in repos if isinstance(r, dict) and r.get("owner")), None)
    if isinstance(owner, dict) and owner.get("type") == "Organization":
        org_row = upsert_org(db, owner, user_id)
    elif org_login:
        org_row = db.execute(
            select(GitHubOrg).where(
                GitHubOrg.login == org_login,
                GitHubOrg.user_id == user_id,
            )
        ).scalar_one_or_none()

    seen: set[str] = set()
    created = updated = 0
    now = datetime.now(UTC)
    for r in repos:
        full_name = r.get("full_name")
        if not full_name:
            continue
        seen.add(full_name)
        row = db.execute(
            select(GitHubRepo).where(
                GitHubRepo.full_name == full_name,
                GitHubRepo.user_id == user_id,
            )
        ).scalar_one_or_none()
        if row is None:
            row = GitHubRepo(
                user_id=user_id,
                name=r.get("name") or full_name.split("/")[-1],
                full_name=full_name,
                url=r.get("html_url") or "",
            )
            db.add(row)
            created += 1
        else:
            updated += 1

        row.description = r.get("description")
        row.default_branch = r.get("default_branch") or "main"
        row.is_private = bool(r.get("private", False))
        if r.get("html_url"):
            row.url = r["html_url"]
        if org_row is not None:
            row.org_id = org_row.id
        row.removed = False
        row.last_synced_at = now

    removed = 0
    if org_row is not None and complete:
        stale_rows = (
            db.execute(
                select(GitHubRepo).where(
                    GitHubRepo.org_id == org_row.id,
                    GitHubRepo.user_id == user_id,
                    GitHubRepo.removed.is_(False),
                    GitHubRepo.full_name.notin_(seen),
                )
            )
            .scalars()
            .all()
        )
        for row in stale_rows:
            row.removed = True
            removed += 1

    db.commit()
    return {
        "org_id": org_row.id if org_row else None,
        "created": created,
        "updated": updated,
        "removed": removed,
    }
