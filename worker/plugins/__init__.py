# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Obsidian Plugin Bridge (#767).

Discovers installed Obsidian plugins from ``{vault}/.obsidian/plugins/``,
parses ``manifest.json`` and ``data.json`` (never executing ``main.js``),
and adapts known plugin configurations via an extensible adapter registry.
"""

from plugins.adapters.obsidian_git import ObsidianGitAdapter, ObsidianGitConfig
from plugins.registry import PluginAdapter, PluginRegistry, default_registry
from plugins.scanner import DiscoveredPlugin, PluginScanner, scan_plugins

default_registry.register(ObsidianGitAdapter())

__all__ = [
    "DiscoveredPlugin",
    "ObsidianGitAdapter",
    "ObsidianGitConfig",
    "PluginAdapter",
    "PluginRegistry",
    "PluginScanner",
    "default_registry",
    "scan_plugins",
]
