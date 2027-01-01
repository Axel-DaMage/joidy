"""Endpoints for triggering generated vault file writes and vault git sync (#768)."""

import asyncio
import contextlib
import json
import logging
import os
import secrets
import shutil
import stat
import tempfile
from datetime import datetime
from typing import IO, Annotated, Any
from urllib.parse import urlencode, urlparse

import aiofiles
import httpx
from config import settings
from database import get_db
from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status
from models.config import SystemConfig
from models.vault_git import VaultGitLink, VaultGitSyncState
from pydantic import BaseModel, ConfigDict, Field
from services import notion_import, template_service
from services.auth_service import get_current_user_or_internal, verify_internal_token
from services.http_client import internal_headers
from services.joidy_vault_writer import (
    DAILY_DIR,
    daily_note_date_patterns,
    restore_goals_from_vault,
    validate_managed_folder,
    write_daily,
    write_objectives,
    write_skills,
)
from services.timezone_utils import get_logical_today
from services.url_security import URLValidationError, validate_public_https_url
from services.vault_doctor import run_vault_doctor
from services.vault_paths import (
    get_effective_vault_path,
    normalize_source_path,
    resolve_confined_source_path,
    vault_id_for_user,
)
from services.vault_provision import provision_vault
from sqlalchemy.orm import Session

from routers import websocket
from routers.upload import _UPLOAD_CHUNK_BYTES

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/vault", tags=["vault"])

DEFAULT_VAULT_ID = "default"
# Slightly above the worker's own git-op timeout so its 504 surfaces first.
_WORKER_GIT_TIMEOUT = 130.0


def _scoped_vault_id(user_id: int | None, requested: str = DEFAULT_VAULT_ID) -> str:
    """``vault_id`` the caller may actually operate on (#2595).

    The bootstrap owner keeps the historical multi-vault contract — they may
    pass any ``vault_id`` (including ``user:{id}`` to manage a member's
    linked repo). Every other user is pinned to their own tenancy-derived
    id so a member can never reach another user's git link, conditions or
    sync state.
    """
    if not user_id or int(user_id) <= 1:
        return requested or DEFAULT_VAULT_ID
    return vault_id_for_user(user_id)


@router.post("/write-daily")
def trigger_write_daily(db: Session = Depends(get_db), user_id: int = Depends(get_current_user_or_internal)) -> Any:
    try:
        ok = write_daily(db, user_id=user_id)
    except Exception as exc:
        logger.exception("Failed to write daily note to vault")
        raise HTTPException(status_code=503, detail="Vault not ready") from exc
    # Report the RESOLVED folder + filename actually used (#2481, #2482):
    # invalid persisted values fall back to the managed defaults inside
    # write_daily, so echoing the raw setting would point clients at a file
    # that was never written.
    folder = validate_managed_folder(settings.daily_notes_folder, DAILY_DIR)
    filename_pattern, _title_pattern = daily_note_date_patterns()
    filename = f"{get_logical_today().strftime(filename_pattern)}.md"
    return {"status": "ok" if ok else "no_vault", "folder": folder, "file": f"{folder}/{filename}"}


@router.post("/write-objectives")
def trigger_write_objectives(
    db: Session = Depends(get_db), user_id: int = Depends(get_current_user_or_internal)
) -> Any:
    try:
        ok = write_objectives(db, user_id=user_id)
    except Exception as exc:
        logger.exception("Failed to write objective files to vault")
        raise HTTPException(status_code=503, detail="Vault not ready") from exc
    return {"status": "ok" if ok else "no_vault"}


@router.post("/write-skills")
def trigger_write_skills(db: Session = Depends(get_db), user_id: int = Depends(get_current_user_or_internal)) -> Any:
    try:
        ok = write_skills(db, user_id=user_id)
    except Exception as exc:
        logger.exception("Failed to write skills file to vault")
        raise HTTPException(status_code=503, detail="Vault not ready") from exc
    return {"status": "ok" if ok else "no_vault"}


@router.post("/provision")
def trigger_provision_vault(
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user_or_internal),
) -> Any:
    """Materialize + seed the configured vault when it is missing or empty (#2491).

    Idempotent and safe to call on demand: a non-empty vault is reported as
    ``existing`` and never modified. See services/vault_provision.py.
    Non-bootstrap users provision their own ``.users/{id}`` root (#2595).
    """
    try:
        return provision_vault(db, user_id=user_id)
    except Exception as exc:
        logger.exception("Failed to provision vault")
        raise HTTPException(status_code=503, detail="Vault not ready") from exc


@router.post("/restore-goals")
def trigger_restore_goals(
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user_or_internal),
) -> Any:
    """Restore goals from joidy_managed files in Objetivos/ (#504)."""
    try:
        return restore_goals_from_vault(db, user_id=user_id)
    except Exception:
        logger.exception("Failed to restore goals from vault")
        raise HTTPException(status_code=503, detail="Vault not ready")


@router.get("/doctor")
def vault_doctor(db: Session = Depends(get_db), user_id: int = Depends(get_current_user_or_internal)) -> Any:
    """Validate the configured vault against the format spec (#2496).

    Read-only health report: managed-folder resolution, orphan
    ``joidy_managed``/``joidy_generated`` markers and managed sections, and
    watcher-importable file counts — see ``docs/vault-format.md``.
    """
    try:
        return run_vault_doctor(db, user_id=user_id)
    except Exception as exc:
        logger.exception("Vault doctor check failed")
        raise HTTPException(status_code=503, detail="Vault not ready") from exc


@router.get("/templates")
def list_vault_templates(db: Session = Depends(get_db), user_id: int = Depends(get_current_user_or_internal)) -> Any:
    """List note templates from the configured vault templates folder (#2530).

    The folder is the DB-backed ``vault_templates_folder`` system_config key
    (default ``Templates``, set via ``POST /config``); the listing is a
    confined read of its direct ``.md`` children and always succeeds — an
    unconfigured/missing vault or folder yields an empty list.
    """
    return template_service.list_templates(db, user_id=user_id)


# ── Vault Git Sync (#768) ────────────────────────────────────────────────


class VaultGitLinkRequest(BaseModel):
    repo_url: str = Field(max_length=500)
    branch: str | None = Field(default=None, max_length=200)
    vault_id: str = Field(default=DEFAULT_VAULT_ID, max_length=100)


class VaultGitCommitRequest(BaseModel):
    message: str | None = Field(default=None, max_length=500)
    vault_id: str = Field(default=DEFAULT_VAULT_ID, max_length=100)


class AutoCommitConditions(BaseModel):
    """Commit trigger settings (#772). Disabled = enabled: false (never 0)."""

    model_config = ConfigDict(extra="ignore")

    enabled: bool = True
    intervalMin: int | None = Field(default=15, ge=1)
    onChanges: int | None = Field(default=5, ge=1)
    onSave: bool = False
    onIdleSec: int | None = Field(default=None, ge=1)


class AutoPushConditions(BaseModel):
    """Push trigger settings (#772). Disabled = enabled: false (never 0)."""

    model_config = ConfigDict(extra="ignore")

    enabled: bool = True
    intervalMin: int | None = Field(default=60, ge=1)
    onCommit: bool = False
    onCommits: int | None = Field(default=None, ge=1)


class AutoPullConditions(BaseModel):
    """Pull trigger settings (#772). Disabled = enabled: false (never 0)."""

    model_config = ConfigDict(extra="ignore")

    enabled: bool = True
    intervalMin: int | None = Field(default=None, ge=1)
    onStartup: bool = True
    beforePush: bool = True


class GitSyncConditions(BaseModel):
    """Per-vault automated commit/push/pull trigger conditions (#772).

    Defaults: commit on 5 changes or 15min idle/interval, push hourly (60min).
    """

    model_config = ConfigDict(extra="ignore")

    autoCommit: AutoCommitConditions = Field(default_factory=AutoCommitConditions)
    autoPush: AutoPushConditions = Field(default_factory=AutoPushConditions)
    autoPull: AutoPullConditions = Field(default_factory=AutoPullConditions)
    commitMessage: str = Field(default="vault sync: {{date}}", min_length=1, max_length=500)
    ignoreObsidianGitConfig: bool = False


class VaultGitignorePayload(BaseModel):
    """Vault-root ``.gitignore`` content edited from Git Sync settings."""

    content: str = Field(max_length=20000)


_UNLINKED_CONDITIONS_PREFIX = "vault_git_conditions:"


def _unlinked_conditions_key(vault_id: str) -> str:
    return f"{_UNLINKED_CONDITIONS_PREFIX}{vault_id}"


def _read_raw_conditions(db: Session, vault_id: str) -> dict | None:
    """Read raw stored conditions dict (may include private ``_explicit`` key)."""
    link = _get_link(db, vault_id)
    if link is not None and isinstance(link.conditions, dict):
        return dict(link.conditions)
    row = db.query(SystemConfig).filter(SystemConfig.key == _unlinked_conditions_key(vault_id)).first()
    if row is not None and row.value:
        try:
            parsed = json.loads(str(row.value))
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            logger.debug("Unreadable fallback conditions for vault %s", vault_id)
    return None


def _parse_conditions(raw: dict | None) -> tuple[GitSyncConditions, set[str]]:
    """Split a raw stored dict into a validated ``GitSyncConditions`` + explicit field set."""
    if not raw:
        return GitSyncConditions(), set()
    explicit = set(raw.get("_explicit") or [])
    clean = {k: v for k, v in raw.items() if k != "_explicit"}
    return GitSyncConditions.model_validate(clean), explicit


def _merge_conditions(
    existing: GitSyncConditions,
    existing_explicit: set[str],
    incoming: GitSyncConditions,
) -> tuple[GitSyncConditions, set[str]]:
    """Merge fields explicitly present in ``incoming`` onto ``existing`` and
    record their dotted paths as user-explicit so they beat obsidian-git."""
    merged = existing.model_dump()
    explicit = set(existing_explicit)

    for section in ("autoCommit", "autoPush", "autoPull"):
        if section in incoming.model_fields_set:
            sub = getattr(incoming, section)
            sub_dump = sub.model_dump()
            for field in sub.model_fields_set:
                merged[section][field] = sub_dump[field]
                explicit.add(f"{section}.{field}")

    for top_field in ("commitMessage", "ignoreObsidianGitConfig"):
        if top_field in incoming.model_fields_set:
            merged[top_field] = getattr(incoming, top_field)
            explicit.add(top_field)

    return GitSyncConditions.model_validate(merged), explicit


def _write_raw_conditions(db: Session, vault_id: str, conditions: GitSyncConditions, explicit: set[str]) -> None:
    """Persist conditions in ``vault_git_link.conditions`` (or SystemConfig fallback if unlinked)."""
    stored = conditions.model_dump()
    stored["_explicit"] = sorted(explicit)
    link = _get_link(db, vault_id)
    if link is not None:
        link.conditions = stored
        fallback = db.query(SystemConfig).filter(SystemConfig.key == _unlinked_conditions_key(vault_id)).first()
        if fallback is not None:
            db.delete(fallback)
    else:
        key = _unlinked_conditions_key(vault_id)
        row = db.query(SystemConfig).filter(SystemConfig.key == key).first()
        serialized = json.dumps(stored)
        if row is None:
            db.add(SystemConfig(key=key, value=serialized))
        else:
            row.value = serialized
    db.commit()


def _open_vault_dir_fd(user_id: int | None = 1) -> int:
    vault = get_effective_vault_path(user_id)
    if not vault:
        raise PermissionError("Vault path is not configured")
    vault_real = os.path.realpath(vault)
    if not os.path.isdir(vault_real):
        raise PermissionError("Vault path is not a directory")
    dir_flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    return os.open(vault_real, dir_flags)


def _open_vault_gitignore_read(user_id: int | None = 1) -> IO[str]:
    """Open the vault-root ``.gitignore`` for reading without following a leaf symlink."""
    dir_fd = _open_vault_dir_fd(user_id)
    try:
        nofollow = getattr(os, "O_NOFOLLOW", 0)
        file_fd = os.open(".gitignore", os.O_RDONLY | nofollow, dir_fd=dir_fd)
    finally:
        os.close(dir_fd)

    try:
        if not stat.S_ISREG(os.fstat(file_fd).st_mode):
            raise PermissionError(".gitignore is not a regular file")
        return os.fdopen(file_fd, "r", encoding="utf-8")
    except BaseException:
        os.close(file_fd)
        raise


def _write_vault_gitignore_atomic(content: str, user_id: int | None = 1) -> None:
    """Atomically replace the vault-root ``.gitignore`` without following a leaf symlink."""
    dir_fd = _open_vault_dir_fd(user_id)
    tmp_name: str | None = None
    try:
        try:
            existing = os.lstat(".gitignore", dir_fd=dir_fd)
        except FileNotFoundError:
            existing = None
        if existing is not None and not stat.S_ISREG(existing.st_mode):
            raise PermissionError(".gitignore is not a regular file")

        nofollow = getattr(os, "O_NOFOLLOW", 0)
        tmp_name = f".gitignore.tmp.{secrets.token_hex(8)}"
        file_fd = os.open(tmp_name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | nofollow, 0o666, dir_fd=dir_fd)
        try:
            f = os.fdopen(file_fd, "w", encoding="utf-8")
        except BaseException:
            os.close(file_fd)
            raise
        with f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, ".gitignore", src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
        tmp_name = None
    finally:
        if tmp_name is not None:
            with contextlib.suppress(OSError):
                os.unlink(tmp_name, dir_fd=dir_fd)
        os.close(dir_fd)


def _vault_gitignore_unavailable(exc: Exception) -> HTTPException:
    logger.warning("Vault .gitignore unavailable: %s", type(exc).__name__)
    return HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Vault not ready")


class VaultGitStateReport(BaseModel):
    """State the worker pushes after every git transition (#768)."""

    vault_id: str = Field(default=DEFAULT_VAULT_ID, max_length=100)
    enabled: bool | None = None
    linked: bool | None = None
    branch: str | None = Field(default=None, max_length=200)
    ahead: int = 0
    behind: int = 0
    dirty: bool = False
    conflict_state: str | None = Field(default=None, max_length=50)
    detail: str | None = Field(default=None, max_length=2000)
    last_commit_at: datetime | None = None
    last_push_at: datetime | None = None
    last_pull_at: datetime | None = None


def _require_internal(request: Request) -> None:
    """Gate internal-only endpoints to the worker's INTERNAL_API_TOKEN.

    The router-level dependency already lets user JWTs through
    (``get_current_user_or_internal``), so endpoints that resolve git
    credentials or accept worker state must re-check the service token —
    a user token must not read the GitHub PAT (#768).
    """
    auth = request.headers.get("authorization") or ""
    scheme, _, token = auth.partition(" ")
    if scheme.lower() != "bearer" or not verify_internal_token(token):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Internal service token required")


def _get_link(db: Session, vault_id: str) -> VaultGitLink | None:
    return db.query(VaultGitLink).filter(VaultGitLink.vault_id == vault_id).first()


def _get_state(db: Session, vault_id: str) -> VaultGitSyncState | None:
    return db.query(VaultGitSyncState).filter(VaultGitSyncState.vault_id == vault_id).first()


def _repo_host_allowed(url: str) -> bool:
    """True when ``url``'s host is inside ``GIT_SYNC_ALLOWED_HOSTS`` (exact
    or subdomain match). Public-HTTPS alone is not sufficient: the worker
    attaches GITHUB_TOKEN to remote calls, so a link to an arbitrary public
    host would exfiltrate the PAT (#768 review)."""
    host = (urlparse(url).hostname or "").lower()
    allowed = [h.strip().lower() for h in settings.git_sync_allowed_hosts.split(",") if h.strip()]
    return any(host == h or host.endswith(f".{h}") for h in allowed)


def _resolve_git_token(link: VaultGitLink) -> str | None:
    """Resolve the credential referenced by ``link.auth_ref``.

    Only ``env:GITHUB_TOKEN`` exists today; the column leaves room for
    per-link credential sources later without a schema change.

    ``env:GITHUB_TOKEN`` is the *bootstrap* credential (#2595 review): it
    resolves only for the ``default`` vault. A ``user:{id}`` link resolves
    to ``None`` until per-user git credentials exist — otherwise any
    authenticated member could link a repo and have the worker clone or
    push it with the owner's PAT (private-repo read, vault exfiltration).
    """
    if link.auth_ref == "env:GITHUB_TOKEN" and link.vault_id == DEFAULT_VAULT_ID:
        return settings.github_token or None
    return None


def _db_state_payload(db: Session, vault_id: str) -> dict:
    """``_state_payload`` fed by the two sync lookups — runs off the event loop."""
    return _state_payload(_get_link(db, vault_id), _get_state(db, vault_id))


def _state_payload(link: VaultGitLink | None, st: VaultGitSyncState | None) -> dict:
    """Shape the ``{ok, detail, lastSync}`` response required by #768."""
    return {
        "ok": True,
        "linked": link is not None,
        "repo_url": link.repo_url if link else None,
        "detail": (st.detail if st and st.detail else "") or "",
        "lastSync": {
            "branch": st.branch if st else None,
            "ahead": st.commits_ahead if st else 0,
            "behind": st.commits_behind if st else 0,
            "dirty": st.dirty if st else False,
            "conflict_state": st.conflict_state if st else None,
            "last_commit_at": st.last_commit_at.isoformat() if st and st.last_commit_at else None,
            "last_push_at": st.last_push_at.isoformat() if st and st.last_push_at else None,
            "last_pull_at": st.last_pull_at.isoformat() if st and st.last_pull_at else None,
        },
    }


async def _worker_git(path: str, payload: dict | None = None, timeout: float = _WORKER_GIT_TIMEOUT) -> dict:
    """Best-effort call into the worker's internal git control surface."""
    headers = internal_headers()
    async with httpx.AsyncClient(timeout=timeout) as client:
        if payload is None:
            r = await client.get(f"{settings.worker_url}{path}", headers=headers)
        else:
            r = await client.post(f"{settings.worker_url}{path}", json=payload, headers=headers)
        r.raise_for_status()
        return dict(r.json())


async def _notify_worker_reload() -> None:
    """Wake the worker's git-sync loop after link changes (best-effort)."""
    try:
        await _worker_git("/git/reload", payload={}, timeout=5.0)
    except Exception as exc:
        logger.debug("Worker git reload notify failed: %s", type(exc).__name__)


@router.post("/git/link", status_code=status.HTTP_201_CREATED)
async def link_vault_repo(
    payload: VaultGitLinkRequest,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user_or_internal),
) -> Any:
    """Link a GitHub repo as the vault's git remote (#768).

    One active link per vault — re-linking replaces the previous row.
    Non-bootstrap users are pinned to their own ``user:{id}`` vault_id
    (#2595).
    """
    payload.vault_id = _scoped_vault_id(user_id, payload.vault_id)
    try:
        repo_url = validate_public_https_url(payload.repo_url.strip())
    except URLValidationError as exc:
        raise HTTPException(status_code=422, detail=f"Invalid repo_url: {exc}") from exc
    if not _repo_host_allowed(repo_url):
        raise HTTPException(status_code=422, detail="Invalid repo_url: host is not in GIT_SYNC_ALLOWED_HOSTS")
    last_sync = await asyncio.to_thread(_link_vault_row, db, payload, repo_url)
    await _notify_worker_reload()
    return {
        "ok": True,
        "detail": "linked",
        "lastSync": last_sync,
    }


def _link_vault_row(db: Session, payload: "VaultGitLinkRequest", repo_url: str) -> Any:
    """Upsert the vault→repo link row and return the ``lastSync`` payload —
    runs off the event loop."""
    link = _get_link(db, payload.vault_id)
    if link is None:
        link = VaultGitLink(vault_id=payload.vault_id, repo_url=repo_url)
        # Migrate any conditions configured before the repo was linked (#772).
        fallback = db.query(SystemConfig).filter(SystemConfig.key == _unlinked_conditions_key(payload.vault_id)).first()
        if fallback is not None and fallback.value:
            try:
                parsed = json.loads(str(fallback.value))
                if isinstance(parsed, dict):
                    link.conditions = parsed
            except Exception:
                logger.debug("Ignoring unreadable fallback conditions for vault %s", payload.vault_id)
            db.delete(fallback)
        db.add(link)
    else:
        link.repo_url = repo_url
    link.branch = payload.branch or None
    link.auth_ref = "env:GITHUB_TOKEN"
    db.commit()
    return _db_state_payload(db, payload.vault_id)["lastSync"]


@router.delete("/git/link")
async def unlink_vault_repo(
    vault_id: str = DEFAULT_VAULT_ID,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user_or_internal),
) -> Any:
    """Remove the vault's git link; the worker stops syncing on next check."""
    vault_id = _scoped_vault_id(user_id, vault_id)
    await asyncio.to_thread(_unlink_vault_row, db, vault_id)
    await _notify_worker_reload()
    return {"ok": True, "detail": "unlinked", "lastSync": None}


def _unlink_vault_row(db: Session, vault_id: str) -> None:
    """Delete the vault→repo link + its sync state — runs off the event loop."""
    link = _get_link(db, vault_id)
    if link is None:
        raise HTTPException(status_code=404, detail="no vault git link")
    db.delete(link)
    state = _get_state(db, vault_id)
    if state is not None:
        db.delete(state)
    db.commit()


@router.get("/git/status")
async def vault_git_status(
    vault_id: str = DEFAULT_VAULT_ID,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user_or_internal),
) -> Any:
    """Stored git-sync state (branch, ahead/behind, dirty, conflict)."""
    vault_id = _scoped_vault_id(user_id, vault_id)
    payload = await asyncio.to_thread(_db_state_payload, db, vault_id)
    try:
        live = await _worker_git(f"/git/status?{urlencode({'vault_id': vault_id})}", timeout=5.0)
    except Exception:
        live = None
    if isinstance(live, dict):
        payload["worker"] = live
    return payload


async def _proxy_git_op(path: str, payload: dict | None = None) -> dict:
    try:
        result = await _worker_git(path, payload=payload or {})
    except httpx.HTTPStatusError as exc:
        raise HTTPException(status_code=exc.response.status_code, detail="worker git operation failed") from exc
    except Exception as exc:
        logger.exception("Worker git operation %s unreachable", path)
        raise HTTPException(status_code=503, detail="Worker unreachable") from exc
    if not isinstance(result, dict):
        raise HTTPException(status_code=502, detail="unexpected worker response")
    return {"ok": bool(result.get("ok")), "detail": result.get("detail") or "", "lastSync": result.get("lastSync")}


@router.post("/git/pull")
async def vault_git_pull(
    vault_id: str = DEFAULT_VAULT_ID,
    user_id: int = Depends(get_current_user_or_internal),
) -> Any:
    """Manual pull trigger — proxied to the worker (#768)."""
    return await _proxy_git_op("/git/pull", {"vault_id": _scoped_vault_id(user_id, vault_id)})


@router.post("/git/push")
async def vault_git_push(
    vault_id: str = DEFAULT_VAULT_ID,
    user_id: int = Depends(get_current_user_or_internal),
) -> Any:
    """Manual push trigger — proxied to the worker (#768)."""
    return await _proxy_git_op("/git/push", {"vault_id": _scoped_vault_id(user_id, vault_id)})


@router.post("/git/commit")
async def vault_git_commit(
    payload: VaultGitCommitRequest | None = None,
    user_id: int = Depends(get_current_user_or_internal),
) -> Any:
    """Manual commit trigger — proxied to the worker (#768)."""
    message = payload.message if payload else None
    requested = payload.vault_id if payload else DEFAULT_VAULT_ID
    return await _proxy_git_op(
        "/git/commit",
        {"message": message, "vault_id": _scoped_vault_id(user_id, requested)},
    )


@router.get("/git/conditions", response_model=GitSyncConditions)
def get_vault_git_conditions(
    vault_id: str = DEFAULT_VAULT_ID,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user_or_internal),
) -> GitSyncConditions:
    """Return per-vault git-sync trigger conditions; always 200 (#772)."""
    conditions, _ = _parse_conditions(_read_raw_conditions(db, _scoped_vault_id(user_id, vault_id)))
    return conditions


@router.put("/git/conditions", response_model=GitSyncConditions)
async def update_vault_git_conditions(
    payload: GitSyncConditions,
    vault_id: str = DEFAULT_VAULT_ID,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user_or_internal),
) -> GitSyncConditions:
    """Update per-vault git-sync trigger conditions; always 200 (#772)."""
    vault_id = _scoped_vault_id(user_id, vault_id)
    existing, existing_explicit = _parse_conditions(_read_raw_conditions(db, vault_id))
    merged, explicit = _merge_conditions(existing, existing_explicit, payload)
    _write_raw_conditions(db, vault_id, merged, explicit)
    await _notify_worker_reload()
    return merged


@router.post("/git/conditions/reset", response_model=GitSyncConditions)
async def reset_vault_git_conditions(
    vault_id: str = DEFAULT_VAULT_ID,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user_or_internal),
) -> GitSyncConditions:
    """Reset per-vault git-sync trigger conditions to defaults; always 200 (#772)."""
    vault_id = _scoped_vault_id(user_id, vault_id)
    link = _get_link(db, vault_id)
    if link is not None:
        link.conditions = None
    fallback = db.query(SystemConfig).filter(SystemConfig.key == _unlinked_conditions_key(vault_id)).first()
    if fallback is not None:
        db.delete(fallback)
    db.commit()
    await _notify_worker_reload()
    return GitSyncConditions()


@router.get("/git/gitignore")
def get_vault_gitignore(user_id: int = Depends(get_current_user_or_internal)) -> Any:
    """Read the vault-root ``.gitignore`` for the Git Sync settings editor."""
    try:
        with _open_vault_gitignore_read(user_id) as f:
            content = f.read()
    except FileNotFoundError:
        return {"content": "", "exists": False}
    except OSError as exc:
        raise _vault_gitignore_unavailable(exc) from exc
    return {"content": content, "exists": True}


@router.put("/git/gitignore")
def update_vault_gitignore(
    payload: VaultGitignorePayload,
    user_id: int = Depends(get_current_user_or_internal),
) -> Any:
    """Write the vault-root ``.gitignore`` from the Git Sync settings editor."""
    if "\x00" in payload.content:
        raise HTTPException(status_code=422, detail="Invalid .gitignore content")
    try:
        _write_vault_gitignore_atomic(payload.content, user_id)
    except OSError as exc:
        raise _vault_gitignore_unavailable(exc) from exc
    return {"content": payload.content, "exists": True}


@router.get("/git/internal/link", dependencies=[Depends(_require_internal)])
def vault_git_internal_link(vault_id: str = DEFAULT_VAULT_ID, db: Session = Depends(get_db)) -> Any:
    """Worker-facing link lookup: repo coordinates, resolved auth token, and conditions."""
    link = _get_link(db, vault_id)
    if link is None:
        raw = _read_raw_conditions(db, vault_id)
        conditions, explicit = _parse_conditions(raw)
        return {
            "linked": False,
            "conditions": conditions.model_dump() if raw is not None else None,
            "explicit_fields": sorted(explicit),
        }
    conditions, explicit = _parse_conditions(link.conditions if isinstance(link.conditions, dict) else None)
    return {
        "linked": True,
        "repo_url": link.repo_url,
        "branch": link.branch,
        "token": _resolve_git_token(link),
        "conditions": conditions.model_dump() if link.conditions is not None else None,
        "explicit_fields": sorted(explicit),
    }


@router.get("/git/internal/links", dependencies=[Depends(_require_internal)])
def vault_git_internal_links(db: Session = Depends(get_db)) -> Any:
    """Worker-facing discovery of every linked vault (#2595).

    The git-sync watcher runs one sync loop per linked ``vault_id`` — the
    bootstrap ``default`` root plus every ``user:{id}`` tenancy root. Only
    existing link rows are returned (a ``vault_id`` without a row is
    unlinked by definition); each entry mirrors the ``/git/internal/link``
    payload so the worker needs no follow-up call to decide linkage.
    """
    links = []
    for link in db.query(VaultGitLink).order_by(VaultGitLink.vault_id).all():
        conditions, explicit = _parse_conditions(link.conditions if isinstance(link.conditions, dict) else None)
        links.append(
            {
                "vault_id": link.vault_id,
                "linked": True,
                "repo_url": link.repo_url,
                "branch": link.branch,
                "token": _resolve_git_token(link),
                "conditions": conditions.model_dump() if link.conditions is not None else None,
                "explicit_fields": sorted(explicit),
            }
        )
    return {"links": links}


@router.post("/git/internal/state", dependencies=[Depends(_require_internal)])
def vault_git_internal_state(payload: VaultGitStateReport, db: Session = Depends(get_db)) -> Any:
    """Worker-facing sync-state report: persisted + broadcast as
    ``vault.git.status`` (and ``notify_git_conflict`` on conflicts) over WebSocket (#768, #772)."""
    st = _get_state(db, payload.vault_id)
    if st is None:
        st = VaultGitSyncState(vault_id=payload.vault_id)
        db.add(st)
    st.branch = payload.branch
    st.commits_ahead = payload.ahead
    st.commits_behind = payload.behind
    st.dirty = payload.dirty
    st.conflict_state = payload.conflict_state
    st.detail = payload.detail
    st.last_commit_at = payload.last_commit_at
    st.last_push_at = payload.last_push_at
    st.last_pull_at = payload.last_pull_at
    db.commit()
    last_sync = _state_payload(None, st)["lastSync"]
    websocket.broadcast_vault_git_status({"vault_id": payload.vault_id, "state": last_sync})
    if payload.conflict_state == "conflict":
        websocket.broadcast_git_conflict(
            {
                "vault_id": payload.vault_id,
                "detail": payload.detail or "git pull conflict detected",
                "state": last_sync,
            }
        )
    return {"ok": True}


# ── Notion export import (#2493) ──────────────────────────────────────────


class NotionImportRequest(BaseModel):
    """Import an unzipped Notion "Markdown & CSV" export staged in the vault."""

    export_path: str = Field(min_length=1, max_length=1000)
    target_folder: str | None = Field(default=None, max_length=255)
    dry_run: bool = False


@router.post("/import/notion")
def import_notion_export(
    payload: NotionImportRequest,
    user_id: int = Depends(get_current_user_or_internal),
) -> Any:
    """Import a Notion export directory into the vault.

    ``export_path`` may be vault-relative (``staging/notion-export``) or an
    absolute path under the vault — it must always resolve *inside* the vault
    root; the API never reads arbitrary host paths. Imported ``.md`` files are
    written under ``target_folder`` (default ``Notion``) where the vault
    watcher picks them up as regular imports.
    """
    normalized = normalize_source_path(payload.export_path, user_id)
    resolved = resolve_confined_source_path(normalized, require_markdown=False, user_id=user_id)
    # codeql[py/path-injection] — resolved is vault-confined by resolve_confined_source_path (realpath+commonpath)
    if resolved is None or not os.path.isdir(resolved):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="export_path must be an existing directory inside the vault",
        )
    target = validate_managed_folder(payload.target_folder, notion_import.DEFAULT_TARGET_FOLDER)
    target_resolved = resolve_confined_source_path(
        os.path.join(get_effective_vault_path(user_id), *target.split("/")),
        require_markdown=False,
        user_id=user_id,
    )
    if target_resolved is not None and os.path.commonpath((resolved, target_resolved)) == resolved:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="target_folder must not be inside the export directory",
        )
    # codeql[py/path-injection] — resolved is vault-confined by resolve_confined_source_path (realpath+commonpath)
    report = notion_import.run_import(resolved, target, dry_run=payload.dry_run, user_id=user_id)
    return {
        "export_path": resolved,
        "target_folder": target,
        "dry_run": payload.dry_run,
        **report,
    }


# Browsers disagree on the zip media type (application/zip on Chrome,
# application/octet-stream on Safari, x-zip-compressed elsewhere) — the gate
# is the PK magic + valid-zipfile check downstream, not the declared type.
_NOTION_ZIP_CONTENT_TYPES = {
    "application/zip",
    "application/x-zip-compressed",
    "multipart/x-zip",
    "application/octet-stream",
}


@router.post("/import/notion/upload")
async def import_notion_export_upload(
    file: UploadFile = File(...),
    target_folder: Annotated[str | None, Form(max_length=255)] = None,
    dry_run: Annotated[bool, Form()] = False,
    user_id: int = Depends(get_current_user_or_internal),
) -> Any:
    """Import a zipped Notion "Markdown & CSV" export uploaded from the UI (#2527).

    Streams the body under the ``upload_max_file_bytes`` cap — this route is
    exempt from the global JSON body cap (``BodySizeLimitMiddleware``) and
    enforces its own streamed gate like ``routers/upload.py`` — then unzips
    into a hidden staging dir inside the vault (``/.joidy-notion-import-*``:
    hidden segments are ignored by the vault watcher), runs the same
    ``run_import`` pipeline as ``POST /vault/import/notion`` and always
    removes the staging dir afterwards. Unsafe zip members (absolute paths,
    ``..`` traversal, symlinks, decompression bombs) abort with 400 before a
    single byte is extracted.
    """
    content_type = (file.content_type or "application/octet-stream").split(";")[0].strip().lower()
    if content_type not in _NOTION_ZIP_CONTENT_TYPES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="El archivo debe ser un .zip de export de Notion",
        )

    vault_root = get_effective_vault_path(user_id)
    vault_real = os.path.realpath(vault_root) if vault_root else ""
    if not vault_real or not os.path.isdir(vault_real):
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Vault not ready")

    target = validate_managed_folder(target_folder, notion_import.DEFAULT_TARGET_FOLDER)
    # Hidden staging dir inside the vault: mkdtemp anchors it under the real
    # vault root, and the dot prefix keeps it out of the watcher (#2527).
    staging = tempfile.mkdtemp(prefix=".joidy-notion-import-", dir=vault_real)
    try:
        zip_path = os.path.join(staging, "export.zip")
        extract_dir = os.path.join(staging, "tree")
        os.makedirs(extract_dir)

        # Same streamed gate as routers/upload._save_upload (#2273): the body
        # cap middleware exempts this route, so this loop is the only bound —
        # it aborts the moment the running total crosses the limit.
        received = 0
        async with aiofiles.open(zip_path, "wb") as dst:
            while chunk := await file.read(_UPLOAD_CHUNK_BYTES):
                received += len(chunk)
                if received > settings.upload_max_file_bytes:
                    raise HTTPException(status_code=413, detail="Archivo demasiado grande")
                await dst.write(chunk)

        try:
            export_root = await asyncio.to_thread(notion_import.extract_export_zip, zip_path, extract_dir)
        except notion_import.UnsafeZipEntryError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

        report = await asyncio.to_thread(
            notion_import.run_import, export_root, target, dry_run=dry_run, user_id=user_id
        )
        return {
            "filename": file.filename or "export.zip",
            "target_folder": target,
            "dry_run": dry_run,
            **report,
        }
    finally:
        shutil.rmtree(staging, ignore_errors=True)
