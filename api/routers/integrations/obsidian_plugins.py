# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Obsidian Plugin Bridge API endpoints (#767).

Exposes discovered Obsidian plugins and their ``data.json`` configs:
- ``GET  /integrations/obsidian/plugins`` — list discovered plugins
- ``GET  /integrations/obsidian/plugins/{plugin_id}`` — single plugin record
- ``GET  /integrations/obsidian/plugins/{plugin_id}/config`` — raw config JSON
- ``PUT  /integrations/obsidian/plugins/{plugin_id}/config`` — update config JSON
- ``POST /integrations/obsidian/plugins/internal/sync`` — worker upsert/prune
"""

from __future__ import annotations

import json
import logging
import os
import re
import stat
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any

from config import settings
from database import get_db
from fastapi import APIRouter, Depends, HTTPException, Request, status
from models.plugin_config import ObsidianPluginConfig
from pydantic import BaseModel, Field
from services.auth_service import verify_internal_token
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/integrations/obsidian/plugins", tags=["integrations"])

# Safe Obsidian plugin ID pattern (prevents path traversal when writing data.json).
_PLUGIN_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,199}$")
_MAX_CONFIG_BYTES = 1 * 1024 * 1024  # 1 MiB


class ObsidianPluginOut(BaseModel):
    id: int
    plugin_id: str
    plugin_name: str
    version: str
    description: str | None = None
    author: str | None = None
    config_json: dict[str, Any]
    discovered_at: datetime
    updated_at: datetime


class ObsidianPluginListOut(BaseModel):
    plugins: list[ObsidianPluginOut]
    count: int


class ObsidianPluginConfigWriteOut(BaseModel):
    plugin_id: str
    config: dict[str, Any]
    written_to_vault: bool


class ObsidianPluginSyncItem(BaseModel):
    plugin_id: str = Field(min_length=1, max_length=200)
    plugin_name: str = Field(min_length=1, max_length=255)
    version: str = Field(default="", max_length=64)
    description: str | None = None
    author: str | None = Field(default=None, max_length=255)
    config_json: dict[str, Any] | None = None


class ObsidianPluginSyncIn(BaseModel):
    plugins: list[ObsidianPluginSyncItem] = Field(default_factory=list)
    prune: bool = True


class ObsidianPluginSyncOut(BaseModel):
    synced: int
    removed: int


def _require_internal(request: Request) -> None:
    """Gate internal worker sync to ``INTERNAL_API_TOKEN``."""
    auth = request.headers.get("authorization") or ""
    scheme, _, token = auth.partition(" ")
    if scheme.lower() != "bearer" or not verify_internal_token(token):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Internal service token required")


def _validate_plugin_id(plugin_id: str) -> str:
    if not _PLUGIN_ID_RE.match(plugin_id) or ".." in plugin_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid plugin ID")
    return plugin_id


def _to_out(row: ObsidianPluginConfig) -> ObsidianPluginOut:
    return ObsidianPluginOut(
        id=row.id,
        plugin_id=row.plugin_id,
        plugin_name=row.plugin_name,
        version=row.version,
        description=row.description,
        author=row.author,
        config_json=row.config_json if isinstance(row.config_json, dict) else {},
        discovered_at=row.discovered_at,
        updated_at=row.updated_at,
    )


def _find_plugin_dir(plugins_root: Path, plugin_id: str) -> Path | None:
    """Locate the vault directory for ``plugin_id`` by scanning ``plugins_root``.

    Resolves the folder via ``manifest.json["id"]`` (handling folders whose
    name differs from the manifest ID) and never interpolates ``plugin_id``
    directly into a filesystem path.
    """
    if not plugins_root.is_dir():
        return None
    try:
        resolved_root = plugins_root.resolve()
        entries = sorted(plugins_root.iterdir(), key=lambda p: p.name)
    except OSError:
        return None

    manifest_match: Path | None = None
    name_fallback: Path | None = None
    for entry in entries:
        if entry.name.startswith(".") or not entry.is_dir():
            continue
        try:
            resolved_entry = entry.resolve()
            resolved_entry.relative_to(resolved_root)
        except (OSError, ValueError):
            continue

        manifest_path = resolved_entry / "manifest.json"
        if manifest_path.is_file():
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                manifest = None
            if isinstance(manifest, dict):
                raw_id = manifest.get("id")
                declared_id = raw_id.strip() if isinstance(raw_id, str) and raw_id.strip() else entry.name
                if declared_id == plugin_id:
                    if entry.name == plugin_id:
                        return resolved_entry
                    manifest_match = resolved_entry
                continue

        if entry.name == plugin_id and name_fallback is None:
            name_fallback = resolved_entry

    return manifest_match or name_fallback


def _write_vault_data_json(plugin_id: str, serialized: str) -> bool:
    """Atomically write ``data.json`` to the vault's plugin directory when it exists.

    Confined strictly inside ``{obsidian_vault_path}/.obsidian/plugins/`` so
    a crafted plugin ID or symlink can never write outside the plugins folder.
    Uses a temporary file + ``os.replace`` so a mid-write failure (e.g. ENOSPC)
    never truncates the existing ``data.json``.
    """
    plugins_root = Path(settings.obsidian_vault_path) / ".obsidian" / "plugins"
    plugin_dir = _find_plugin_dir(plugins_root, plugin_id)
    if plugin_dir is None:
        return False
    data_path = plugin_dir / "data.json"
    tmp_path: Path | None = None
    try:
        # Resolve symlinks confined inside plugin_dir so atomic replace updates
        # the target without severing an in-folder symlink.
        target_path = data_path
        if data_path.is_symlink():
            target_path = data_path.resolve()
            target_path.relative_to(plugin_dir)

        try:
            file_mode = stat.S_IMODE(target_path.stat().st_mode)
        except OSError:
            file_mode = 0o644

        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=target_path.parent,
            prefix=".data.json.",
            suffix=".tmp",
            delete=False,
        ) as tmp_file:
            tmp_path = Path(tmp_file.name)
            tmp_file.write(serialized)
            tmp_file.flush()
        os.chmod(tmp_path, file_mode)
        os.replace(tmp_path, target_path)
        return True
    except (OSError, ValueError) as exc:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
        logger.warning("[obsidian-plugins] Could not write data.json to vault: %s", type(exc).__name__)
        return False


@router.get("", response_model=ObsidianPluginListOut)
def list_plugins(db: Session = Depends(get_db)) -> ObsidianPluginListOut:
    """List all discovered Obsidian plugins."""
    rows = db.query(ObsidianPluginConfig).order_by(ObsidianPluginConfig.plugin_id.asc()).all()
    items = [_to_out(r) for r in rows]
    return ObsidianPluginListOut(plugins=items, count=len(items))


@router.post("/internal/sync", response_model=ObsidianPluginSyncOut)
def sync_plugins_internal(
    payload: ObsidianPluginSyncIn,
    request: Request,
    db: Session = Depends(get_db),
) -> ObsidianPluginSyncOut:
    """Upsert discovered plugins from the worker and optionally prune removed ones."""
    _require_internal(request)

    deduped: dict[str, ObsidianPluginSyncItem] = {}
    for item in payload.plugins:
        pid = item.plugin_id.strip()
        if not _PLUGIN_ID_RE.match(pid) or ".." in pid:
            continue
        deduped[pid] = item

    seen_ids: set[str] = set(deduped.keys())
    synced = 0
    for pid, item in deduped.items():
        cfg: dict[str, Any] = item.config_json if isinstance(item.config_json, dict) else {}
        existing = db.query(ObsidianPluginConfig).filter(ObsidianPluginConfig.plugin_id == pid).first()
        if existing is None:
            db.add(
                ObsidianPluginConfig(
                    plugin_id=pid,
                    plugin_name=item.plugin_name,
                    version=item.version,
                    description=item.description,
                    author=item.author,
                    config_json=cfg,
                )
            )
        else:
            existing.plugin_name = item.plugin_name
            existing.version = item.version
            existing.description = item.description
            existing.author = item.author
            existing.config_json = cfg
        synced += 1

    removed = 0
    if payload.prune:
        if seen_ids:
            removed = (
                db.query(ObsidianPluginConfig)
                .filter(ObsidianPluginConfig.plugin_id.notin_(seen_ids))
                .delete(synchronize_session=False)
            )
        else:
            removed = db.query(ObsidianPluginConfig).delete(synchronize_session=False)

    db.commit()
    return ObsidianPluginSyncOut(synced=synced, removed=removed)


@router.get("/{plugin_id}", response_model=ObsidianPluginOut)
def get_plugin(plugin_id: str, db: Session = Depends(get_db)) -> ObsidianPluginOut:
    """Return the stored plugin record for ``plugin_id``."""
    _validate_plugin_id(plugin_id)
    row = db.query(ObsidianPluginConfig).filter(ObsidianPluginConfig.plugin_id == plugin_id).first()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Plugin not found")
    return _to_out(row)


@router.get("/{plugin_id}/config")
def get_plugin_config(plugin_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Return the stored raw ``data.json`` configuration for ``plugin_id``."""
    _validate_plugin_id(plugin_id)
    row = db.query(ObsidianPluginConfig).filter(ObsidianPluginConfig.plugin_id == plugin_id).first()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Plugin not found")
    return row.config_json if isinstance(row.config_json, dict) else {}


@router.put("/{plugin_id}/config", response_model=ObsidianPluginConfigWriteOut)
async def update_plugin_config(
    plugin_id: str,
    request: Request,
    db: Session = Depends(get_db),
) -> ObsidianPluginConfigWriteOut:
    """Update a plugin's configuration JSON in DB and vault ``data.json``.

    Returns 200 on success, 400 on invalid JSON / non-object body, and
    404 when the plugin is not installed/discovered.
    """
    _validate_plugin_id(plugin_id)

    raw_bytes = await request.body()
    if len(raw_bytes) > _MAX_CONFIG_BYTES:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Config payload too large")
    try:
        parsed = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Request body must be valid JSON") from None

    if not isinstance(parsed, dict):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Config payload must be a JSON object")

    serialized = json.dumps(parsed, indent=2, ensure_ascii=False) + "\n"
    if len(serialized.encode("utf-8")) > _MAX_CONFIG_BYTES:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Serialized config exceeds size limit")

    row = db.query(ObsidianPluginConfig).filter(ObsidianPluginConfig.plugin_id == plugin_id).first()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Plugin not found")

    row.config_json = parsed
    db.commit()
    db.refresh(row)

    written = _write_vault_data_json(plugin_id, serialized)
    return ObsidianPluginConfigWriteOut(
        plugin_id=row.plugin_id,
        config=row.config_json if isinstance(row.config_json, dict) else {},
        written_to_vault=written,
    )
