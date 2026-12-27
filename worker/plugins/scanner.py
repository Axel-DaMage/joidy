# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Obsidian plugin discovery scanner (#767).

Scans ``{vault}/.obsidian/plugins/`` for installed plugin directories,
parsing ``manifest.json`` and ``data.json``. Never reads or executes
``main.js`` or any other JavaScript file. Non-Obsidian vaults (no
``.obsidian/`` directory) return an empty list without error.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

# Cap JSON reads so a corrupt/huge file cannot OOM the worker container.
MAX_PLUGIN_JSON_BYTES = 1 * 1024 * 1024  # 1 MiB


@dataclass(frozen=True)
class DiscoveredPlugin:
    """Metadata and configuration parsed from an installed Obsidian plugin."""

    plugin_id: str
    plugin_name: str
    version: str = ""
    description: str = ""
    author: str = ""
    config: dict[str, Any] = field(default_factory=dict)
    has_data_json: bool = False

    def to_sync_payload(self) -> dict[str, Any]:
        """Serialize for ``POST /integrations/obsidian/plugins/internal/sync``."""
        return {
            "plugin_id": self.plugin_id,
            "plugin_name": self.plugin_name,
            "version": self.version,
            "description": self.description or None,
            "author": self.author or None,
            "config_json": self.config,
        }


def _read_json_object(path: Path) -> dict[str, Any] | None:
    """Read a JSON object from ``path``, returning ``None`` on error or non-dict."""
    try:
        st = path.stat()
    except OSError:
        return None
    if st.st_size > MAX_PLUGIN_JSON_BYTES:
        logger.warning("[plugin-scanner] Skipping oversized JSON file (%d bytes)", st.st_size)
        return None
    try:
        parsed = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        logger.warning("[plugin-scanner] Failed to parse JSON (%s)", type(exc).__name__)
        return None
    if not isinstance(parsed, dict):
        logger.warning("[plugin-scanner] Expected JSON object, got %s", type(parsed).__name__)
        return None
    return parsed


class PluginScanner:
    """Discovers installed Obsidian plugins inside a vault."""

    def __init__(self, vault_path: Path | str) -> None:
        self.vault_path = Path(vault_path)

    @property
    def plugins_dir(self) -> Path:
        return self.vault_path / ".obsidian" / "plugins"

    def scan_plugin(self, plugin_dir: Path) -> DiscoveredPlugin | None:
        """Parse ``manifest.json`` and optional ``data.json`` in ``plugin_dir``."""
        manifest_path = plugin_dir / "manifest.json"
        if not manifest_path.is_file():
            return None

        manifest = _read_json_object(manifest_path)
        if manifest is None:
            return None

        raw_id = manifest.get("id")
        plugin_id = raw_id.strip() if isinstance(raw_id, str) and raw_id.strip() else plugin_dir.name
        raw_name = manifest.get("name")
        plugin_name = raw_name.strip() if isinstance(raw_name, str) and raw_name.strip() else plugin_id
        raw_version = manifest.get("version")
        version = raw_version.strip() if isinstance(raw_version, str) else ""
        raw_desc = manifest.get("description")
        description = raw_desc.strip() if isinstance(raw_desc, str) else ""
        raw_author = manifest.get("author")
        author = raw_author.strip() if isinstance(raw_author, str) else ""

        data_path = plugin_dir / "data.json"
        has_data_json = data_path.is_file()
        config: dict[str, Any] = {}
        if has_data_json:
            parsed_cfg = _read_json_object(data_path)
            if parsed_cfg is not None:
                config = parsed_cfg

        return DiscoveredPlugin(
            plugin_id=plugin_id,
            plugin_name=plugin_name,
            version=version,
            description=description,
            author=author,
            config=config,
            has_data_json=has_data_json,
        )

    def scan(self) -> list[DiscoveredPlugin]:
        """Return all valid plugins under ``.obsidian/plugins/``.

        Returns an empty list when the vault has no ``.obsidian/plugins/``
        directory (non-Obsidian vaults).
        """
        root = self.plugins_dir
        if not root.is_dir():
            return []

        try:
            resolved_root = root.resolve()
        except OSError:
            return []

        discovered: list[DiscoveredPlugin] = []
        try:
            entries = sorted(root.iterdir(), key=lambda p: p.name)
        except OSError as exc:
            logger.warning("[plugin-scanner] Could not list plugins directory: %s", type(exc).__name__)
            return []

        for entry in entries:
            if entry.name.startswith("."):
                continue
            if not entry.is_dir():
                continue
            # Confinement check: skip symlinks escaping .obsidian/plugins/.
            try:
                resolved_entry = entry.resolve()
                resolved_entry.relative_to(resolved_root)
            except (OSError, ValueError):
                logger.warning("[plugin-scanner] Skipping plugin entry outside plugins directory")
                continue

            plugin = self.scan_plugin(entry)
            if plugin is not None:
                discovered.append(plugin)

        return discovered


def scan_plugins(vault_path: Path | str) -> list[DiscoveredPlugin]:
    """Convenience wrapper around :class:`PluginScanner`."""
    return PluginScanner(vault_path).scan()
