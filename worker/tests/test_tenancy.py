"""Per-user vault tenancy tests (#2595).

The single bind mount hosts every user's vault: the bootstrap owner keeps
the mount root and each other user owns ``{mount}/.users/{id}``. These
tests pin the worker-side mapping — vault_watcher's event→user attribution
(and its hidden-segment confinement) and git_sync_watcher's
vault_id→directory/runtime routing.
"""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

# Make worker sources importable from repo root during CI.
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from watchers import git_sync_watcher as gsw
from watchers import vault_watcher
from watchfiles import Change


class TestTenancyPathMapping(unittest.TestCase):
    def test_bootstrap_path_maps_to_user1(self):
        root = Path("/vault")
        tenancy = vault_watcher._tenancy_for_path(Path("/vault/notes/a.md"), root)
        assert tenancy == (1, Path("notes/a.md"))

    def test_users_root_maps_to_owner(self):
        root = Path("/vault")
        tenancy = vault_watcher._tenancy_for_path(Path("/vault/.users/2/notes/a.md"), root)
        assert tenancy == (2, Path("notes/a.md"))

    def test_malformed_users_segment_is_not_a_root(self):
        root = Path("/vault")
        assert vault_watcher._tenancy_for_path(Path("/vault/.users/foo/a.md"), root) is None
        assert vault_watcher._tenancy_for_path(Path("/vault/.users/0/a.md"), root) is None
        assert vault_watcher._tenancy_for_path(Path("/vault/.users/-1/a.md"), root) is None
        # A bare ``.users/{id}`` directory (no inner path) is not a file.
        assert vault_watcher._tenancy_for_path(Path("/vault/.users/2"), root) is None

    def test_user_id_for_path(self):
        with patch.object(vault_watcher.settings, "vault_path", "/vault"):
            assert vault_watcher._user_id_for_path("/vault/a.md") == 1
            assert vault_watcher._user_id_for_path("/vault/.users/7/a.md") == 7


class TestTenancyValidation(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_users_root_files_are_valid_events(self):
        inner = self.root / ".users" / "2" / "notes"
        inner.mkdir(parents=True)
        md = inner / "a.md"
        md.write_text("x")
        assert vault_watcher._is_valid_vault_path(str(md), Change.modified, self.root)

    def test_hidden_dirs_inside_user_root_still_rejected(self):
        trash = self.root / ".users" / "2" / ".trash"
        trash.mkdir(parents=True)
        md = trash / "b.md"
        md.write_text("x")
        assert not vault_watcher._is_valid_vault_path(str(md), Change.modified, self.root)

    def test_malformed_users_tree_rejected(self):
        bad = self.root / ".users" / "notanid"
        bad.mkdir(parents=True)
        md = bad / "a.md"
        md.write_text("x")
        assert not vault_watcher._is_valid_vault_path(str(md), Change.modified, self.root)


class TestTenancyHeaders(unittest.TestCase):
    def test_bootstrap_gets_no_header(self):
        headers = vault_watcher._tenancy_headers({"X-Request-ID": "c"}, 1)
        assert "X-User-Id" not in headers

    def test_member_gets_user_id_header(self):
        headers = vault_watcher._tenancy_headers({}, 2)
        assert headers[vault_watcher.INTERNAL_USER_ID_HEADER] == "2"


class TestGitSyncVaultDirMapping(unittest.TestCase):
    def test_default_maps_to_mount(self):
        with patch.object(gsw.settings, "vault_path", "/vault"):
            assert gsw._vault_dir_for_id("default") == Path("/vault")

    def test_user_vault_maps_to_users_subdir(self):
        with patch.object(gsw.settings, "vault_path", "/vault"):
            assert gsw._vault_dir_for_id("user:2") == Path("/vault/.users/2")
            assert gsw._vault_dir_for_id("user:42") == Path("/vault/.users/42")

    def test_malformed_vault_id_rejected(self):
        assert gsw._vault_dir_for_id("user:") is None
        assert gsw._vault_dir_for_id("user:0") is None
        assert gsw._vault_dir_for_id("user:-1") is None
        assert gsw._vault_dir_for_id("user:abc") is None
        assert gsw._vault_dir_for_id("../etc") is None
        assert gsw._vault_dir_for_id("") is None


class TestGitSyncEventRouting(unittest.TestCase):
    def setUp(self):
        gsw._runtimes.clear()
        gsw._pending_change_at = None

    def tearDown(self):
        gsw._runtimes.clear()
        gsw._pending_change_at = None

    def test_bootstrap_event_marks_default_runtime(self):
        with patch.object(gsw.settings, "vault_path", "/vault"):
            gsw._on_vault_change("/vault/note.md", Change.modified)
        assert gsw._pending_change_at is not None

    def test_users_event_marks_only_owning_runtime(self):
        rt2 = gsw._runtime_for_id("user:2")
        with patch.object(gsw.settings, "vault_path", "/vault"):
            gsw._on_vault_change("/vault/.users/2/note.md", Change.modified)
        assert rt2.pending_change_at is not None
        assert gsw._runtime().pending_change_at is None

    def test_users_event_without_runtime_is_ignored(self):
        """A ``.users/{id}`` tree with no discovered link has no runtime —
        its events must not dirty the bootstrap vault."""
        with patch.object(gsw.settings, "vault_path", "/vault"):
            gsw._on_vault_change("/vault/.users/9/note.md", Change.modified)
        assert gsw._runtime().pending_change_at is None

    def test_git_dirs_skipped_inside_users_root(self):
        rt2 = gsw._runtime_for_id("user:2")
        with patch.object(gsw.settings, "vault_path", "/vault"):
            gsw._on_vault_change("/vault/.users/2/.git/index", Change.modified)
        assert rt2.pending_change_at is None

    def test_module_globals_proxy_default_runtime(self):
        """Pre-#2595 module globals stay canonical: they read/write the
        ``default`` runtime's fields."""
        rt = gsw._runtime()
        gsw._remote_name = "joidy-origin"
        assert rt.remote_name == "joidy-origin"
        rt.remote_name = "origin"
        gsw._state["branch"] = "main"
        assert rt.state["branch"] == "main"
        rt.state["branch"] = None


class TestMetricsVaultIdValidation(unittest.TestCase):
    def test_valid_ids(self):
        import metrics_server

        assert metrics_server._valid_vault_id("default")
        assert metrics_server._valid_vault_id("user:2")
        assert metrics_server._valid_vault_id("user:123")

    def test_invalid_ids(self):
        import metrics_server

        for bad in ("", "user:", "user:0", "user:-1", "user:abc", "../x", "default ", " default", 1, None):
            assert not metrics_server._valid_vault_id(bad), bad


if __name__ == "__main__":
    unittest.main()
