"""Tests for the vault git-sync watcher orchestration (#768).

GitService is mocked — its real-git coverage lives in test_git_service.py.
These tests pin the sync policy: disabled-is-a-no-op, startup clone vs pull
vs adopt, debounce gating, obsidian-git config overrides, conflict pause
and state reporting.
"""

import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

# Make worker sources importable from repo root during CI.
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from config import settings
from watchers import git_sync_watcher as gsw
from watchers import vault_watcher
from watchfiles import Change


def _reset_module_state():
    gsw._git = None
    gsw._link = None
    gsw._remote_name = "origin"
    gsw._pending_change_at = None
    gsw._obsidian_cfg_mtime = -1.0
    gsw._obsidian_cfg = {}
    gsw._state.update(
        {
            "enabled": False,
            "linked": False,
            "branch": None,
            "ahead": 0,
            "behind": 0,
            "dirty": False,
            "conflict_state": None,
            "last_commit_at": None,
            "last_push_at": None,
            "last_pull_at": None,
            "detail": "",
        }
    )


class TestObsidianGitConfig(unittest.TestCase):
    def setUp(self):
        _reset_module_state()
        self.tmp = Path(tempfile.mkdtemp(prefix="joidy-gsw-cfg-"))

    def tearDown(self):
        _reset_module_state()

    def _write_cfg(self, data: dict):
        d = self.tmp / ".obsidian" / "plugins" / "obsidian-git"
        d.mkdir(parents=True)
        (d / "data.json").write_text(json.dumps(data))

    def test_missing_data_json_returns_empty(self):
        assert gsw._load_obsidian_git_config(self.tmp) == {}

    def test_env_defaults_when_no_plugin(self):
        eff = gsw._effective_settings(self.tmp)
        assert eff["merge_strategy"] == settings.git_sync_merge_strategy
        assert eff["commit_interval"] == settings.git_sync_commit_interval
        assert eff["push_interval"] == settings.git_sync_push_interval
        assert eff["pull_on_startup"] == settings.git_sync_pull_on_startup

    def test_plugin_overrides_env(self):
        self._write_cfg(
            {
                "commitMessage": "backup {{date}}",
                "syncMethod": "rebase",
                "autoSaveInterval": 1,
                "autoPushInterval": 10,
                "autoPullInterval": 5,
                "pullUpdatesOnStartup": False,
            }
        )
        eff = gsw._effective_settings(self.tmp)
        assert eff["commit_message"] == "backup {{date}}"
        assert eff["merge_strategy"] == "rebase"
        assert eff["commit_interval"] == 60
        assert eff["push_interval"] == 600
        assert eff["pull_interval"] == 300
        assert eff["pull_on_startup"] is False

    def test_corrupt_data_json_falls_back(self):
        d = self.tmp / ".obsidian" / "plugins" / "obsidian-git"
        d.mkdir(parents=True)
        (d / "data.json").write_text("{nope")
        eff = gsw._effective_settings(self.tmp)
        assert eff["merge_strategy"] == settings.git_sync_merge_strategy

    def test_render_commit_message(self):
        msg = gsw._render_commit_message("vault backup: {{date}}")
        assert msg.startswith("vault backup: 20")
        assert gsw._render_commit_message("") == "vault sync"


class TestVaultChangeListener(unittest.TestCase):
    def setUp(self):
        _reset_module_state()
        gsw._wake = asyncio.Event()

    def tearDown(self):
        gsw._wake = None
        _reset_module_state()

    def test_change_marks_pending(self):
        gsw._on_vault_change("/vault/note.md", Change.modified)
        assert gsw._pending_change_at is not None
        assert gsw._wake.is_set()

    def test_git_dir_events_ignored(self):
        gsw._on_vault_change("/vault/.git/index", Change.modified)
        gsw._on_vault_change("/vault/.git/objects/ab/cdef", Change.added)
        assert gsw._pending_change_at is None


class TestWatcherDisabled(unittest.IsolatedAsyncioTestCase):
    async def test_disabled_exits_without_git_ops(self):
        _reset_module_state()
        with (
            patch.object(settings, "git_sync_enabled", False),
            patch.object(vault_watcher, "register_vault_event_listener") as reg,
        ):
            await gsw.watch_git_sync()
        reg.assert_not_called()
        assert gsw._state["enabled"] is False


class TestEnsureRepo(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        _reset_module_state()
        self.tmp = Path(tempfile.mkdtemp(prefix="joidy-gsw-repo-"))
        self.client = AsyncMock()

    def tearDown(self):
        _reset_module_state()

    def _git_mock(self, *, is_repo: bool):
        git = AsyncMock()
        git.is_repo = AsyncMock(return_value=is_repo)
        git.current_branch = AsyncMock(return_value="main")
        git.remote_default_branch = AsyncMock(return_value="main")
        git.resolve_remote = AsyncMock(return_value="origin")
        git.status = AsyncMock(
            return_value={"is_repo": True, "branch": "main", "ahead": 0, "behind": 0, "dirty": False, "conflict": False}
        )
        return git

    async def test_existing_repo_pulls_on_startup(self):
        git = self._git_mock(is_repo=True)
        link = {"repo_url": "https://github.com/o/r.git", "branch": "main", "token": None}
        with (
            patch.object(gsw, "GitService", return_value=git),
            patch.object(settings, "vault_path", str(self.tmp)),
            patch.object(settings, "git_sync_pull_on_startup", True),
        ):
            result = await gsw._ensure_repo(self.client, link)
        assert result is git
        git.pull.assert_awaited_once()
        assert gsw._state["last_pull_at"] is not None

    async def test_existing_repo_uses_resolved_joidy_origin(self):
        """#770 regression: a vault initialized with joidy-origin must keep
        syncing that remote instead of the unrelated origin."""
        git = self._git_mock(is_repo=True)
        git.resolve_remote = AsyncMock(return_value="joidy-origin")
        link = {"repo_url": "https://github.com/o/r.git", "branch": "main", "token": None}
        with (
            patch.object(gsw, "GitService", return_value=git),
            patch.object(settings, "vault_path", str(self.tmp)),
            patch.object(settings, "git_sync_pull_on_startup", True),
        ):
            await gsw._ensure_repo(self.client, link)
        git.resolve_remote.assert_awaited_once_with("https://github.com/o/r.git", "main")
        git.pull.assert_awaited_once_with(branch="main", strategy="merge", remote="joidy-origin")
        assert gsw._upstream_ref() == "joidy-origin/main"

    async def test_existing_repo_skips_pull_when_disabled(self):
        git = self._git_mock(is_repo=True)
        link = {"repo_url": "https://github.com/o/r.git", "branch": "main", "token": None}
        with (
            patch.object(gsw, "GitService", return_value=git),
            patch.object(settings, "vault_path", str(self.tmp)),
            patch.object(settings, "git_sync_pull_on_startup", False),
        ):
            await gsw._ensure_repo(self.client, link)
        git.pull.assert_not_awaited()

    async def test_empty_vault_clones(self):
        git = self._git_mock(is_repo=False)
        link = {"repo_url": "https://github.com/o/r.git", "branch": None, "token": "t"}
        with (
            patch.object(gsw, "GitService", return_value=git) as cls,
            patch.object(settings, "vault_path", str(self.tmp)),
        ):
            await gsw._ensure_repo(self.client, link)
        cls.assert_called_once_with(str(self.tmp), token="t")
        git.clone.assert_awaited_once_with("https://github.com/o/r.git", None)
        git.ensure_gitignore.assert_awaited_once()

    async def test_nonempty_vault_adopts(self):
        (self.tmp / "note.md").write_text("x")
        git = self._git_mock(is_repo=False)
        git.adopt_existing = AsyncMock(return_value="main")
        link = {"repo_url": "https://github.com/o/r.git", "branch": "main", "token": None}
        with (
            patch.object(gsw, "GitService", return_value=git),
            patch.object(settings, "vault_path", str(self.tmp)),
        ):
            await gsw._ensure_repo(self.client, link)
        git.adopt_existing.assert_awaited_once_with("https://github.com/o/r.git", "main")
        git.clone.assert_not_awaited()

    async def test_pull_conflict_sets_state(self):
        git = self._git_mock(is_repo=True)
        git.pull = AsyncMock(side_effect=gsw.GitError("CONFLICT", conflict=True))
        link = {"repo_url": "https://github.com/o/r.git", "branch": "main", "token": None}
        with (
            patch.object(gsw, "GitService", return_value=git),
            patch.object(settings, "vault_path", str(self.tmp)),
            patch.object(settings, "git_sync_pull_on_startup", True),
        ):
            await gsw._ensure_repo(self.client, link)
        assert gsw._state["conflict_state"] == "conflict"


class TestCommitPushOps(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        _reset_module_state()
        self.client = AsyncMock()
        self.eff = {
            "commit_message": "vault sync: {{date}}",
            "merge_strategy": "merge",
            "pull_on_startup": True,
            "commit_interval": 30,
            "push_interval": 300,
            "pull_interval": 0,
            "auto_push": False,
        }
        self.git = AsyncMock()
        self.git.has_conflicts = AsyncMock(return_value=False)
        self.git.status = AsyncMock(
            return_value={"is_repo": True, "branch": "main", "ahead": 0, "behind": 0, "dirty": False, "conflict": False}
        )

    def tearDown(self):
        _reset_module_state()

    async def test_commit_records_timestamp(self):
        self.git.commit = AsyncMock(return_value="abc1234")
        gsw._pending_change_at = 1.0
        ok = await gsw._do_commit(self.client, self.git, self.eff)
        assert ok
        assert gsw._state["last_commit_at"] is not None
        self.client.post.assert_awaited()  # state reported to API

    async def test_commit_skipped_when_clean(self):
        self.git.commit = AsyncMock(return_value=None)
        assert await gsw._do_commit(self.client, self.git, self.eff) is False
        assert gsw._state["last_commit_at"] is None

    async def test_commit_paused_while_conflicted(self):
        self.git.has_conflicts = AsyncMock(return_value=True)
        gsw._pending_change_at = 1.0
        assert await gsw._do_commit(self.client, self.git, self.eff) is False
        self.git.commit.assert_not_awaited()
        assert gsw._state["conflict_state"] == "conflict"
        assert gsw._pending_change_at is None

    async def test_push_records_timestamp(self):
        ok = await gsw._do_push(self.client, self.git)
        assert ok
        assert gsw._state["last_push_at"] is not None

    async def test_push_uses_resolved_remote_name(self):
        gsw._remote_name = "joidy-origin"
        gsw._state["branch"] = "main"
        ok = await gsw._do_push(self.client, self.git)
        assert ok
        self.git.push.assert_awaited_once_with(branch="main", remote="joidy-origin")

    async def test_push_failure_keeps_state(self):
        self.git.push = AsyncMock(side_effect=gsw.GitError("rejected"))
        assert await gsw._do_push(self.client, self.git) is False
        assert gsw._state["last_push_at"] is None
        assert "rejected" in gsw._state["detail"]

    async def test_manual_op_when_disabled(self):
        with patch.object(settings, "git_sync_enabled", False):
            res = await gsw._manual_op("push")
        assert res["ok"] is False
        assert "disabled" in res["detail"]

    async def test_manual_init_repo_records_selected_remote(self):
        """#770: the fallback remote returned by init must drive later syncs."""
        git = AsyncMock()
        git.init_vault_repo = AsyncMock(
            return_value={
                "ok": True,
                "remote": "joidy-origin",
                "branch": "main",
                "commitSha": "abc1234",
                "pushed": True,
                "detail": "initialized",
            }
        )
        with patch.object(gsw, "GitService", return_value=git), patch.object(settings, "vault_path", "/vault"):
            res = await gsw.manual_init_repo("https://github.com/o/r.git", branch="main", token="t")
        assert res["ok"] is True
        assert gsw._remote_name == "joidy-origin"
        assert gsw._upstream_ref() == "joidy-origin/main"


class TestStatusSnapshot(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        _reset_module_state()

    def tearDown(self):
        _reset_module_state()

    async def test_snapshot_not_repo(self):
        git = AsyncMock()
        git.is_repo = AsyncMock(return_value=False)
        with patch.object(gsw, "GitService", return_value=git), patch.object(settings, "vault_path", "/nonexistent"):
            snap = await gsw.status_snapshot()
        assert snap["linked"] is False
        git.status.assert_not_awaited()


class TestListenerRegistration(unittest.TestCase):
    def test_register_and_notify(self):
        seen = []
        vault_watcher.register_vault_event_listener(lambda p, c: seen.append((p, c)))
        try:
            vault_watcher._notify_vault_event_listeners("/vault/x.png", Change.added)
            vault_watcher._notify_vault_event_listeners("/vault/x.png", Change.modified)
        finally:
            vault_watcher._vault_event_listeners.clear()
        assert len(seen) == 2

    def test_listener_exception_swallowed(self):
        vault_watcher.register_vault_event_listener(MagicMock(side_effect=RuntimeError("boom")))
        ok = []
        vault_watcher.register_vault_event_listener(lambda p, c: ok.append(p))
        try:
            vault_watcher._notify_vault_event_listeners("/vault/x.md", Change.added)
        finally:
            vault_watcher._vault_event_listeners.clear()
        assert ok == ["/vault/x.md"]


class TestMetricsServerGitEndpoints(unittest.TestCase):
    """Auth + dispatch plumbing of the git control surface (#768)."""

    def test_secret_ok_when_unset(self):
        handler = MagicMock()
        handler.headers = {}
        import metrics_server

        with patch.object(metrics_server.settings, "internal_secret", ""):
            assert metrics_server._secret_ok(handler) is True

    def test_secret_rejected_and_accepted(self):
        import metrics_server

        handler = MagicMock()
        handler.headers = {"X-Internal-Secret": "wrong"}
        with patch.object(metrics_server.settings, "internal_secret", "s3cret"):
            assert metrics_server._secret_ok(handler) is False
            handler.headers = {"X-Internal-Secret": "s3cret"}
            assert metrics_server._secret_ok(handler) is True
