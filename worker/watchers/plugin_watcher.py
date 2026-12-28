# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Obsidian Plugin Bridge watcher (#767).

Runs as a supervised worker task:
1. On startup, scans ``{vault}/.obsidian/plugins/`` and syncs all
   discovered plugin manifests and configs to the API (which persists
   them in ``obsidian_plugin_configs``).
2. Watches ``.obsidian/plugins/`` for create/delete of plugin directories
   and ``data.json`` / ``manifest.json`` changes with a 500ms debounce
   window that coalesces bursts, then re-syncs the database.
3. Handles non-Obsidian vaults (no ``.obsidian/`` directory) gracefully
   without error, polling periodically in case ``.obsidian/plugins/`` is
   created later.
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any

import auth as shared_auth
import httpx
from config import settings
from plugins.registry import PluginRegistry, default_registry
from plugins.scanner import DiscoveredPlugin, PluginScanner
from watchfiles import Change, awatch

from watchers import vault_watcher

logger = logging.getLogger(__name__)

# Author-specified 500ms debounce coalescing filesystem event bursts (#767).
PLUGIN_WATCH_DEBOUNCE_MS = 500
SYNC_TIMEOUT_SECONDS = 15.0
MISSING_DIR_POLL_SECONDS = 30.0
STARTUP_RETRY_INITIAL_SECONDS = 1.0
STARTUP_RETRY_MAX_SECONDS = 30.0

# Latest adapted plugin configs keyed by plugin_id (in-memory cache for
# sibling worker tasks such as git_sync_watcher).
_adapted_configs: dict[str, Any] = {}


def get_adapted_config(plugin_id: str) -> Any | None:
    """Return the latest adapted config for ``plugin_id``, or ``None``."""
    return _adapted_configs.get(plugin_id)


def _refresh_adapted_configs(
    plugins: list[DiscoveredPlugin],
    registry: PluginRegistry | None = None,
) -> dict[str, Any]:
    """Run registered adapters over ``plugins`` and update the in-memory cache."""
    reg = registry or default_registry
    updated: dict[str, Any] = {}
    for plugin in plugins:
        adapted = reg.adapt(plugin)
        if adapted is not None:
            updated[plugin.plugin_id] = adapted
    _adapted_configs.clear()
    _adapted_configs.update(updated)
    return updated


def _snapshot_data_mtimes(plugins_dir: Path) -> dict[Path, float]:
    """Record ``data.json`` mtimes for every immediate plugin subdirectory."""
    mtimes: dict[Path, float] = {}
    if not plugins_dir.is_dir():
        return mtimes
    try:
        entries = list(plugins_dir.iterdir())
    except OSError:
        return mtimes
    for entry in entries:
        data_file = entry / "data.json"
        try:
            mtimes[data_file] = data_file.stat().st_mtime
        except OSError:
            continue
    return mtimes


def is_relevant_change(
    plugins_dir: Path,
    change_type: Change,
    path_str: str,
    known_data_mtimes: dict[Path, float],
) -> bool:
    """Return True if a filesystem event under ``plugins_dir`` requires a resync.

    Triggers on:
    - create/delete of an immediate plugin directory under ``plugins_dir``
    - create/modify/delete of ``manifest.json`` inside a plugin directory
    - create/delete of ``data.json``, or modification whose mtime changed
    """
    try:
        rel = Path(path_str).relative_to(plugins_dir)
    except ValueError:
        return False

    parts = rel.parts
    if not parts or parts[0].startswith("."):
        return False

    # Immediate plugin directory created or deleted.
    if len(parts) == 1:
        return change_type in (Change.added, Change.deleted)

    # Files directly inside a plugin directory.
    if len(parts) == 2:
        filename = parts[1]
        if filename == "manifest.json":
            return True
        if filename == "data.json":
            if change_type in (Change.added, Change.deleted):
                return True
            data_path = plugins_dir / parts[0] / "data.json"
            try:
                current_mtime = data_path.stat().st_mtime
            except OSError:
                return True
            prev_mtime = known_data_mtimes.get(data_path)
            return prev_mtime is None or current_mtime != prev_mtime

    return False


async def _api_headers(client: httpx.AsyncClient, *, force: bool = False) -> dict[str, str]:
    token = await shared_auth.get_auth_token(client, force=force)
    return {"Authorization": f"Bearer {token}"} if token else {}


async def sync_plugins_to_api(
    client: httpx.AsyncClient,
    plugins: list[DiscoveredPlugin],
    *,
    prune: bool = True,
) -> bool:
    """Push discovered plugins to the API for DB upsert (and optional prune)."""
    payload = {
        "plugins": [p.to_sync_payload() for p in plugins],
        "prune": prune,
    }
    url = f"{settings.api_url}/integrations/obsidian/plugins/internal/sync"
    for attempt in range(2):
        try:
            headers = await _api_headers(client, force=attempt > 0)
            resp = await client.post(url, json=payload, headers=headers, timeout=SYNC_TIMEOUT_SECONDS)
            if resp.status_code == 401:
                continue
            resp.raise_for_status()
            return True
        except Exception as exc:
            logger.warning("[plugin-watcher] Failed to sync plugins to API: %s", type(exc).__name__)
            return False
    return False


async def scan_and_sync(
    vault_path: Path,
    client: httpx.AsyncClient,
    *,
    registry: PluginRegistry | None = None,
) -> tuple[list[DiscoveredPlugin], bool]:
    """Scan ``vault_path``, refresh adapted configs, and sync to the API."""
    scanner = PluginScanner(vault_path)
    plugins = scanner.scan()
    _refresh_adapted_configs(plugins, registry=registry)
    ok = await sync_plugins_to_api(client, plugins, prune=True)
    if ok:
        logger.info("[plugin-watcher] Synced %d Obsidian plugin(s)", len(plugins))
    return plugins, ok


async def _initial_sync_with_retry(vault_path: Path, plugins_dir: Path, client: httpx.AsyncClient) -> None:
    """Retry the startup sync with exponential backoff until the API accepts it."""
    backoff = STARTUP_RETRY_INITIAL_SECONDS
    while not vault_watcher.shutdown_event.is_set():
        if plugins_dir.is_dir():
            _, ok = await scan_and_sync(vault_path, client)
        else:
            logger.info("[plugin-watcher] No .obsidian/plugins directory; treating as non-Obsidian vault")
            ok = await sync_plugins_to_api(client, [], prune=True)
        if ok:
            return
        try:
            await asyncio.wait_for(vault_watcher.shutdown_event.wait(), timeout=backoff)
            return
        except TimeoutError:
            backoff = min(backoff * 2, STARTUP_RETRY_MAX_SECONDS)


async def watch_plugins() -> None:
    """Main supervised loop: initial scan + 500ms-debounced watcher."""
    vault_path = Path(settings.vault_path)
    plugins_dir = vault_path / ".obsidian" / "plugins"

    async with httpx.AsyncClient() as client:
        await _initial_sync_with_retry(vault_path, plugins_dir, client)

        while not vault_watcher.shutdown_event.is_set():
            if not plugins_dir.is_dir():
                try:
                    await asyncio.wait_for(
                        vault_watcher.shutdown_event.wait(),
                        timeout=MISSING_DIR_POLL_SECONDS,
                    )
                    return
                except TimeoutError:
                    if plugins_dir.is_dir():
                        await scan_and_sync(vault_path, client)
                    continue

            known_mtimes = _snapshot_data_mtimes(plugins_dir)
            try:
                async for changes in awatch(
                    plugins_dir,
                    debounce=PLUGIN_WATCH_DEBOUNCE_MS,
                    stop_event=vault_watcher.shutdown_event,
                ):
                    if vault_watcher.shutdown_event.is_set():
                        return
                    if any(is_relevant_change(plugins_dir, change, path, known_mtimes) for change, path in changes):
                        # Snapshot mtimes *before* uploading so edits arriving while
                        # the HTTP request is in flight still register as newer.
                        known_mtimes = _snapshot_data_mtimes(plugins_dir)
                        await scan_and_sync(vault_path, client)
            except FileNotFoundError:
                # .obsidian/plugins/ itself was removed while watching.
                logger.info("[plugin-watcher] .obsidian/plugins directory removed; pruning DB")
                await scan_and_sync(vault_path, client)
            except asyncio.CancelledError:
                raise
