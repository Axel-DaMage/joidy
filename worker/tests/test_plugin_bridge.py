# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Unit tests for the Obsidian Plugin Bridge (#767)."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import unittest
from dataclasses import dataclass
from pathlib import Path
from typing import Any, ClassVar
from unittest.mock import AsyncMock, MagicMock, patch

# Make worker sources importable from repo root during CI.
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from plugins.adapters.obsidian_git import DEFAULT_COMMIT_MESSAGE, ObsidianGitAdapter, ObsidianGitConfig
from plugins.registry import PluginAdapter, PluginRegistry, default_registry
from plugins.scanner import DiscoveredPlugin, PluginScanner, scan_plugins
from watchers import plugin_watcher, vault_watcher
from watchfiles import Change


def _make_plugin(
    vault: Path,
    folder: str,
    manifest: dict[str, Any] | str | None = None,
    data: dict[str, Any] | str | None = None,
    main_js: str | None = None,
) -> Path:
    pdir = vault / ".obsidian" / "plugins" / folder
    pdir.mkdir(parents=True, exist_ok=True)
    if manifest is not None:
        text = manifest if isinstance(manifest, str) else json.dumps(manifest)
        (pdir / "manifest.json").write_text(text, encoding="utf-8")
    if data is not None:
        text = data if isinstance(data, str) else json.dumps(data)
        (pdir / "data.json").write_text(text, encoding="utf-8")
    if main_js is not None:
        (pdir / "main.js").write_text(main_js, encoding="utf-8")
    return pdir


class TestPluginScanner(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory(prefix="joidy-plugins-")
        self.vault = Path(self._td.name)

    def tearDown(self) -> None:
        self._td.cleanup()

    def test_non_obsidian_vault_returns_empty(self) -> None:
        assert scan_plugins(self.vault) == []

    def test_missing_plugins_subdir_returns_empty(self) -> None:
        (self.vault / ".obsidian").mkdir()
        assert scan_plugins(self.vault) == []

    def test_discovers_plugins_with_and_without_data_json(self) -> None:
        _make_plugin(
            self.vault,
            "obsidian-git",
            manifest={
                "id": "obsidian-git",
                "name": "Git",
                "version": "2.24.0",
                "description": "Backup vault with git",
                "author": "Vinzent03",
            },
            data={"autoSaveInterval": 5, "syncMethod": "rebase"},
            main_js="throw new Error('must never be executed');",
        )
        _make_plugin(
            self.vault,
            "calendar",
            manifest={"id": "calendar", "name": "Calendar", "version": "1.5.10"},
        )

        plugins = PluginScanner(self.vault).scan()
        assert [p.plugin_id for p in plugins] == ["calendar", "obsidian-git"]

        cal, git = plugins
        assert cal.config == {}
        assert cal.has_data_json is False
        assert cal.version == "1.5.10"

        assert git.plugin_name == "Git"
        assert git.author == "Vinzent03"
        assert git.has_data_json is True
        assert git.config == {"autoSaveInterval": 5, "syncMethod": "rebase"}

    def test_skips_corrupt_manifest_and_falls_back_on_corrupt_data_json(self) -> None:
        _make_plugin(self.vault, "broken", manifest="{not-json")
        _make_plugin(self.vault, "no-manifest", data={"a": 1})
        _make_plugin(
            self.vault,
            "bad-data",
            manifest={"id": "bad-data", "name": "Bad Data", "version": "0.1.0"},
            data="[1, 2, 3]",
        )

        plugins = scan_plugins(self.vault)
        assert len(plugins) == 1
        assert plugins[0].plugin_id == "bad-data"
        assert plugins[0].config == {}

    def test_skips_hidden_dirs_and_escaping_symlinks(self) -> None:
        outside = Path(tempfile.mkdtemp(prefix="joidy-outside-"))
        try:
            (outside / "manifest.json").write_text(json.dumps({"id": "evil", "name": "Evil", "version": "1.0"}))
            plugins_dir = self.vault / ".obsidian" / "plugins"
            plugins_dir.mkdir(parents=True)
            (plugins_dir / "escaped").symlink_to(outside)
            _make_plugin(self.vault, ".hidden", manifest={"id": "hidden", "name": "Hidden", "version": "1.0"})
            _make_plugin(self.vault, "legit", manifest={"id": "legit", "name": "Legit", "version": "1.0"})

            plugins = scan_plugins(self.vault)
            assert [p.plugin_id for p in plugins] == ["legit"]
        finally:
            for child in outside.iterdir():
                child.unlink()
            outside.rmdir()


class TestObsidianGitAdapter(unittest.TestCase):
    def setUp(self) -> None:
        self.adapter = ObsidianGitAdapter()

    def test_empty_config_defaults_to_off_and_safe_values(self) -> None:
        cfg = self.adapter.parse_config({})
        assert isinstance(cfg, ObsidianGitConfig)
        assert cfg.to_dict() == {
            "autoPull": False,
            "autoPullIntervalMin": 0,
            "autoCommit": False,
            "autoCommitIntervalMin": 0,
            "commitMessage": DEFAULT_COMMIT_MESSAGE,
            "pullOnStartup": False,
            "syncMethod": "merge",
        }
        assert cfg.auto_push is False
        assert cfg.pull_before_push is False
        assert cfg.git_path is None

    def test_full_config_normalization_and_ui_fields_ignored(self) -> None:
        raw = {
            "commitMessage": "sync {{date}}",
            "autoSaveInterval": 10,
            "autoPullInterval": 15,
            "autoPush": True,
            "pullBeforePush": True,
            "syncMethod": "rebase",
            "gitPath": "/usr/bin/git",
            "customMessage": "manual backup",
            "pullUpdatesOnStartup": True,
            "showStatusBar": True,
            "unknownUiFlag": "ignored",
        }
        cfg = self.adapter.parse_config(raw)
        assert cfg.to_dict() == {
            "autoPull": True,
            "autoPullIntervalMin": 15,
            "autoCommit": True,
            "autoCommitIntervalMin": 10,
            "commitMessage": "sync {{date}}",
            "pullOnStartup": True,
            "syncMethod": "rebase",
        }
        assert cfg.auto_push is True
        assert cfg.pull_before_push is True
        assert cfg.git_path == "/usr/bin/git"
        assert cfg.custom_message == "manual backup"
        assert "showStatusBar" not in cfg.to_dict()
        assert "unknownUiFlag" not in cfg.to_dict()

    def test_auto_pull_on_boot_alias_and_invalid_values(self) -> None:
        raw = {
            "autoSaveInterval": -5,
            "autoPullInterval": "not-a-number",
            "syncMethod": "reset",
            "autoPullOnBoot": True,
            "customMessage": "fallback msg",
        }
        cfg = self.adapter.parse_config(raw)
        assert cfg.auto_commit is False
        assert cfg.auto_commit_interval_min == 0
        assert cfg.auto_pull is False
        assert cfg.auto_pull_interval_min == 0
        assert cfg.sync_method == "merge"
        assert cfg.pull_on_startup is True
        assert cfg.commit_message == "fallback msg"


class TestPluginRegistry(unittest.TestCase):
    def test_default_registry_includes_obsidian_git(self) -> None:
        assert default_registry.has("obsidian-git")
        plugin = DiscoveredPlugin(
            plugin_id="obsidian-git",
            plugin_name="Git",
            version="2.0.0",
            config={"autoPullInterval": 5, "syncMethod": "rebase"},
        )
        adapted = default_registry.adapt(plugin)
        assert isinstance(adapted, ObsidianGitConfig)
        assert adapted.auto_pull is True
        assert adapted.sync_method == "rebase"

    def test_registry_is_extensible_without_modifying_core(self) -> None:
        @dataclass(frozen=True)
        class DataviewConfig:
            enable_js: bool

            def to_dict(self) -> dict[str, Any]:
                return {"enableJs": self.enable_js}

        class DataviewAdapter(PluginAdapter):
            plugin_id: ClassVar[str] = "dataview"

            def parse_config(self, raw_config: dict[str, Any]) -> DataviewConfig:
                return DataviewConfig(enable_js=bool(raw_config.get("enableDataviewJs", False)))

        reg = PluginRegistry()
        reg.register(DataviewAdapter())
        assert reg.list_registered() == ["dataview"]

        dv_plugin = DiscoveredPlugin(
            plugin_id="dataview",
            plugin_name="Dataview",
            version="0.5.64",
            config={"enableDataviewJs": True},
        )
        adapted = reg.adapt(dv_plugin)
        assert isinstance(adapted, DataviewConfig)
        assert adapted.enable_js is True
        assert reg.get("dataview").normalize(dv_plugin.config) == {"enableJs": True}  # type: ignore[union-attr]

        unknown = DiscoveredPlugin(plugin_id="unknown", plugin_name="Unknown")
        assert reg.adapt(unknown) is None

        reg.unregister("dataview")
        assert not reg.has("dataview")


class TestPluginWatcher(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory(prefix="joidy-pwatch-")
        self.vault = Path(self._td.name)
        plugin_watcher._adapted_configs.clear()

    def tearDown(self) -> None:
        plugin_watcher._adapted_configs.clear()
        vault_watcher.shutdown_event.clear()
        self._td.cleanup()

    def test_is_relevant_change_filters_events(self) -> None:
        pdir = _make_plugin(
            self.vault,
            "obsidian-git",
            manifest={"id": "obsidian-git", "name": "Git", "version": "1.0"},
            data={"autoSaveInterval": 5},
        )
        plugins_dir = self.vault / ".obsidian" / "plugins"
        data_file = pdir / "data.json"
        mtimes = {data_file: data_file.stat().st_mtime}

        # Dir create/delete -> relevant
        assert plugin_watcher.is_relevant_change(plugins_dir, Change.added, str(plugins_dir / "new-plugin"), mtimes)
        assert plugin_watcher.is_relevant_change(plugins_dir, Change.deleted, str(plugins_dir / "old-plugin"), mtimes)
        # main.js -> ignored
        assert not plugin_watcher.is_relevant_change(plugins_dir, Change.modified, str(pdir / "main.js"), mtimes)
        # data.json unchanged mtime -> ignored; changed mtime -> relevant
        assert not plugin_watcher.is_relevant_change(plugins_dir, Change.modified, str(data_file), mtimes)
        assert plugin_watcher.is_relevant_change(
            plugins_dir, Change.modified, str(data_file), {data_file: mtimes[data_file] - 10.0}
        )
        # manifest.json -> relevant
        assert plugin_watcher.is_relevant_change(plugins_dir, Change.modified, str(pdir / "manifest.json"), mtimes)

    def test_scan_and_sync_posts_payload_and_caches_adapted_config(self) -> None:
        _make_plugin(
            self.vault,
            "obsidian-git",
            manifest={"id": "obsidian-git", "name": "Git", "version": "2.24.0"},
            data={"autoPullInterval": 3, "syncMethod": "rebase"},
        )

        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.raise_for_status = MagicMock()
        mock_client = AsyncMock()
        mock_client.post = AsyncMock(return_value=mock_resp)

        with patch.object(plugin_watcher.shared_auth, "get_auth_token", new=AsyncMock(return_value="svc-tok")):
            plugins, ok = asyncio.run(plugin_watcher.scan_and_sync(self.vault, mock_client))

        assert ok is True
        assert len(plugins) == 1
        mock_client.post.assert_awaited_once()
        _, kwargs = mock_client.post.call_args
        assert kwargs["json"]["prune"] is True
        assert kwargs["json"]["plugins"][0]["plugin_id"] == "obsidian-git"
        assert kwargs["headers"] == {"Authorization": "Bearer svc-tok"}

        adapted = plugin_watcher.get_adapted_config("obsidian-git")
        assert isinstance(adapted, ObsidianGitConfig)
        assert adapted.auto_pull_interval_min == 3
        assert adapted.sync_method == "rebase"

    def test_debounce_constant_is_500ms(self) -> None:
        assert plugin_watcher.PLUGIN_WATCH_DEBOUNCE_MS == 500

    def test_initial_sync_retries_until_api_accepts(self) -> None:
        _make_plugin(
            self.vault,
            "obsidian-git",
            manifest={"id": "obsidian-git", "name": "Git", "version": "2.24.0"},
        )
        plugins_dir = self.vault / ".obsidian" / "plugins"
        mock_client = AsyncMock()
        outcomes: list[tuple[list[DiscoveredPlugin], bool]] = [([], False), ([], True)]

        with (
            patch.object(plugin_watcher, "STARTUP_RETRY_INITIAL_SECONDS", 0.01),
            patch.object(plugin_watcher, "scan_and_sync", new=AsyncMock(side_effect=outcomes)) as mock_sync,
        ):
            asyncio.run(plugin_watcher._initial_sync_with_retry(self.vault, plugins_dir, mock_client))

        assert mock_sync.await_count == 2
