"""Unit and integration tests for GitConditionEngine and automated triggers (#772)."""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

# Make worker sources importable from repo root during CI.
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from services.git_conditions import GitConditionEngine, default_conditions, resolve_conditions
from services.git_service import GitError, GitService
from watchers import git_sync_watcher as gsw


class TestResolveConditions(unittest.TestCase):
    def test_defaults(self):
        eff = resolve_conditions()
        assert eff["autoCommit"]["enabled"] is True
        assert eff["autoCommit"]["intervalMin"] == 15
        assert eff["autoCommit"]["onChanges"] == 5
        assert eff["autoPush"]["enabled"] is True
        assert eff["autoPush"]["intervalMin"] == 60
        assert eff["autoPull"]["onStartup"] is True
        assert eff["autoPull"]["beforePush"] is True
        assert eff["commitMessage"] == "vault sync: {{date}}"

    def test_obsidian_git_overrides_defaults(self):
        plugin = {
            "autoSaveInterval": 5,
            "autoPushInterval": 20,
            "autoPullInterval": 10,
            "autoPush": True,
            "pullUpdatesOnStartup": False,
            "pullBeforePush": False,
            "commitMessage": "obsidian: {{date}}",
            "syncMethod": "rebase",
        }
        eff = resolve_conditions(obsidian_cfg=plugin)
        assert eff["autoCommit"]["intervalMin"] == 5
        assert eff["autoPush"]["intervalMin"] == 20
        assert eff["autoPull"]["intervalMin"] == 10
        assert eff["autoPush"]["onCommit"] is True
        assert eff["autoPull"]["onStartup"] is False
        assert eff["autoPull"]["beforePush"] is False
        assert eff["commitMessage"] == "obsidian: {{date}}"
        assert eff["mergeStrategy"] == "rebase"

    def test_explicit_user_values_beat_obsidian_git(self):
        stored = {
            "autoCommit": {"enabled": True, "intervalMin": 12},
            "autoPush": {"enabled": True, "intervalMin": 30},
            "commitMessage": "my msg: {{date}}",
        }
        plugin = {
            "autoSaveInterval": 5,
            "autoPushInterval": 20,
            "autoPullInterval": 10,
            "commitMessage": "obsidian: {{date}}",
        }
        eff = resolve_conditions(
            stored=stored,
            explicit_fields=["autoCommit.intervalMin", "commitMessage"],
            obsidian_cfg=plugin,
        )
        # Explicit user values beat plugin config.
        assert eff["autoCommit"]["intervalMin"] == 12
        assert eff["commitMessage"] == "my msg: {{date}}"
        # Non-explicit fields still accept obsidian-git override.
        assert eff["autoPush"]["intervalMin"] == 20
        assert eff["autoPull"]["intervalMin"] == 10

    def test_ignore_obsidian_git_env_and_stored_flag(self):
        plugin = {"autoSaveInterval": 2, "autoPushInterval": 3, "commitMessage": "plugin"}
        eff_env = resolve_conditions(obsidian_cfg=plugin, ignore_obsidian_env=True)
        assert eff_env["autoCommit"]["intervalMin"] == 15
        assert eff_env["autoPush"]["intervalMin"] == 60
        assert eff_env["commitMessage"] == "vault sync: {{date}}"

        eff_flag = resolve_conditions(stored={"ignoreObsidianGitConfig": True}, obsidian_cfg=plugin)
        assert eff_flag["autoCommit"]["intervalMin"] == 15
        assert eff_flag["commitMessage"] == "vault sync: {{date}}"

    def test_env_defaults_respected_and_not_clobbered_by_partial_save(self):
        # Partial API save: user only explicitly edited commitMessage; stored
        # dict still carries API defaults like autoPull.onStartup=True.
        stored = default_conditions()
        stored["commitMessage"] = "custom: {{date}}"
        eff = resolve_conditions(
            stored=stored,
            explicit_fields=["commitMessage"],
            commit_interval_sec_default=120,
            push_interval_sec_default=300,
            pull_interval_sec_default=180,
            auto_push_default=True,
            pull_on_startup_default=False,
        )
        assert eff["commitMessage"] == "custom: {{date}}"
        assert eff["autoCommit"]["intervalMin"] == 2
        assert eff["autoPush"]["intervalMin"] == 5
        assert eff["autoPush"]["onCommit"] is True
        assert eff["autoPull"]["intervalMin"] == 3
        assert eff["autoPull"]["onStartup"] is False


class TestGitConditionEngine(unittest.TestCase):
    def _make_engine(self, **overrides):
        cond = default_conditions()
        for k, v in overrides.items():
            if isinstance(v, dict) and k in cond and isinstance(cond[k], dict):
                cond[k].update(v)
            else:
                cond[k] = v
        return GitConditionEngine(
            conditions=cond,
            settle_debounce_sec=5.0,
            retry_delay_sec=60.0,
            now_fn=lambda: 1000.0,
        )

    def test_commit_on_n_changes(self):
        eng = self._make_engine(autoCommit={"onChanges": 3, "intervalMin": 15})
        eng.record_file_change("/vault/a.md", now=1001.0)
        eng.record_file_change("/vault/b.md", now=1002.0)
        assert "commit" not in eng.evaluate(now=1003.0)
        # Duplicate path does not inflate unique file count.
        eng.record_file_change("/vault/a.md", now=1003.0)
        assert "commit" not in eng.evaluate(now=1004.0)
        # 3rd unique file crosses threshold immediately.
        eng.record_file_change("/vault/c.md", now=1005.0)
        assert eng.evaluate(now=1005.0) == ["commit"]

    def test_commit_on_interval_respects_settle_debounce(self):
        eng = self._make_engine(autoCommit={"intervalMin": 1, "onChanges": 10})
        eng.record_file_change("/vault/a.md", now=1058.0)
        # 60s elapsed since last_commit_at (1000), but only 2s since last change (< 5s settle).
        assert "commit" not in eng.evaluate(now=1060.0)
        assert "commit" in eng.evaluate(now=1063.0)

    def test_commit_on_save_debounced(self):
        eng = self._make_engine(autoCommit={"onSave": True, "intervalMin": None, "onChanges": None})
        eng.record_file_change("/vault/a.md", now=1001.0)
        assert "commit" not in eng.evaluate(now=1004.0)
        assert eng.evaluate(now=1006.0) == ["commit"]

    def test_commit_on_idle(self):
        eng = self._make_engine(autoCommit={"onIdleSec": 30, "intervalMin": None, "onChanges": None})
        eng.record_file_change("/vault/a.md", now=1010.0)
        assert "commit" not in eng.evaluate(now=1035.0)
        assert eng.evaluate(now=1040.0) == ["commit"]

    def test_disabled_auto_commit_and_push_never_trigger(self):
        eng = self._make_engine(autoCommit={"enabled": False}, autoPush={"enabled": False})
        for i in range(10):
            eng.record_file_change(f"/vault/{i}.md", now=1001.0)
        assert eng.evaluate(now=99999.0) == []

    def test_push_triggers_interval_on_commit_and_on_n_commits(self):
        # Interval
        eng = self._make_engine(autoPush={"intervalMin": 10, "onCommit": False, "onCommits": None})
        assert "push" not in eng.evaluate(now=1500.0)
        assert "push" in eng.evaluate(now=1600.0)

        # On commit
        eng2 = self._make_engine(autoPush={"intervalMin": None, "onCommit": True})
        assert "push" not in eng2.evaluate(now=1010.0)
        eng2.mark_succeeded("commit", now=1010.0, committed=True)
        assert "push" in eng2.evaluate(now=1010.0)

        # On N commits
        eng3 = self._make_engine(autoPush={"intervalMin": None, "onCommit": False, "onCommits": 2})
        eng3.mark_succeeded("commit", now=1010.0, committed=True)
        assert "push" not in eng3.evaluate(now=1010.0)
        eng3.mark_succeeded("commit", now=1020.0, committed=True)
        assert "push" in eng3.evaluate(now=1020.0)

    def test_pull_interval_trigger(self):
        eng = self._make_engine(autoPull={"enabled": True, "intervalMin": 5})
        assert "pull" not in eng.evaluate(now=1200.0)
        assert "pull" in eng.evaluate(now=1300.0)

    def test_independent_counter_resets(self):
        eng = self._make_engine()
        eng.record_file_change("/vault/a.md", now=1010.0)
        eng.mark_succeeded("commit", now=1100.0, committed=True)
        assert eng.last_commit_at == 1100.0
        assert eng.last_push_at == 1000.0  # untouched by commit
        assert eng.pending_changes_count == 0
        assert eng.pending_commits_count == 1

        eng.record_file_change("/vault/b.md", now=1150.0)
        eng.mark_succeeded("push", now=1200.0)
        assert eng.last_push_at == 1200.0
        assert eng.last_commit_at == 1100.0  # untouched by push
        assert eng.pending_commits_count == 0
        assert eng.pending_changes_count == 1  # untouched by push

    def test_retry_once_in_60s_then_surfaces(self):
        eng = self._make_engine(autoCommit={"onSave": True})
        eng.record_file_change("/vault/a.md", now=1001.0)
        assert eng.mark_started("commit") is True
        # First failure schedules retry in 60s and does NOT surface yet.
        assert eng.mark_failed("commit", now=1010.0) is False
        assert "commit" not in eng.evaluate(now=1069.0)
        assert "commit" in eng.evaluate(now=1070.0)

        # Retry runs and fails again -> surfaces now and waits for a new trigger!
        assert eng.mark_started("commit") is True
        assert eng.mark_failed("commit", now=1071.0) is True
        assert "commit" not in eng.evaluate(now=1072.0)

    def test_failed_threshold_push_does_not_loop_on_same_ahead_count(self):
        eng = self._make_engine(autoPush={"enabled": True, "intervalMin": None, "onCommit": False, "onCommits": 2})
        assert "push" in eng.evaluate(now=1010.0, commits_ahead=2)
        assert eng.mark_started("push") is True
        assert eng.mark_failed("push", now=1010.0) is False
        assert "push" in eng.evaluate(now=1070.0, commits_ahead=2)
        assert eng.mark_started("push") is True
        assert eng.mark_failed("push", now=1071.0) is True
        # Same ahead count must not immediately restart another push cycle.
        assert "push" not in eng.evaluate(now=1072.0, commits_ahead=2)
        # New commits reaching the threshold again re-trigger push.
        assert "push" in eng.evaluate(now=1073.0, commits_ahead=4)

    def test_conflict_open_pauses_periodic_pulls(self):
        eng = self._make_engine(autoPull={"enabled": True, "intervalMin": 5})
        assert "pull" in eng.evaluate(now=1000.0 + 301.0, conflict_open=False)
        assert "pull" not in eng.evaluate(now=1000.0 + 301.0, conflict_open=True)

    def test_commit_completion_preserves_files_saved_during_commit(self):
        eng = self._make_engine(autoCommit={"onSave": True})
        eng.record_file_change("/vault/a.md", now=1001.0)
        assert eng.mark_started("commit", now=1010.0) is True
        # New edit arrives while commit is in-flight.
        eng.record_file_change("/vault/b.md", now=1011.0)
        eng.mark_succeeded("commit", now=1012.0, committed=True)
        assert eng.changed_files == {"/vault/b.md"}
        assert eng.last_change_at == 1011.0
        assert "commit" in eng.evaluate(now=1016.0)

    def test_simultaneous_triggers_dedupe_and_inflight_guard(self):
        eng = self._make_engine(autoCommit={"onSave": True, "onChanges": 1, "intervalMin": 1})
        eng.record_file_change("/vault/a.md", now=1001.0)
        ops = eng.evaluate(now=2000.0)
        assert ops.count("commit") == 1
        assert eng.mark_started("commit") is True
        # Second start while in-flight is rejected and evaluate skips it.
        assert eng.mark_started("commit") is False
        assert "commit" not in eng.evaluate(now=2001.0)

    def test_next_schedule_preview(self):
        eng = self._make_engine(autoCommit={"intervalMin": 5}, autoPush={"intervalMin": 30})
        sched = eng.next_schedule(now=1120.0)
        assert sched["next_commit_in_sec"] == 180
        assert sched["next_push_in_sec"] == 1680


class TestPullBeforePushAndIntegration(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="joidy-cond-int-"))
        gsw._state.update(
            {
                "enabled": True,
                "linked": True,
                "branch": "main",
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

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    async def test_pull_before_push_conflict_blocks_push(self):
        client = AsyncMock()
        git = AsyncMock()
        git.has_conflicts = AsyncMock(return_value=False)
        git.status = AsyncMock(
            return_value={"is_repo": True, "branch": "main", "ahead": 1, "behind": 1, "dirty": False, "conflict": False}
        )
        git.pull = AsyncMock(side_effect=GitError("CONFLICT in note.md", conflict=True))
        git.push = AsyncMock()

        cond = default_conditions()
        cond["autoPush"]["intervalMin"] = 1
        cond["autoPull"]["beforePush"] = True
        engine = GitConditionEngine(conditions=cond, now_fn=lambda: 1000.0)
        eff = {
            "commit_message": "vault sync: {{date}}",
            "merge_strategy": "merge",
            "pull_before_push": True,
            "conditions": cond,
        }

        await gsw._run_engine_tick(client, git, engine, eff, now=1061.0)
        git.pull.assert_awaited_once()
        git.push.assert_not_awaited()
        assert gsw._state["conflict_state"] == "conflict"
        # Conflict was immediately reported to the API (which broadcasts WS notifications).
        client.post.assert_awaited()

    async def test_integration_interval_triggers_real_commit_and_push(self):
        """Integration test: configure intervals -> file change -> real git commit + push to bare remote."""
        remote = self.tmp / "remote.git"
        vault = self.tmp / "vault"
        subprocess.run(["git", "init", "--bare", "-b", "main", str(remote)], check=True, capture_output=True)
        subprocess.run(["git", "clone", str(remote), str(vault)], check=True, capture_output=True)
        # Seed an initial commit on main so origin/main exists.
        (vault / "README.md").write_text("# Vault\n")
        subprocess.run(
            ["git", "-C", str(vault), "-c", "user.name=test", "-c", "user.email=test@local", "add", "."],
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["git", "-C", str(vault), "-c", "user.name=test", "-c", "user.email=test@local", "commit", "-m", "init"],
            check=True,
            capture_output=True,
        )
        subprocess.run(["git", "-C", str(vault), "push", "-u", "origin", "main"], check=True, capture_output=True)

        # Create a new note and configure 1-minute commit + push intervals.
        note = vault / "note.md"
        note.write_text("hello from condition engine\n")
        cond = default_conditions()
        cond["autoCommit"]["intervalMin"] = 1
        cond["autoCommit"]["onChanges"] = 10
        cond["autoPush"]["intervalMin"] = 1
        cond["autoPull"]["beforePush"] = True

        engine = GitConditionEngine(conditions=cond, settle_debounce_sec=1.0, now_fn=lambda: 1000.0)
        engine.record_file_change(str(note), now=1001.0)

        client = AsyncMock()
        git = GitService(str(vault))
        eff = {
            "commit_message": "auto: {{numFiles}} file(s)",
            "merge_strategy": "merge",
            "pull_before_push": True,
            "conditions": cond,
        }

        with patch.object(gsw.settings, "vault_path", str(vault)):
            await gsw._run_engine_tick(client, git, engine, eff, now=1065.0)

        # Verify the commit reached the bare remote.
        log = subprocess.run(
            ["git", "--git-dir", str(remote), "log", "--oneline", "main"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout
        assert "auto: 1 file(s)" in log
        assert gsw._state["last_commit_at"] is not None
        assert gsw._state["last_push_at"] is not None
