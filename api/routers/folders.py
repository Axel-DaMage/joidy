import logging
import os
import re
import shutil
from typing import Any

from database import get_db
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from services.auth_service import get_current_user
from services.folder_rename import FolderRenameConflictError, rename_vault_folder
from services.response_cache import invalidate_cache_groups
from services.vault_paths import (
    get_effective_vault_path,
    resolve_confined_source_path,
)
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/folders", tags=["folders"])

# Characters forbidden in vault folder names (mirrors note sanitization).
_INVALID_NAME_CHARS = re.compile(r'[\\/:*?"<>|]')


class FolderCreate(BaseModel):
    path: str


class FolderRename(BaseModel):
    old_path: str
    new_path: str


def _is_hidden_or_internal(name: str) -> bool:
    """True for path segments the folder API must never list nor mutate.

    Single source of truth shared by _list_vault_folders (traversal pruning)
    and _get_safe_path (create/delete denylist, #1313): any hidden directory
    (".obsidian", ".git", ".trash", …) at any depth.
    """
    return name.startswith(".")


def _get_safe_path(vault: str, requested: str, user_id: int | None = 1) -> str:
    """Resolve a vault-relative path and make sure it stays inside the vault.

    Confinement is delegated to ``resolve_confined_source_path`` — the same
    canonical realpath+commonpath boundary the notes router uses (#1287) —
    so the vault root can never resolve two different ways (#1532). On
    rejection the reason is mapped back onto the #1313 API contract:
    - the vault root itself: "." or traversal ("a/..", "%2e%2e" segments
      decoded by the router) resolve to ``vault`` — and DELETE would rmtree
      the whole vault;
    - any hidden/internal segment, mirroring _list_vault_folders pruning, so
      directories the API hides (".obsidian", ".git", ".trash", …)
      cannot be created or deleted either;
    - anything else (traversal, prefix confusion, symlink escape).
    """
    resolved = resolve_confined_source_path(os.path.join(vault, requested), require_markdown=False, user_id=user_id)
    if resolved is not None:
        return resolved
    if os.path.realpath(os.path.join(vault, requested)) == os.path.realpath(vault):
        raise HTTPException(status_code=400, detail="Cannot target the vault root")
    if any(_is_hidden_or_internal(part) for part in requested.split("/")):
        raise HTTPException(status_code=400, detail="Folder is hidden or internal")
    raise HTTPException(status_code=400, detail="Invalid path")


def _validate_folder_name(path: str) -> None:
    """Basic validation for a vault-relative folder path."""
    for part in path.split("/"):
        if not part or part in (".", ".."):
            raise HTTPException(status_code=400, detail="Invalid folder name")
        if _INVALID_NAME_CHARS.search(part):
            raise HTTPException(status_code=400, detail="Invalid folder name")
        if len(part) > 255:
            raise HTTPException(status_code=400, detail="Folder name too long")


def _list_vault_folders(vault: str) -> list[str]:
    """Recursively list vault directories as vault-relative posix paths.

    Prunes hidden dirs (".obsidian", ".git", …)
    directory from traversal so they never reach the tree.
    """
    base = os.path.realpath(vault)
    folders: list[str] = []
    for root, dirs, _files in os.walk(base):
        dirs[:] = [d for d in dirs if not _is_hidden_or_internal(d)]
        rel = os.path.relpath(root, base)
        for d in dirs:
            rel_dir = d if rel == "." else os.path.join(rel, d)
            folders.append(rel_dir.replace(os.sep, "/"))
    folders.sort()
    return folders


@router.get("/")
def list_folders(user: int = Depends(get_current_user)) -> Any:
    # ``user`` is the authenticated ``user_id`` (#2595) — the listing is
    # confined to their tenancy root; ``.users`` can never appear because it
    # is a hidden segment and sibling roots live outside their root entirely.
    vault = get_effective_vault_path(user)
    if not vault:
        raise HTTPException(status_code=400, detail="Vault path is not configured")

    try:
        folders = _list_vault_folders(vault)
        return {"folders": folders}
    except Exception:  # noqa: BLE001 — filesystem failures surface as a logged 500
        logger.exception("Failed to list folders")
        raise HTTPException(status_code=500, detail="Failed to list folders")


@router.post("/")
def create_folder(
    folder: FolderCreate,
    user: int = Depends(get_current_user),
) -> Any:
    vault = get_effective_vault_path(user)
    if not vault:
        raise HTTPException(status_code=400, detail="Vault path is not configured")

    _validate_folder_name(folder.path)
    full_path = _get_safe_path(vault, folder.path, user)
    if os.path.exists(full_path):
        raise HTTPException(status_code=400, detail="Folder already exists")

    try:
        os.makedirs(full_path, exist_ok=True)
        return {"status": "ok", "path": folder.path}
    except Exception:  # noqa: BLE001 — filesystem failures surface as a logged 500
        logger.exception("Failed to create folder %s", folder.path)
        raise HTTPException(status_code=500, detail="Failed to create folder")


@router.post("/rename")
def rename_folder(
    rename: FolderRename,
    db: Session = Depends(get_db),
    user: int = Depends(get_current_user),
) -> Any:
    """Move a vault folder on disk and keep managed-folder config in sync.

    Both paths are vault-relative; ``new_path`` may be nested (``a`` →
    ``x/y``). Stored ``source_path`` values and the managed-folder settings
    (inbox, templates, daily notes, objectives, skills, attachments) pointing
    at the renamed folder are rewritten BEFORE the on-disk move — the same
    watcher-ordering contract inbox_service documents — so notes, goals and
    the Settings → Vault pickers follow the rename automatically.
    """
    vault = get_effective_vault_path(user)
    if not vault:
        raise HTTPException(status_code=400, detail="Vault path is not configured")

    _validate_folder_name(rename.old_path)
    _validate_folder_name(rename.new_path)

    old_dir = _get_safe_path(vault, rename.old_path, user)
    new_dir = _get_safe_path(vault, rename.new_path, user)

    vault_real = os.path.realpath(vault)
    old_rel = os.path.relpath(old_dir, vault_real).replace(os.sep, "/")
    new_rel = os.path.relpath(new_dir, vault_real).replace(os.sep, "/")
    if old_dir == new_dir:
        return {
            "status": "unchanged",
            "old_path": old_rel,
            "new_path": new_rel,
            "paths_rewritten": 0,
            "config_keys_updated": [],
        }

    # A symlinked endpoint would make os.rename move the link target's name
    # while stored paths point at the resolved target — never allowed.
    if os.path.islink(os.path.join(vault, rename.old_path)) or os.path.islink(os.path.join(vault, rename.new_path)):
        raise HTTPException(status_code=400, detail="Cannot rename a symlinked folder")

    if not os.path.exists(old_dir):
        raise HTTPException(status_code=404, detail="Folder not found")
    if not os.path.isdir(old_dir):
        raise HTTPException(status_code=400, detail="Not a folder")
    if os.path.exists(new_dir) or os.path.islink(new_dir):
        # Never merge: an existing target stays untouched.
        raise HTTPException(status_code=409, detail="Target folder already exists")
    if os.path.commonpath((old_dir, new_dir)) == old_dir:
        raise HTTPException(status_code=400, detail="Cannot move a folder inside itself")

    try:
        result = rename_vault_folder(
            db,
            vault=vault_real,
            old_dir=old_dir,
            new_dir=new_dir,
            old_rel=old_rel,
            new_rel=new_rel,
            user_id=user,
        )
    except FolderRenameConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    invalidate_cache_groups("notes")
    return {
        "status": "ok",
        "old_path": old_rel,
        "new_path": new_rel,
        "paths_rewritten": result["paths_rewritten"],
        "config_keys_updated": result["config_keys_updated"],
    }


@router.delete("/{path:path}")
def delete_folder(
    path: str,
    user: int = Depends(get_current_user),
) -> Any:
    vault = get_effective_vault_path(user)
    if not vault:
        raise HTTPException(status_code=400, detail="Vault path is not configured")

    # Same contract as create (#1313): reject "."/".."/empty segments and
    # invalid characters before the resolved path ever reaches rmtree.
    _validate_folder_name(path)
    full_path = _get_safe_path(vault, path, user)
    if not os.path.exists(full_path):
        raise HTTPException(status_code=404, detail="Folder not found")

    if not os.path.isdir(full_path):
        raise HTTPException(status_code=400, detail="Not a folder")

    try:
        shutil.rmtree(full_path)
        return {"status": "ok"}
    except Exception:  # noqa: BLE001 — filesystem failures surface as a logged 500
        logger.exception("Failed to delete folder %s", path)
        raise HTTPException(status_code=500, detail="Failed to delete folder")
