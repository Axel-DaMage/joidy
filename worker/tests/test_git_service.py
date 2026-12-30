"""Unit + integration tests for GitService (#768).

Uses the real ``git`` CLI against temp dirs — no GitHub access needed: the
remote is a local bare repository. Covers clone/init/adopt/commit/push/pull,
conflict detection, credential redaction, and .gitignore honoring.
"""

import asyncio
import contextlib
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import patch

# Make worker sources importable from repo root during CI.
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from config import settings
from services.git_service import (
    DEFAULT_GITIGNORE,
    GitError,
    GitService,
    _authed_url,
    _remote_identity,
    assert_remote_allowed,
    redact,
    remote_url_host,
    ssh_to_https,
)

GIT = shutil.which("git") or "git"


def _git(*args: str, cwd: Path) -> str:
    out = subprocess.run(  # noqa: S603 — test helper running fixed git argv
        [GIT, *args], cwd=str(cwd), capture_output=True, text=True, check=True
    )
    return str(out.stdout.strip())


def _commit_file(repo: Path, name: str, content: str, message: str = "c") -> str:
    (repo / name).write_text(content)
    _git("add", "-A", cwd=repo)
    _git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-m", message, cwd=repo)
    return _git("rev-parse", "HEAD", cwd=repo)


@unittest.skipUnless(GIT, "git binary not available")
class TestHelpers(unittest.TestCase):
    def test_authed_url_injects_token(self):
        url = _authed_url("https://github.com/o/r.git", "tok123")
        assert url == "https://x-access-token:tok123@github.com/o/r.git"

    def test_authed_url_no_token_passthrough(self):
        assert _authed_url("https://github.com/o/r.git", None) == "https://github.com/o/r.git"

    def test_authed_url_ssh_untouched(self):
        assert _authed_url("git@github.com:o/r.git", "tok") == "git@github.com:o/r.git"

    def test_ssh_to_https(self):
        assert ssh_to_https("git@github.com:owner/repo.git") == "https://github.com/owner/repo.git"
        assert ssh_to_https("https://github.com/o/r") == "https://github.com/o/r"

    def test_redact_strips_credentials(self):
        assert "secret" not in redact("fatal: https://x-access-token:secret@github.com/o/r failed")
        assert "***@" in redact("https://user:pw@host/x")

    def test_remote_identity_normalizes_equivalent_urls(self):
        """#770 regression: matching a vault remote must ignore transport
        spelling differences that still identify the same repository."""
        target = _remote_identity("https://github.com/Owner/Repo.git")
        for equivalent in (
            "https://x-access-token:secret@github.com/Owner/Repo.git",
            "https://github.com/Owner/Repo",
            "https://github.com/Owner/Repo.git/",
            "git@github.com:Owner/Repo.git",
            "ssh://git@github.com/Owner/Repo.git",
            "https://GITHUB.COM/Owner/Repo.git",
        ):
            assert _remote_identity(equivalent) == target, equivalent
        assert _remote_identity("https://github.com/Owner/Other.git") != target
        assert _remote_identity("https://github.com/owner/repo.git") == target
        assert _remote_identity("https://git.internal/team/Vault.git") != _remote_identity(
            "https://git.internal/team/vault.git"
        )


@unittest.skipUnless(GIT, "git binary not available")
class TestRemoteHostAllowlist(unittest.TestCase):
    """#768 security: the worker must never open a network connection — and
    therefore never send GITHUB_TOKEN — to a host outside
    ``GIT_SYNC_ALLOWED_HOSTS`` (default ``github.com``)."""

    def test_remote_url_host_parsing(self):
        assert remote_url_host("https://github.com/o/r.git") == "github.com"
        assert remote_url_host("https://x-access-token:t@EVIL.com/o/r.git") == "evil.com"
        assert remote_url_host("git@gitlab.com:o/r.git") == "gitlab.com"
        assert remote_url_host("ssh://git@git.example.com/o/r.git") == "git.example.com"
        # Local transports have no host — no network, no credential exposure.
        assert remote_url_host("/tmp/repo.git") is None
        assert remote_url_host("file:///tmp/repo.git") is None
        assert remote_url_host("relative/path/repo.git") is None

    def test_scp_style_host_edge_cases(self):
        # Multi-'@' inputs resolve like the original regex did: the host is
        # whatever follows the LAST '@' that still terminates at ':'.
        assert remote_url_host("a@b@c:d") == "c"
        assert remote_url_host("a@b:c@d") == "b"
        # No ':' after the host candidate → not scp-style.
        assert remote_url_host("git@github.com") is None
        assert remote_url_host("a@b@c") is None
        # Adversarial input for the old regex (#2254): many '@' repetitions
        # with no ':' must return promptly, not backtrack polynomially.
        assert remote_url_host("!@" * 5000) is None
        # Same walk stays linear when a ':' does terminate the host.
        assert remote_url_host("a" + "@b" * 5000 + ":c") == "b"

    def test_assert_remote_allowed_default_allowlist(self):
        # github.com and its subdomains pass.
        assert_remote_allowed("https://github.com/o/r.git")
        assert_remote_allowed("git@github.com:o/r.git")
        assert_remote_allowed("https://api.github.com/o/r")
        # Local paths pass (no network I/O).
        assert_remote_allowed("/tmp/repo.git")
        for bad in (
            "https://evil.example.com/o/r.git",
            "https://github.com.evil.example/o/r.git",  # suffix spoof
            "https://evilgithub.com/o/r.git",
            "https://user@evil.example.com/o/r.git",  # userinfo spoof
            "git@evil.example.com:o/r.git",
            "ssh://git@evil.example.com/o/r.git",
        ):
            with self.assertRaises(GitError, msg=bad):
                assert_remote_allowed(bad)

    def test_assert_remote_allowed_custom_allowlist(self):
        assert_remote_allowed("https://git.example.com/o/r.git", ("git.example.com",))
        assert_remote_allowed("https://sub.git.example.com/o/r.git", ("git.example.com",))
        with self.assertRaises(GitError):
            assert_remote_allowed("https://github.com/o/r.git", ("git.example.com",))

    def test_allowed_hosts_from_settings(self):
        with patch.object(settings, "git_sync_allowed_hosts", "git.example.com"):
            assert_remote_allowed("https://git.example.com/o/r.git")
            with self.assertRaises(GitError):
                assert_remote_allowed("https://github.com/o/r.git")


@unittest.skipUnless(GIT, "git binary not available")
class TestRemoteHostEnforcement(unittest.IsolatedAsyncioTestCase):
    """Allowlist is enforced before every network op — not only at link time
    (#768 review): a repo whose ``origin`` was pointed at an attacker host
    must fail before clone/fetch/pull/push touches the network."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="joidy-git-sec-"))
        self.vault = self.tmp / "vault"
        self.vault.mkdir()
        self.git = GitService(self.vault)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    async def test_clone_rejects_non_allowlisted_host(self):
        with self.assertRaises(GitError) as ctx:
            await self.git.clone("https://evil.example.com/o/r.git")
        assert "GIT_SYNC_ALLOWED_HOSTS" in ctx.exception.detail
        assert await self.git.is_repo() is False

    async def test_adopt_rejects_non_allowlisted_host(self):
        (self.vault / "note.md").write_text("local")
        with self.assertRaises(GitError) as ctx:
            await self.git.adopt_existing("https://evil.example.com/o/r.git", "main")
        assert "GIT_SYNC_ALLOWED_HOSTS" in ctx.exception.detail

    async def test_pull_rejects_tampered_origin(self):
        """Pre-existing repo whose origin was repointed to an attacker host:
        pull validates the resolved remote URL, not just the stored link."""
        await self.git.init()
        await self.git.add_remote("https://evil.example.com/o/r.git")
        with self.assertRaises(GitError) as ctx:
            await self.git.pull(branch="main")
        assert "GIT_SYNC_ALLOWED_HOSTS" in ctx.exception.detail

    async def test_push_rejects_tampered_origin(self):
        await self.git.init()
        await self.git.add_remote("https://evil.example.com/o/r.git")
        with self.assertRaises(GitError) as ctx:
            await self.git.push(branch="main")
        assert "GIT_SYNC_ALLOWED_HOSTS" in ctx.exception.detail

    async def test_clone_rejects_github_com_suffix_spoof(self):
        with self.assertRaises(GitError):
            await self.git.clone("https://github.com.evil.example/o/r.git")


@unittest.skipUnless(GIT, "git binary not available")
class TestGitService(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="joidy-git-test-"))
        self.vault = self.tmp / "vault"
        self.vault.mkdir()
        self.git = GitService(self.vault)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    async def test_is_repo_false_on_plain_dir(self):
        assert await self.git.is_repo() is False

    async def test_init_and_is_repo(self):
        await self.git.init()
        assert await self.git.is_repo() is True

    async def test_add_remote_and_repoint(self):
        await self.git.init()
        await self.git.add_remote("https://github.com/o/r.git")
        await self.git.add_remote("https://github.com/o/other.git")
        url = _git("remote", "get-url", "origin", cwd=self.vault)
        assert url == "https://github.com/o/other.git"

    async def test_commit_returns_none_when_clean(self):
        await self.git.init()
        assert await self.git.commit("msg") is None

    async def test_commit_creates_commit_and_respects_gitignore(self):
        await self.git.init()
        await self.git.ensure_gitignore()
        (self.vault / "note.md").write_text("hello")
        (self.vault / ".obsidian").mkdir()
        (self.vault / ".obsidian" / "workspace.json").write_text("{}")
        sha = await self.git.commit("first")
        assert sha
        tracked = _git("ls-files", cwd=self.vault)
        assert "note.md" in tracked
        assert ".gitignore" in tracked
        assert ".obsidian/workspace.json" not in tracked
        st = await self.git.status()
        assert st["dirty"] is False and st["is_repo"] is True
        # Sync commits carry the deterministic bot identity (#768 review):
        # they must never depend on a host gitconfig existing.
        assert _git("log", "-1", "--format=%an <%ae>", cwd=self.vault) == "joidy-bot <bot@joidy.local>"

    async def test_commit_uses_configured_identity(self):
        await self.git.init()
        (self.vault / "n.md").write_text("x")
        with (
            patch.object(settings, "git_sync_author_name", "custom-bot"),
            patch.object(settings, "git_sync_author_email", "custom@example.com"),
        ):
            await self.git.commit("m")
        assert _git("log", "-1", "--format=%an <%ae>", cwd=self.vault) == "custom-bot <custom@example.com>"

    async def test_ensure_gitignore_keeps_existing(self):
        await self.git.init()
        (self.vault / ".gitignore").write_text("custom\n")
        assert await self.git.ensure_gitignore() is False
        assert (self.vault / ".gitignore").read_text() == "custom\n"

    async def test_ensure_gitignore_writes_defaults(self):
        await self.git.init()
        assert await self.git.ensure_gitignore() is True
        assert (self.vault / ".gitignore").read_text() == DEFAULT_GITIGNORE


@unittest.skipUnless(GIT, "git binary not available")
class TestClonePushPullCycle(unittest.IsolatedAsyncioTestCase):
    """Integration test: clone → modify → commit → push → pull (#768 AC)."""

    def setUp(self):
        self.tmp: Path = Path(tempfile.mkdtemp(prefix="joidy-git-cycle-"))
        self.remote = self.tmp / "remote.git"
        self.remote.mkdir()
        _git("init", "--bare", cwd=self.remote)
        self.vault = self.tmp / "vault"
        self.vault.mkdir()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _seed_remote(self) -> Path:
        """Create an initial commit on the bare remote via a scratch clone."""
        scratch = self.tmp / "scratch"
        _git("clone", str(self.remote), str(scratch), cwd=self.tmp)
        _commit_file(scratch, "seed.md", "seed")
        _git("push", "origin", "HEAD:main", cwd=scratch)
        _git("symbolic-ref", "HEAD", "refs/heads/main", cwd=self.remote)
        return Path(scratch)

    def _remote_commit(self, name: str, content: str) -> None:
        """Land a new commit on the remote from a fresh clone (avoids
        non-fast-forward pushes from the stale seed clone)."""
        other = self.tmp / "other"
        if other.exists():
            shutil.rmtree(other)
        _git("clone", "-b", "main", str(self.remote), str(other), cwd=self.tmp)
        _commit_file(other, name, content)
        _git("push", "origin", "HEAD:main", cwd=other)

    async def test_clone_commit_push_pull_cycle(self):
        self._seed_remote()
        git = GitService(self.vault)
        # clone
        await git.clone(str(self.remote), "main")
        assert await git.is_repo() is True
        st = await git.status()
        assert st["branch"] == "main"
        # origin URL persisted WITHOUT embedded credentials.
        assert _git("remote", "get-url", "origin", cwd=self.vault) == str(self.remote)
        # modify + commit
        (self.vault / "note.md").write_text("v1")
        sha = await git.commit("add note")
        assert sha
        st = await git.status()
        assert st["ahead"] == 1
        # push
        await git.push()
        st = await git.status()
        assert st["ahead"] == 0
        assert _git("rev-parse", "main", cwd=self.remote) == sha
        # remote change → pull
        self._remote_commit("remote.md", "from remote")
        await git.pull(branch="main")
        st = await git.status()
        assert st["behind"] == 0
        assert (self.vault / "remote.md").read_text() == "from remote"

    async def test_clone_rejects_nonempty_dir(self):
        self._seed_remote()
        (self.vault / "keep.md").write_text("local")
        git = GitService(self.vault)
        with self.assertRaises(GitError):
            await git.clone(str(self.remote), "main")

    async def test_adopt_existing_preserves_local_files(self):
        self._seed_remote()
        (self.vault / "local.md").write_text("mine")
        git = GitService(self.vault)
        branch = await git.adopt_existing(str(self.remote), "main")
        assert branch == "main"
        assert await git.is_repo() is True
        assert (self.vault / "local.md").read_text() == "mine"  # not clobbered
        st = await git.status()
        assert st["dirty"] is True  # local file shows as untracked change
        # The remote seed commit is in history and its files are checked out
        # without clobbering existing local files (e.g. pre-link .gitignore).
        assert "seed.md" in _git("ls-tree", "--name-only", "HEAD", cwd=self.vault)
        assert (self.vault / "seed.md").read_text() == "seed"

    async def test_adopt_existing_with_only_gitignore_checks_out_remote_notes(self):
        self._seed_remote()
        (self.vault / ".gitignore").write_text(".obsidian/\n", encoding="utf-8")
        git = GitService(self.vault)
        await git.adopt_existing(str(self.remote), "main")
        assert (self.vault / "seed.md").read_text() == "seed"
        assert (self.vault / ".gitignore").read_text(encoding="utf-8") == ".obsidian/\n"
        # Remote seed.md must NOT show as deleted in git status.
        porcelain = _git("status", "--porcelain", cwd=self.vault)
        assert "D seed.md" not in porcelain

    async def test_pull_conflict_detected(self):
        self._seed_remote()
        git = GitService(self.vault)
        await git.clone(str(self.remote), "main")
        # Divergent local commit on seed.md
        _commit_file(self.vault, "seed.md", "local version")
        self._remote_commit("seed.md", "remote version")
        with self.assertRaises(GitError) as ctx:
            await git.pull(branch="main")
        assert ctx.exception.conflict is True
        assert await git.has_conflicts() is True
        # Resolve: abort the merge to restore a clean tree.
        _git("merge", "--abort", cwd=self.vault)
        assert await git.has_conflicts() is False

    async def test_pull_rebase_strategy(self):
        self._seed_remote()
        git = GitService(self.vault)
        await git.clone(str(self.remote), "main")
        _commit_file(self.vault, "local-only.md", "local")
        self._remote_commit("remote-only.md", "remote")
        await git.pull(branch="main", strategy="rebase")
        assert (self.vault / "remote-only.md").exists()
        assert await git.has_conflicts() is False
        # Rebase rewrites the local commit — its committer must be the bot
        # identity, not a missing host gitconfig (empty-ident CI failure).
        assert _git("log", "-1", "--format=%cn <%ce>", cwd=self.vault) == "joidy-bot <bot@joidy.local>"

    async def test_pull_merge_creates_commit_with_bot_identity(self):
        """Merge-strategy pull creates a merge commit — it must carry the
        configured bot identity instead of dying on 'empty ident name'."""
        self._seed_remote()
        git = GitService(self.vault)
        await git.clone(str(self.remote), "main")
        _commit_file(self.vault, "local-only.md", "local")
        self._remote_commit("remote-only.md", "remote")
        await git.pull(branch="main", strategy="merge")
        assert (self.vault / "remote-only.md").exists()
        assert await git.has_conflicts() is False
        assert _git("log", "-1", "--format=%an <%ae>", cwd=self.vault) == "joidy-bot <bot@joidy.local>"

    async def test_init_vault_repo_fresh_vault_and_push(self):
        """#770: init_vault_repo initializes git, creates .gitignore, commits, and pushes."""
        (self.vault / "welcome.md").write_text("# Hello vault\n")
        git = GitService(self.vault)
        res = await git.init_vault_repo(
            str(self.remote),
            branch="main",
            commit_message="Initial commit from Joidy",
            auto_push=True,
        )
        assert res["ok"] is True
        assert res["branch"] == "main"
        assert res["commitSha"]
        assert res["pushed"] is True
        assert res["remote"] == "origin"
        assert res["gitignoreCreated"] is True
        assert res["failedStep"] is None

        gi = (self.vault / ".gitignore").read_text(encoding="utf-8")
        for expected in (
            ".obsidian/workspace.json",
            ".obsidian/workspace-mobile.json",
            ".obsidian/cache",
            ".trash/",
            "_joidy/",
        ):
            assert expected in gi, f"missing {expected} in .gitignore"

        assert _git("log", "-1", "--format=%s", cwd=self.vault) == "Initial commit from Joidy"
        assert _git("rev-parse", "refs/heads/main", cwd=self.remote) == res["commitSha"]

    async def test_init_vault_repo_preserves_existing_gitignore(self):
        """#770: an existing .gitignore must never be overwritten."""
        (self.vault / ".gitignore").write_text("custom-ignore/\n", encoding="utf-8")
        (self.vault / "note.md").write_text("content\n")
        git = GitService(self.vault)
        res = await git.init_vault_repo(str(self.remote), branch="main", auto_push=True)
        assert res["ok"] is True
        assert res["gitignoreCreated"] is False
        assert (self.vault / ".gitignore").read_text(encoding="utf-8") == "custom-ignore/\n"

    async def test_init_vault_repo_auto_push_false(self):
        """#770: auto_push=False creates local commit and skips only the push."""
        (self.vault / "draft.md").write_text("draft\n")
        git = GitService(self.vault)
        res = await git.init_vault_repo(str(self.remote), branch="main", auto_push=False)
        assert res["ok"] is True
        assert res["commitSha"]
        assert res["pushed"] is False
        assert _git("branch", "-a", cwd=self.remote) == ""

    async def test_init_vault_repo_reuses_existing_repo_and_uses_joidy_origin(self):
        """#770: non-destructive on existing repo with origin taken and dirty tree."""
        other_remote = self.tmp / "other.git"
        other_remote.mkdir()
        _git("init", "--bare", cwd=other_remote)

        git = GitService(self.vault)
        await git.init()
        await git.add_remote(str(other_remote))
        _commit_file(self.vault, "existing.md", "keep me")
        (self.vault / "uncommitted.md").write_text("unsaved note\n")

        res = await git.init_vault_repo(str(self.remote), branch="main", auto_push=True)
        assert res["ok"] is True
        assert res["remote"] == "joidy-origin"
        assert res["pushed"] is True
        # Original origin must be untouched.
        assert _git("remote", "get-url", "origin", cwd=self.vault) == str(other_remote)
        assert _git("remote", "get-url", "joidy-origin", cwd=self.vault) == str(self.remote)
        # Existing and uncommitted files were preserved and committed.
        tree_files = _git("ls-tree", "--name-only", "HEAD", cwd=self.vault)
        assert "existing.md" in tree_files
        assert "uncommitted.md" in tree_files
        assert _git("rev-parse", "refs/heads/main", cwd=self.remote) == res["commitSha"]

    async def test_resolve_remote_prefers_joidy_origin_matching_link(self):
        """#770: when origin belongs elsewhere, the linked repo remote is
        rediscovered as joidy-origin instead of silently syncing origin."""
        other_remote = self.tmp / "other.git"
        other_remote.mkdir()
        _git("init", "--bare", cwd=other_remote)

        git = GitService(self.vault)
        await git.init()
        await git.add_remote(str(other_remote))
        await git._run("remote", "add", "joidy-origin", str(self.remote))

        assert await git.resolve_remote(str(self.remote), branch="main") == "joidy-origin"

    async def test_resolve_remote_ignores_malformed_port_on_unrelated_origin(self):
        """#770: an invalid port on an unused origin must not crash resolve_remote."""
        git = GitService(self.vault)
        await git.init()
        await git.add_remote("https://example.com:99999/old.git")
        await git._run("remote", "add", "joidy-origin", str(self.remote))

        assert await git.resolve_remote(str(self.remote), branch="main") == "joidy-origin"

    async def test_resolve_remote_keeps_origin_over_unrelated_branch_upstream(self):
        """#770: when repo_url no longer matches (e.g. after rename), do not
        switch to an unrelated tracking remote if origin is configured."""
        git = GitService(self.vault)
        await git.init()
        await git.add_remote("https://github.com/alice/old-name.git")
        await git._run("remote", "add", "upstream", "https://github.com/other/repo.git")
        await git._run("config", "branch.main.remote", "upstream")

        assert await git.resolve_remote("https://github.com/alice/new-name.git", branch="main") == "origin"

    async def test_sync_operations_use_resolved_joidy_origin(self):
        """#770 regression: pull/status/push must operate on the remote chosen
        by init_vault_repo, not on the unrelated pre-existing origin."""
        other_remote = self.tmp / "other.git"
        other_remote.mkdir()
        _git("init", "--bare", cwd=other_remote)

        git = GitService(self.vault)
        await git.init()
        await git.add_remote(str(other_remote))
        (self.vault / "note.md").write_text("v1\n")
        res = await git.init_vault_repo(str(self.remote), branch="main", auto_push=True)
        assert res["ok"] is True
        assert res["remote"] == "joidy-origin"

        remote_name = await git.resolve_remote(str(self.remote), branch="main")
        assert remote_name == "joidy-origin"

        self._remote_commit("upstream.md", "from linked remote")
        rc, _, err = await git._run_remote_with_auth(["fetch", remote_name])
        assert rc == 0, err
        st = await git.status(remote=remote_name)
        assert st["behind"] == 1

        await git.pull(branch="main", remote=remote_name)
        assert (self.vault / "upstream.md").read_text() == "from linked remote"
        st = await git.status(remote=remote_name)
        assert st["behind"] == 0

        (self.vault / "note.md").write_text("v2\n")
        sha = await git.commit("update note")
        await git.push(branch="main", remote=remote_name)
        assert _git("rev-parse", "refs/heads/main", cwd=self.remote) == sha
        # The unrelated pre-existing origin was never repointed or used.
        assert _git("remote", "get-url", "origin", cwd=self.vault) == str(other_remote)

    async def test_init_vault_repo_push_failure_reports_step_and_commit_sha(self):
        """#770: push failure reports failedStep='push' while preserving commitSha."""
        (self.vault / "note.md").write_text("hello\n")
        missing_remote = str(self.tmp / "does-not-exist.git")
        git = GitService(self.vault)
        res = await git.init_vault_repo(missing_remote, branch="main", auto_push=True)
        assert res["ok"] is False
        assert res["failedStep"] == "push"
        assert res["commitSha"]
        assert res["pushed"] is False
        assert res["detail"].startswith("push:")

    async def test_init_vault_repo_isolates_vault_nested_in_parent_repo(self):
        """#770: a vault nested inside an enclosing git repo gets its own .git."""
        parent = self.tmp / "enclosing"
        parent.mkdir()
        _git("init", cwd=parent)
        _commit_file(parent, "secret.txt", "do not publish")

        nested_vault = parent / "my-vault"
        nested_vault.mkdir()
        (nested_vault / "note.md").write_text("# Vault note\n")

        git = GitService(nested_vault)
        res = await git.init_vault_repo(str(self.remote), branch="main", auto_push=True)
        assert res["ok"] is True
        assert (nested_vault / ".git").exists()
        tree_files = _git("ls-tree", "--name-only", "HEAD", cwd=nested_vault)
        assert "note.md" in tree_files
        assert "secret.txt" not in tree_files

    async def test_init_vault_repo_aborts_on_unresolved_conflicts(self):
        """#770: init_vault_repo must refuse to commit unresolved merge conflicts."""
        git = GitService(self.vault)
        await git.init()
        _commit_file(self.vault, "shared.md", "base\n")
        # Simulate an in-progress merge via MERGE_HEAD.
        (self.vault / ".git" / "MERGE_HEAD").write_text(_git("rev-parse", "HEAD", cwd=self.vault) + "\n")
        (self.vault / "shared.md").write_text("<<<<<<< HEAD\na\n=======\nb\n>>>>>>> branch\n")

        res = await git.init_vault_repo(str(self.remote), branch="main", auto_push=True)
        assert res["ok"] is False
        assert res["failedStep"] == "init"
        assert "conflict" in res["detail"].lower()
        assert res["pushed"] is False

    async def test_init_vault_repo_refuses_switch_to_different_existing_branch(self):
        """#770: never run git checkout onto a different existing branch."""
        git = GitService(self.vault)
        await git.init()
        _git("symbolic-ref", "HEAD", "refs/heads/main", cwd=self.vault)
        _commit_file(self.vault, "main-note.md", "from main\n")
        _git("checkout", "-b", "feature", cwd=self.vault)
        _commit_file(self.vault, "feature-note.md", "from feature\n")

        res = await git.init_vault_repo(str(self.remote), branch="main", auto_push=True)
        assert res["ok"] is False
        assert res["failedStep"] == "init"
        assert "already exists" in res["detail"]
        assert await git.current_branch() == "feature"
        assert (self.vault / "feature-note.md").exists()

    async def test_init_vault_repo_switches_existing_repo_to_requested_branch(self):
        """#770: existing repo on another branch switches non-destructively to requested branch."""
        git = GitService(self.vault)
        await git.init()
        _git("symbolic-ref", "HEAD", "refs/heads/master", cwd=self.vault)
        _commit_file(self.vault, "legacy.md", "from master\n")

        res = await git.init_vault_repo(str(self.remote), branch="main", auto_push=True)
        assert res["ok"] is True
        assert res["branch"] == "main"
        assert res["pushed"] is True
        assert await git.current_branch() == "main"
        assert _git("rev-parse", "refs/heads/main", cwd=self.remote) == res["commitSha"]


@unittest.skipUnless(GIT, "git binary not available")
class TestGitSyncHardening(unittest.IsolatedAsyncioTestCase):
    """#2306 regression tests: subprocess cleanup on cancel/timeout and
    token-free clone persistence."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="joidy-git-hardening-"))
        self.vault = self.tmp / "vault"
        self.vault.mkdir()
        self.git = GitService(self.vault)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    @asynccontextmanager
    async def _slow_run(self, **run_kwargs):
        """Drive ``GitService._run`` against a real long-lived child process.

        ``create_subprocess_exec`` is swapped for one that spawns ``sleep``
        regardless of the git argv, so ``communicate()`` stays pending until
        the test cancels it or it times out. Yields ``(task, spawned)``.
        """
        real_exec = asyncio.create_subprocess_exec
        spawned = []
        ready = asyncio.Event()

        async def fake_exec(*args, **kwargs):
            proc = await real_exec(
                "sleep",
                "60",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            spawned.append(proc)
            ready.set()
            return proc

        with patch("services.git_service.asyncio.create_subprocess_exec", side_effect=fake_exec):
            task = asyncio.create_task(self.git._run("status", **run_kwargs))
            await asyncio.wait_for(ready.wait(), timeout=5)
            try:
                yield task, spawned
            finally:
                if not task.done():
                    task.cancel()
                    with contextlib.suppress(asyncio.CancelledError, GitError):
                        await task

    async def test_cancelled_run_kills_subprocess(self):
        """Item A: a CancelledError during communicate() must kill + reap the
        git child — no orphaned process keeps writing the vault."""
        async with self._slow_run() as (task, spawned):
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            # The child was killed and reaped (returncode set), not orphaned.
            assert spawned[0].returncode is not None
            assert spawned[0].returncode != 0

    async def test_timed_out_run_kills_subprocess(self):
        """Existing timeout path also reaps the child (regression pin)."""
        async with self._slow_run(timeout=0.05) as (task, spawned):
            with self.assertRaises(GitError):
                await task
            assert spawned[0].returncode is not None
            assert spawned[0].returncode != 0

    async def test_clone_never_persists_token_in_git_config(self):
        """Item B: clone auth rides a transient http.extraHeader — the
        persisted remote URL and ``.git/config`` must never carry the token,
        so nothing sensitive survives a mid-clone kill."""
        remote = self.tmp / "remote.git"
        remote.mkdir()
        _git("init", "--bare", cwd=remote)
        scratch = self.tmp / "scratch"
        _git("clone", str(remote), str(scratch), cwd=self.tmp)
        _commit_file(scratch, "seed.md", "seed")
        _git("push", "origin", "HEAD:main", cwd=scratch)
        _git("symbolic-ref", "HEAD", "refs/heads/main", cwd=remote)

        token = "ghp_test-token-must-not-persist-0123456789"
        git = GitService(self.vault, token=token)
        await git.clone(str(remote), "main")

        config_text = (self.vault / ".git" / "config").read_text(encoding="utf-8")
        assert token not in config_text
        assert "x-access-token" not in config_text
        assert "extraHeader" not in config_text  # -c flag is transient, not stored
        assert _git("remote", "get-url", "origin", cwd=self.vault) == str(remote)
