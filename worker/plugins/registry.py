# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Extensible Obsidian plugin adapter registry (#767).

Each adapter knows how to normalize a specific plugin's ``data.json``
into a typed config object Joidy's worker can consume. New adapters can
be registered at runtime without modifying the scanner or registry core.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, ClassVar

from plugins.scanner import DiscoveredPlugin


class PluginAdapter(ABC):
    """Base contract for Obsidian plugin bridge adapters."""

    plugin_id: ClassVar[str]

    @abstractmethod
    def parse_config(self, raw_config: dict[str, Any]) -> Any:
        """Parse and normalize a plugin's raw ``data.json`` dictionary."""

    def normalize(self, raw_config: dict[str, Any]) -> dict[str, Any]:
        """Return a JSON-serializable normalized dict representation."""
        parsed = self.parse_config(raw_config)
        if hasattr(parsed, "to_dict"):
            result: dict[str, Any] = parsed.to_dict()
            return result
        if isinstance(parsed, dict):
            return parsed
        raise TypeError(f"Adapter {self.plugin_id!r} returned non-serializable config")


class PluginRegistry:
    """Maps Obsidian plugin IDs to their bridge adapters."""

    def __init__(self) -> None:
        self._adapters: dict[str, PluginAdapter] = {}

    def register(self, adapter: PluginAdapter) -> None:
        """Register an adapter instance under its ``plugin_id``."""
        pid = getattr(adapter, "plugin_id", "").strip()
        if not pid:
            raise ValueError("PluginAdapter must define a non-empty plugin_id")
        self._adapters[pid] = adapter

    def unregister(self, plugin_id: str) -> None:
        """Remove a registered adapter if present."""
        self._adapters.pop(plugin_id, None)

    def get(self, plugin_id: str) -> PluginAdapter | None:
        """Look up an adapter by plugin ID, or ``None`` if unregistered."""
        return self._adapters.get(plugin_id)

    def has(self, plugin_id: str) -> bool:
        """Return True if an adapter is registered for ``plugin_id``."""
        return plugin_id in self._adapters

    def list_registered(self) -> list[str]:
        """Return sorted plugin IDs with registered adapters."""
        return sorted(self._adapters.keys())

    def adapt(self, plugin: DiscoveredPlugin) -> Any | None:
        """Resolve and run the adapter for ``plugin``, or ``None`` if unknown."""
        adapter = self.get(plugin.plugin_id)
        if adapter is None:
            return None
        return adapter.parse_config(plugin.config)


default_registry: PluginRegistry = PluginRegistry()
