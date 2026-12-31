"""Git operations for the vault (#768).

Thin async wrapper around the ``git`` CLI. GitPython was considered but the
CLI keeps the dependency surface at zero — git is already required inside the
worker image for any of the Python bindings (GitPython shells out to it too).

Authentication is HTTPS with a GitHub token injected per-command via a
transient ``-c http.extraHeader=Authorization: Basic …`` config flag so no
SSH keys or credential helpers are needed and no credential ever lands in
``.git/config`` or on disk — not even briefly during ``git clone`` (#2306).
Every command output/error is redacted before it reaches logs so the token
cannot leak (#1299-style path/secret hygiene).

All methods are coroutines: ``git`` is invoked via
``asyncio.create_subprocess_exec`` (never a shell) so nothing blocks the
worker event loop.
"""

import asyncio
import base64
import contextlib
import logging
import os
import re
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from config import settings

logger = logging.getLogger(__name__)

# Timeout for network-bound commands (clone/fetch/pull/push) vs local ones.
LOCAL_TIMEOUT = 30.0
REMOTE_TIMEOUT = 300.0

# Fallback identity for auto-sync commits when GIT_SYNC_AUTHOR_NAME /
# GIT_SYNC_AUTHOR_EMAIL are unset or blank — commit, merge and rebase paths
# all need a non-empty ident (a container has no ~/.gitconfig by default).
DEFAULT_AUTHOR_NAME = "joidy-bot"
DEFAULT_AUTHOR_EMAIL = "bot@joidy.local"

# Written to .gitignore on init/adopt when the vault has none, so editor
# internals and OS cruft are not committed (#768, #770).
DEFAULT_GITIGNORE = """\
# joidy vault sync defaults
.obsidian/workspace.json
.obsidian/workspace-mobile.json
.obsidian/workspace*
.obsidian/cache
.trash/
_joidy/
.users/
.DS_Store
"""

_CREDENTIAL_RE = re.compile(r"(https?://)[^/@\s]+@")


class GitError(Exception):
    """A git command failed. ``detail`` is already credential-redacted."""

    def __init__(self, detail: str, *, conflict: bool = False):
        super().__init__(detail)
        self.detail = detail
        self.conflict = conflict


def redact(text: str) -> str:
    """Strip any embedded credentials from command output before logging."""
    return _CREDENTIAL_RE.sub(r"\1***@", text)


def _authed_url(url: str, token: str | None) -> str:
    """Return ``url`` rewritten to carry ``token`` as an x-access-token
    credential, or unchanged when there is no token or the URL is not HTTP(S).
    SSH-style URLs (``git@host:...``) are left untouched — auth for them is
    out of scope (#768 requires HTTPS token auth, no SSH key management).
    """
    if not token:
        return url
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        return url
    host = parts.hostname or ""
    netloc = f"x-access-token:{token}@{host}"
    if parts.port:
        netloc += f":{parts.port}"
    return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))


def ssh_to_https(url: str) -> str:
    """Normalize ``git@github.com:owner/repo.git`` to ``https://github.com/owner/repo.git``."""
    m = re.match(r"^git@([^:]+):(.+)$", url.strip())
    if m:
        return f"https://{m.group(1)}/{m.group(2)}"
    return url.strip()


def _scp_style_host(url: str) -> str | None:
    """Host of a ``user@host:path`` (scp-style SSH) remote URL, else ``None``.

    Parsed manually — the equivalent ``^[^/\\s]+@([^:/]+):`` regex is
    ambiguous (the user part may itself contain ``@`` and ``:``), which
    CodeQL flags as polynomial ReDoS on hostile input (#2254). This walk is
    O(n) and preserves the original match semantics exactly: the ``@`` must
    sit inside the leading run of characters free of ``/`` and whitespace,
    the host is the run after the *last* viable ``@`` up to the first ``:``
    or ``/``, and it must be non-empty and terminated by ``:``.
    """
    n = len(url)
    # head_end: first '/' or whitespace — the user part cannot cross it.
    head_end = n
    for i, ch in enumerate(url):
        if ch == "/" or ch.isspace():
            head_end = i
            break
    # next_sep[i]: first index >= i holding ':' or '/', or n.
    next_sep = [n] * (n + 1)
    for i in range(n - 1, -1, -1):
        next_sep[i] = i if url[i] in ":/" else next_sep[i + 1]
    # '@' candidates right-to-left (regex backtracking order), index > 0.
    for at in range(head_end - 1, 0, -1):
        if url[at] != "@":
            continue
        q = next_sep[at + 1]
        if q < n and url[q] == ":" and q > at + 1:
            return url[at + 1 : q]
    return None


def remote_url_host(url: str) -> str | None:
    """Return the (lowercased) host a git remote URL would connect to, or
    ``None`` for local transports — plain paths and ``file://`` URLs perform
    no network I/O, so they can never carry a credential off-host.
    """
    url = url.strip()
    scp = _scp_style_host(url)  # user@host:path (scp-style SSH)
    if scp is not None:
        return scp.lower()
    parts = urlsplit(url)
    if parts.scheme in ("", "file"):
        return None
    return (parts.hostname or "").lower() or None


def allowed_hosts() -> tuple[str, ...]:
    """Hosts git sync may open network connections to.

    ``GIT_SYNC_ALLOWED_HOSTS`` (comma-separated, default ``github.com``);
    a bare entry also matches its own subdomains. Pinning this matters:
    the worker injects GITHUB_TOKEN into the remote connection, so an
    allowlisted-host check before every remote op is what stands between
    a misconfigured/malicious repo_url and PAT exfiltration (#768 review).
    """
    raw = settings.git_sync_allowed_hosts
    hosts = tuple(h.strip().lower() for h in raw.split(",") if h.strip())
    return hosts or ("github.com",)


def assert_remote_allowed(url: str, allowed: tuple[str, ...] | None = None) -> None:
    """Raise :class:`GitError` when ``url``'s transport is networked and its
    host is outside the allowlist (exact or subdomain match — so
    ``github.com.evil.example`` and ``evilgithub.com`` are rejected).
    """
    host = remote_url_host(url)
    if host is None:
        return  # local transport — nothing leaves the machine
    hosts = allowed if allowed is not None else allowed_hosts()
    if not any(host == h or host.endswith(f".{h}") for h in hosts):
        raise GitError(f"remote host {host!r} is not in GIT_SYNC_ALLOWED_HOSTS")


def _remote_identity(url: str) -> tuple[str, str, int | None, str]:
    """Normalize a git remote URL for identity comparison.

    The link stores the canonical HTTPS ``clone_url`` while a pre-existing
    vault may have the same repository configured as SSH, without the ``.git``
    suffix, or with embedded credentials. Identity therefore compares only
    transport class, host/port, and path — never userinfo.
    """
    raw = url.strip()

    def clean_path(path: str, host: str = "") -> str:
        cleaned = path.strip().rstrip("/")
        if cleaned.lower().endswith(".git"):
            cleaned = cleaned[:-4]
        return cleaned.lower() if host == "github.com" else cleaned

    scp = _scp_style_host(raw)
    if scp is not None:
        # user@host:owner/repo.git — the path is everything after the first
        # colon (unchanged from the regex-era contract).
        host = scp.lower()
        return ("net", host, None, clean_path(raw.split(":", 1)[1], host))

    normalized = ssh_to_https(raw)
    try:
        parts = urlsplit(normalized)
        port = parts.port if parts.scheme in ("http", "https", "ssh") else None
    except ValueError:
        return ("raw", "", None, raw)
    if parts.scheme in ("http", "https", "ssh"):
        host = (parts.hostname or "").lower()
        if (parts.scheme == "https" and port == 443) or (parts.scheme == "http" and port == 80):
            port = None
        return ("net", host, port, clean_path(parts.path.lstrip("/"), host))
    if parts.scheme == "file":
        return ("local", "", None, clean_path(os.path.normpath(parts.path)))
    return ("local", "", None, clean_path(os.path.normpath(raw)))


def _identity_args() -> list[str]:
    """``-c user.name=… -c user.email=…`` flags for any command that can
    create commits (commit, merge pull, rebase pull)."""
    name = settings.git_sync_author_name.strip() or DEFAULT_AUTHOR_NAME
    email = settings.git_sync_author_email.strip() or DEFAULT_AUTHOR_EMAIL
    return ["-c", f"user.name={name}", "-c", f"user.email={email}"]


class GitService:
    """Git operations on a vault work tree (standard ``<vault>/.git`` layout)."""

    def __init__(self, vault_path: str | Path, token: str | None = None):
        self.vault_path = Path(vault_path)
        self._token = token

    # ── low-level runner ────────────────────────────────────────────────

    async def _run(self, *args: str, cwd: Path | None = None, timeout: float = LOCAL_TIMEOUT) -> tuple[int, str, str]:
        """Run ``git <args>`` and return (returncode, stdout, stderr).

        ``cwd`` defaults to the vault root via ``git -C``; callers pass an
        explicit cwd for commands whose target does not exist yet (clone).
        """
        cmd = ["git"]
        if cwd is None:
            cmd += ["-C", str(self.vault_path)]
        cmd += list(args)
        env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                cwd=str(cwd) if cwd is not None else None,
                env=env,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except FileNotFoundError as exc:
            raise GitError("git executable not found in worker image") from exc
        try:
            out, err = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        except TimeoutError:
            proc.kill()
            await proc.wait()
            raise GitError(f"git {args[0] if args else '?'} timed out after {timeout:.0f}s") from None
        except asyncio.CancelledError:
            # Cancellation (SIGTERM shutdown, _dispatch_git timeout) must not
            # orphan the child — a mid-merge/rebase pull would keep writing
            # the vault unsupervised (#2306). Kill, reap, then re-raise.
            proc.kill()
            with contextlib.suppress(asyncio.CancelledError):
                await proc.wait()
            raise
        return proc.returncode or 0, out.decode("utf-8", errors="replace"), err.decode("utf-8", errors="replace")

    async def _checked(self, *args: str, timeout: float = LOCAL_TIMEOUT) -> str:
        rc, out, err = await self._run(*args, timeout=timeout)
        if rc != 0:
            raise GitError(redact(err.strip() or out.strip() or f"git {args[0]} failed (rc={rc})"))
        return out

    # ── repo state ──────────────────────────────────────────────────────

    async def is_repo(self) -> bool:
        if not self.vault_path.is_dir():
            return False
        rc, out, _ = await self._run("rev-parse", "--is-inside-work-tree")
        return rc == 0 and out.strip() == "true"

    async def has_conflicts(self) -> bool:
        """True while the index has unmerged entries (pull stopped on conflict)."""
        rc, out, _ = await self._run("ls-files", "-u")
        return rc == 0 and bool(out.strip())

    async def merge_in_progress(self) -> bool:
        """True when a merge/rebase is open (MERGE_HEAD / rebase state)."""
        git_dir = self.vault_path / ".git"
        if not git_dir.is_dir():
            # Worktrees/commondir layouts: ask git instead of probing paths.
            rc, out, _ = await self._run("rev-parse", "--git-dir")
            if rc != 0:
                return False
            git_dir = Path(out.strip())
            if not git_dir.is_absolute():
                git_dir = self.vault_path / git_dir
        return any(
            (git_dir / marker).exists() for marker in ("MERGE_HEAD", "REBASE_HEAD", "rebase-merge", "rebase-apply")
        )

    async def current_branch(self) -> str | None:
        rc, out, _ = await self._run("rev-parse", "--abbrev-ref", "HEAD")
        if rc != 0:
            return None
        branch = out.strip()
        return None if branch == "HEAD" else branch

    async def remote_default_branch(self, remote: str = "origin") -> str | None:
        """Resolve ``<remote>/HEAD`` → default branch name, if known."""
        rc, out, _ = await self._run("symbolic-ref", "--quiet", "--short", f"refs/remotes/{remote}/HEAD")
        if rc == 0 and out.strip():
            return out.strip().removeprefix(f"{remote}/")
        return None

    async def status(self, upstream: str | None = None, *, remote: str = "origin") -> dict:
        """Working tree status: branch, ahead/behind vs upstream, dirty flag."""
        if not await self.is_repo():
            return {"is_repo": False, "branch": None, "ahead": 0, "behind": 0, "dirty": False, "conflict": False}
        branch = await self.current_branch()
        rc, out, _ = await self._run("status", "--porcelain")
        dirty = bool(out.strip()) if rc == 0 else False
        ahead = behind = 0
        ref = upstream or (await self._upstream_ref(branch, remote=remote))
        if ref:
            rc, out, _ = await self._run("rev-list", "--left-right", "--count", f"HEAD...{ref}")
            if rc == 0:
                parts = out.split()
                if len(parts) == 2:
                    ahead, behind = int(parts[0]), int(parts[1])
        return {
            "is_repo": True,
            "branch": branch,
            "ahead": ahead,
            "behind": behind,
            "dirty": dirty,
            "conflict": await self.has_conflicts(),
        }

    async def _upstream_ref(self, branch: str | None, *, remote: str = "origin") -> str | None:
        if not branch:
            return None
        ref = f"{remote}/{branch}"
        rc, out, _ = await self._run("rev-parse", "--verify", "--quiet", ref)
        return ref if rc == 0 else None

    async def resolve_remote(self, repo_url: str | None, branch: str | None = None) -> str:
        """Resolve which configured git remote serves ``repo_url``.

        ``init_vault_repo`` can deliberately use ``joidy-origin`` when a
        pre-existing ``origin`` belongs to another repository. The sync loop
        must rediscover that name instead of assuming ``origin``. Matching by
        normalized URL is authoritative; the branch upstream is only a
        backwards-compatible fallback when the URL cannot be matched.
        """
        target = _remote_identity(repo_url) if repo_url else None
        rc, out, _ = await self._run("remote")
        names = [line.strip() for line in out.splitlines() if line.strip()] if rc == 0 else []
        if target and names:
            priority = {"origin": 0, "joidy-origin": 1}
            ordered = sorted(names, key=lambda name: (priority.get(name, 2), names.index(name)))
            for name in ordered:
                rc_url, remote_url, _ = await self._run("remote", "get-url", name)
                if rc_url == 0 and remote_url.strip() and _remote_identity(remote_url) == target:
                    return name
        if branch:
            rc_cfg, upstream, _ = await self._run("config", "--get", f"branch.{branch}.remote")
            upstream_name = upstream.strip() if rc_cfg == 0 else ""
            if upstream_name and (upstream_name == "joidy-origin" or "origin" not in names):
                return upstream_name
        return "origin"

    # ── repo creation ───────────────────────────────────────────────────

    async def init(self) -> None:
        self.vault_path.mkdir(parents=True, exist_ok=True)
        await self._checked("init")

    async def add_remote(self, url: str) -> None:
        """Add ``origin`` or repoint it when it already exists."""
        rc, _, _ = await self._run("remote", "add", "origin", url)
        if rc != 0:
            await self._checked("remote", "set-url", "origin", url)

    async def clone(self, repo_url: str, branch: str | None = None) -> None:
        """Clone ``repo_url`` into the (empty) vault path.

        Auth travels in a per-command ``http.extraHeader`` (same mechanism as
        every other remote op) — the clone URL itself stays clean, so
        ``.git/config`` never contains the token even if the process is
        killed between clone and cleanup (#2306). The persisted ``origin``
        URL is still rewritten to ``repo_url`` afterwards as a defensive
        normalization.
        """
        self.vault_path.mkdir(parents=True, exist_ok=True)
        if any(self.vault_path.iterdir()):
            raise GitError("vault path is not empty; use adopt_existing() instead")
        url = ssh_to_https(repo_url)
        assert_remote_allowed(url)  # before ANY network op (#768 review)
        # ``git -c … clone`` (flag before the subcommand) is transient config
        # for this process only — never written into the new repo's config.
        args = self._auth_extra_args() + ["clone"]
        if branch:
            args += ["--branch", branch]
        args += [url, str(self.vault_path)]
        rc, out, err = await self._run(*args, cwd=self.vault_path.parent, timeout=REMOTE_TIMEOUT)
        if rc != 0:
            raise GitError(redact(err.strip() or out.strip() or "git clone failed"))
        await self._checked("remote", "set-url", "origin", repo_url)

    async def adopt_existing(self, repo_url: str, branch: str | None = None) -> str:
        """Turn a non-empty non-repo vault into a clone of ``repo_url``
        WITHOUT destroying existing files.

        init + remote add + fetch + ``git reset --mixed origin/<branch>``:
        the index/HEAD adopt the remote history while the working tree keeps
        every local file, which then shows up as uncommitted changes the
        regular commit path can reconcile. Returns the resolved branch name.
        """
        assert_remote_allowed(repo_url)  # before ANY network op (#768 review)
        await self.init()
        await self.add_remote(repo_url)
        # Fetch via the configured remote (not a bare URL) so
        # refs/remotes/origin/* are created for branch resolution.
        rc, out, err = await self._run_remote_with_auth(["fetch", "origin"])
        if rc != 0:
            raise GitError(redact(err.strip() or out.strip() or "git fetch failed"))
        rc, out, err = await self._run_remote_with_auth(["remote", "set-head", "origin", "--auto"])
        if rc != 0:
            raise GitError(redact(err.strip() or out.strip() or "git remote set-head failed"))
        target = branch or await self.remote_default_branch()
        if not target:
            raise GitError("could not determine remote default branch")
        await self._checked("symbolic-ref", "HEAD", f"refs/heads/{target}")
        await self._checked("reset", "--mixed", f"origin/{target}")
        # Populate missing remote files into the working tree without overwriting
        # existing local files (e.g. a pre-link .gitignore), so auto-commit will
        # not treat unchecked-out remote notes as deletions.
        rc, _out, err = await self._run("checkout-index", "--all")
        if rc != 0:
            unexpected = [
                line for line in err.splitlines() if line and not line.endswith("already exists, no checkout")
            ]
            if unexpected:
                raise GitError(redact("\n".join(unexpected)))
        return target

    async def ensure_gitignore(self) -> bool:
        """Create a default .gitignore when the vault lacks one (#768)."""
        path = self.vault_path / ".gitignore"
        if path.exists():
            return False
        path.write_text(DEFAULT_GITIGNORE, encoding="utf-8")
        return True

    # ── sync operations ─────────────────────────────────────────────────

    async def pull(self, branch: str | None = None, strategy: str = "merge", *, remote: str = "origin") -> str:
        """Pull from ``remote``. Raises :class:`GitError` with ``conflict=True``
        when the merge/rebase stops on conflicts — the tree is left in its
        conflicted state for the user to resolve in their editor."""
        await self._assert_remote_allowed(remote)
        # Identity flags are required here: a merge pull creates a merge
        # commit and a rebase rewrites commits — both die on 'empty ident
        # name' inside the container, which has no ~/.gitconfig (#768).
        args = _identity_args() + ["pull", "--rebase" if strategy == "rebase" else "--no-rebase", remote]
        if branch:
            args.append(branch)
        rc, out, err = await self._run_remote_with_auth(args)
        if rc != 0:
            detail = redact(err.strip() or out.strip() or "git pull failed")
            raise GitError(detail, conflict=await self.has_conflicts())
        return redact(out.strip())

    def _auth_extra_args(self) -> list[str]:
        """``-c http.extraHeader=Authorization: Basic …`` flags carrying the
        token for a single git invocation — transient process config, so the
        credential never reaches ``.git/config`` or the persisted remote
        URL (#2306)."""
        if not self._token:
            return []
        basic = base64.b64encode(f"x-access-token:{self._token}".encode()).decode()
        return ["-c", f"http.extraHeader=Authorization: Basic {basic}"]

    async def _run_remote_with_auth(self, args: list[str]) -> tuple[int, str, str]:
        """Run a remote-bound git command with credential injected via
        ``-c http.extraHeader`` so no token reaches ``.git/config`` or the
        persisted remote URL."""
        return await self._run(*self._auth_extra_args(), *args, timeout=REMOTE_TIMEOUT)

    async def commit(self, message: str, files: list[str] | None = None) -> str | None:
        """Stage ``files`` (default: everything per .gitignore) and commit.

        Returns the new commit sha, or ``None`` when the tree was clean.
        """
        await self._checked("add", "-A", *(files or []))
        rc, out, _ = await self._run("status", "--porcelain")
        if rc == 0 and not out.strip():
            return None
        await self._checked(*_identity_args(), "commit", "-m", message)
        sha = await self._checked("rev-parse", "HEAD")
        return sha.strip()

    async def push(self, branch: str | None = None, *, remote: str = "origin") -> str:
        """Push ``branch`` (or HEAD's upstream) to ``remote``, setting upstream."""
        await self._assert_remote_allowed(remote, push=True)
        args = ["push", "-u", remote]
        target = branch or await self.current_branch()
        if target:
            args += [f"HEAD:{target}"]
        else:
            args.append("HEAD")
        rc, out, err = await self._run_remote_with_auth(args)
        if rc != 0:
            raise GitError(redact(err.strip() or out.strip() or "git push failed"))
        return redact((out + err).strip())

    async def _assert_remote_allowed(self, remote: str, *, push: bool = False) -> None:
        """Re-validate every configured URL on ``remote`` before a remote call."""
        args = ["remote", "get-url", "--all"]
        if push:
            args.append("--push")
        args.append(remote)
        rc, out, _ = await self._run(*args)
        if rc != 0:
            return
        for line in out.splitlines():
            if line.strip():
                assert_remote_allowed(line)

    async def init_vault_repo(
        self,
        repo_url: str,
        branch: str = "main",
        *,
        commit_message: str = "Initial commit from Joidy",
        auto_push: bool = True,
    ) -> dict:
        """Non-destructively initialize the vault as a git repo and push (#770).

        Reuses an existing git repo and preserves uncommitted changes. Uses
        ``origin`` when absent (or already pointing to ``repo_url``) and falls
        back to ``joidy-origin`` when ``origin`` is taken by another URL. Never
        force-pushes and never overwrites an existing ``.gitignore``.

        Returns a structured dict with ``ok``, ``branch``, ``commitSha``,
        ``pushed``, ``remote``, ``gitignoreCreated``, ``failedStep``, and
        ``detail`` so partial failures (e.g. commit succeeded, push failed)
        report the exact step that failed.
        """
        step = "init"
        remote_name = "origin"
        gitignore_created = False
        commit_sha: str | None = None
        try:
            self.vault_path.mkdir(parents=True, exist_ok=True)
            rc_top, out_top, _ = await self._run("rev-parse", "--show-toplevel")
            already_repo = (
                rc_top == 0 and bool(out_top.strip()) and Path(out_top.strip()).resolve() == self.vault_path.resolve()
            )
            if not already_repo:
                await self._checked("init")
                await self._checked("symbolic-ref", "HEAD", f"refs/heads/{branch}")
            else:
                if await self.has_conflicts() or await self.merge_in_progress():
                    raise GitError(
                        "vault has unresolved merge conflicts — resolve them before initializing",
                        conflict=True,
                    )
                # Existing repo: point unborn HEAD at branch, or create branch
                # from HEAD when it does not exist yet. Never switch to a
                # different existing branch (would replace the open vault tree).
                rc_head, _, _ = await self._run("rev-parse", "--verify", "HEAD")
                if rc_head != 0:
                    await self._checked("symbolic-ref", "HEAD", f"refs/heads/{branch}")
                else:
                    cur_branch = await self.current_branch()
                    if cur_branch != branch:
                        rc_ref, _, _ = await self._run("rev-parse", "--verify", "--quiet", f"refs/heads/{branch}")
                        if rc_ref == 0:
                            current = cur_branch or "detached HEAD"
                            raise GitError(
                                f"branch '{branch}' already exists while vault is on '{current}'; "
                                "switch branches manually or specify that branch"
                            )
                        await self._checked("checkout", "-b", branch)

            step = "remote"
            assert_remote_allowed(repo_url)
            rc, existing_url, _ = await self._run("remote", "get-url", "origin")
            if rc != 0:
                await self._checked("remote", "add", "origin", repo_url)
                remote_name = "origin"
            elif existing_url.strip() == repo_url.strip():
                remote_name = "origin"
            else:
                remote_name = "joidy-origin"
                rc2, _, _ = await self._run("remote", "add", remote_name, repo_url)
                if rc2 != 0:
                    await self._checked("remote", "set-url", remote_name, repo_url)

            step = "gitignore"
            gitignore_created = await self.ensure_gitignore()

            step = "commit"
            commit_sha = await self.commit(commit_message)
            if commit_sha is None:
                rc_head, out_head, _ = await self._run("rev-parse", "HEAD")
                if rc_head == 0 and out_head.strip():
                    commit_sha = out_head.strip()

            pushed = False
            if auto_push:
                step = "push"
                await self.push(branch=branch, remote=remote_name)
                pushed = True

            return {
                "ok": True,
                "branch": branch,
                "commitSha": commit_sha,
                "pushed": pushed,
                "remote": remote_name,
                "gitignoreCreated": gitignore_created,
                "failedStep": None,
                "detail": "pushed" if pushed else "committed",
            }
        except GitError as exc:
            return {
                "ok": False,
                "branch": branch,
                "commitSha": commit_sha,
                "pushed": False,
                "remote": remote_name,
                "gitignoreCreated": gitignore_created,
                "failedStep": step,
                "detail": f"{step}: {exc.detail}",
            }
        except OSError as exc:
            return {
                "ok": False,
                "branch": branch,
                "commitSha": commit_sha,
                "pushed": False,
                "remote": remote_name,
                "gitignoreCreated": gitignore_created,
                "failedStep": step,
                "detail": f"{step}: {type(exc).__name__}",
            }
