"""Unit + integration tests for GitService (#768).

Uses the real ``git`` CLI against temp dirs — no GitHub access needed: the
remote is a local bare repository. Covers clone/init/adopt/commit/push/pull,
conflict detection, credential redaction, and .gitignore honoring.
"""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

# Make worker sources importable from repo root during CI.
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from services.git_service import DEFAULT_GITIGNORE, GitError, GitService, _authed_url, redact, ssh_to_https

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
        # The remote seed commit is in history.
        assert "seed.md" in _git("ls-tree", "--name-only", "HEAD", cwd=self.vault)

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
