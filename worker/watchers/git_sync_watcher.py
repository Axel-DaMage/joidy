"""Vault Git Sync watcher (#768).

Runs alongside ``vault_watcher`` as a supervised worker task. When
``GIT_SYNC_ENABLED`` is on and the vault is linked to a GitHub repo
(``vault_git_link`` table, managed via the API's ``/vault/git/*`` endpoints):

- on startup: pulls when the vault is already a repo; clones/adopts the
  linked repo when it is not (non-empty vaults keep their files — see
  ``GitService.adopt_existing``);
- on vault file events (forwarded by the vault watcher): commits after
  ``GIT_SYNC_COMMIT_INTERVAL`` minimum spacing plus a short settle
  debounce, honoring ``.gitignore``;
- pushes right after each commit when ``GIT_SYNC_AUTO_PUSH`` is on, or on
  the ``GIT_SYNC_PUSH_INTERVAL`` timer — both may coexist;
- pulls periodically when ``GIT_SYNC_PULL_INTERVAL`` / the obsidian-git
  ``autoPullInterval`` is configured;
- pauses auto-commits while a pull conflict is open and reports every
  state change to the API, which persists it and broadcasts the
  ``vault.git.status`` WebSocket event.

All git ops serialize behind one lock shared with the manual
pull/push/commit HTTP triggers so they can never interleave.
"""

import asyncio
import contextlib
import json
import logging
import time
from datetime import UTC, datetime
from pathlib import Path

import auth as shared_auth
import httpx
from config import settings
from services.git_service import GitError, GitService
from watchfiles import Change

from watchers import vault_watcher

logger = logging.getLogger(__name__)

# Seconds of quiet required after the last change event before an
# auto-commit fires — on top of GIT_SYNC_COMMIT_INTERVAL spacing.
SETTLE_DEBOUNCE = 5.0
LINK_FETCH_TIMEOUT = 15.0
# Max wait between link polls when no repo is linked.
DEFAULT_VAULT_ID = "default"

_op_lock = asyncio.Lock()
_wake: asyncio.Event | None = None
_reload_event: asyncio.Event | None = None

# Live state snapshot, also pushed to the API on every transition.
_state: dict = {
    "enabled": False,
    "linked": False,
    "branch": None,
    "ahead": 0,
    "behind": 0,
    "dirty": False,
    "conflict_state": None,  # None | "conflict"
    "last_commit_at": None,
    "last_push_at": None,
    "last_pull_at": None,
    "detail": "",
}
_git: GitService | None = None
_link: dict | None = None
# Remote serving the linked repository. Usually ``origin``, but #770 can
# deliberately create ``joidy-origin`` when origin already belongs elsewhere.
_remote_name = "origin"
_pending_change_at: float | None = None
_obsidian_cfg_mtime: float = -1.0
_obsidian_cfg: dict = {}


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _on_vault_change(path: str, change_type: Change) -> None:
    """Vault watcher listener: mark the tree dirty for the commit loop.

    Paths under ``.git/`` are skipped — they are produced by our own git
    operations and would re-trigger the loop forever.
    """
    global _pending_change_at
    parts = Path(path).parts
    if ".git" in parts:
        return
    _pending_change_at = time.monotonic()
    if _wake is not None:
        _wake.set()


def request_link_reload() -> None:
    """Wake the sync loop so it re-fetches the vault link (API hook)."""
    if _reload_event is not None:
        _reload_event.set()
    if _wake is not None:
        _wake.set()


def _load_obsidian_git_config(vault_path: Path) -> dict:
    """Read ``.obsidian/plugins/obsidian-git/data.json`` overrides (#768).

    Re-read only when the file's mtime changed. Values override env
    defaults but never the DB link. Supported keys mirror the plugin:
    ``commitMessage`` (``{{date}}`` placeholder), ``syncMethod``
    (merge|rebase), ``autoSaveInterval`` / ``autoPushInterval`` /
    ``autoPullInterval`` (minutes) and ``pullUpdatesOnStartup``.
    """
    global _obsidian_cfg_mtime, _obsidian_cfg
    cfg_path = vault_path / ".obsidian" / "plugins" / "obsidian-git" / "data.json"
    try:
        mtime = cfg_path.stat().st_mtime
    except OSError:
        _obsidian_cfg_mtime = -1.0
        _obsidian_cfg = {}
        return _obsidian_cfg
    if mtime == _obsidian_cfg_mtime:
        return _obsidian_cfg
    try:
        _obsidian_cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        _obsidian_cfg_mtime = mtime
        logger.info("[git-sync] Loaded obsidian-git config overrides")
    except Exception:
        logger.warning("[git-sync] obsidian-git data.json unreadable; env defaults apply")
        _obsidian_cfg = {}
        _obsidian_cfg_mtime = mtime
    return _obsidian_cfg


def _effective_settings(vault_path: Path) -> dict:
    """Merge GIT_SYNC_* env defaults with obsidian-git plugin config."""
    cfg = _load_obsidian_git_config(vault_path)
    auto_save_min = int(cfg.get("autoSaveInterval") or 0)
    auto_push_min = int(cfg.get("autoPushInterval") or 0)
    auto_pull_min = int(cfg.get("autoPullInterval") or 0)
    sync_method = str(cfg.get("syncMethod") or settings.git_sync_merge_strategy)
    return {
        "commit_message": str(cfg.get("commitMessage") or "") or "vault sync: {{date}}",
        "merge_strategy": "rebase" if sync_method == "rebase" else "merge",
        "pull_on_startup": bool(cfg.get("pullUpdatesOnStartup", settings.git_sync_pull_on_startup)),
        "commit_interval": auto_save_min * 60 if auto_save_min > 0 else settings.git_sync_commit_interval,
        "push_interval": auto_push_min * 60 if auto_push_min > 0 else settings.git_sync_push_interval,
        "pull_interval": auto_pull_min * 60 if auto_pull_min > 0 else settings.git_sync_pull_interval,
        # obsidian-git pushes on a timer rather than after each commit; when
        # autoPushInterval is set treat it as auto-push-on-commit equivalent
        # only if the env flag was already on — plugin timers feed the
        # interval path instead.
        "auto_push": settings.git_sync_auto_push,
    }


def _render_commit_message(template: str) -> str:
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    return template.replace("{{date}}", stamp).replace("{{numFiles}}", "0") or "vault sync"


async def _api_headers(client: httpx.AsyncClient, *, force: bool = False) -> dict[str, str]:
    token = await shared_auth.get_auth_token(client, force=force)
    return {"Authorization": f"Bearer {token}"} if token else {}


async def _fetch_link(client: httpx.AsyncClient) -> dict | None:
    """Ask the API for the active vault git link + resolved auth token."""
    global _link
    for attempt in range(2):
        try:
            headers = await _api_headers(client, force=attempt > 0)
            r = await client.get(
                f"{settings.api_url}/vault/git/internal/link", headers=headers, timeout=LINK_FETCH_TIMEOUT
            )
            if r.status_code == 401:
                continue
            r.raise_for_status()
            _link = dict(r.json())
            _state["linked"] = bool(_link.get("linked"))
            return _link
        except Exception as exc:
            logger.warning("[git-sync] Link fetch failed: %s", type(exc).__name__)
            return None
    return None


async def _report_state(client: httpx.AsyncClient, git: GitService | None = None) -> None:
    """Push the current sync state to the API (persisted + WS broadcast)."""
    if git is not None:
        try:
            st = await git.status(upstream=_upstream_ref(), remote=_remote_name)
            _state.update(
                {
                    "branch": st["branch"],
                    "ahead": st["ahead"],
                    "behind": st["behind"],
                    "dirty": st["dirty"],
                }
            )
        except Exception as exc:
            logger.debug("[git-sync] status() failed during report: %s", type(exc).__name__)
    payload = {"vault_id": DEFAULT_VAULT_ID, **_state}
    try:
        headers = await _api_headers(client)
        await client.post(
            f"{settings.api_url}/vault/git/internal/state", json=payload, headers=headers, timeout=LINK_FETCH_TIMEOUT
        )
    except Exception as exc:
        logger.debug("[git-sync] State report failed: %s", type(exc).__name__)


def _upstream_ref() -> str | None:
    branch = _state.get("branch")
    return f"{_remote_name}/{branch}" if branch else None


async def _ensure_repo(client: httpx.AsyncClient, link: dict) -> GitService | None:
    """Make the vault a working repo for ``link``: pull if already a repo,
    clone into an empty vault, adopt a non-empty one (#768)."""
    global _git, _remote_name
    git = GitService(settings.vault_path, token=link.get("token"))
    vault = Path(settings.vault_path)
    branch = link.get("branch") or settings.git_sync_branch or None
    try:
        if await git.is_repo():
            _git = git
            _remote_name = await git.resolve_remote(link.get("repo_url"), branch)
            _state["branch"] = (
                branch or await git.current_branch() or await git.remote_default_branch(remote=_remote_name)
            )
            eff = _effective_settings(vault)
            if eff["pull_on_startup"]:
                await _do_pull(client, git, eff)
        else:
            vault.mkdir(parents=True, exist_ok=True)
            if any(vault.iterdir()):
                logger.info("[git-sync] Vault is not a git repo — adopting linked repo")
                resolved = await git.adopt_existing(link["repo_url"], branch)
                _state["branch"] = resolved
            else:
                logger.info("[git-sync] Cloning linked repo into vault")
                await git.clone(link["repo_url"], branch)
                _state["branch"] = branch or await git.current_branch() or await git.remote_default_branch()
            _remote_name = "origin"  # clone/adopt always create origin
            _git = git
            await git.ensure_gitignore()
        return _git
    except GitError as exc:
        _state["detail"] = exc.detail
        if exc.conflict:
            _state["conflict_state"] = "conflict"
        logger.warning("[git-sync] Repo setup failed: %s", exc.detail)
        await _report_state(client, _git)
        return _git  # keep going — loop can recover once conflicts resolve


async def _do_pull(client: httpx.AsyncClient, git: GitService, eff: dict) -> None:
    async with _op_lock:
        try:
            detail = await git.pull(branch=_state.get("branch"), strategy=eff["merge_strategy"], remote=_remote_name)
            _state["last_pull_at"] = _now_iso()
            _state["detail"] = detail or "pulled"
            if _state.get("conflict_state"):
                _state["conflict_state"] = None
        except GitError as exc:
            _state["detail"] = exc.detail
            if exc.conflict:
                _state["conflict_state"] = "conflict"
                logger.warning("[git-sync] Pull stopped on conflicts — auto-commit paused until resolved")
            else:
                logger.warning("[git-sync] Pull failed: %s", exc.detail)
    await _report_state(client, git)


async def _do_commit(client: httpx.AsyncClient, git: GitService, eff: dict) -> bool:
    global _pending_change_at
    async with _op_lock:
        if await git.has_conflicts():
            _state["conflict_state"] = "conflict"
            _pending_change_at = None
            return False
        try:
            sha = await git.commit(_render_commit_message(eff["commit_message"]))
            _pending_change_at = None
            if sha is None:
                return False
            _state["last_commit_at"] = _now_iso()
            _state["detail"] = f"committed {sha[:7]}"
            logger.info("[git-sync] Committed %s", sha[:7])
        except GitError as exc:
            _state["detail"] = exc.detail
            logger.warning("[git-sync] Commit failed: %s", exc.detail)
            return False
    await _report_state(client, git)
    return True


async def _do_push(client: httpx.AsyncClient, git: GitService) -> bool:
    async with _op_lock:
        try:
            detail = await git.push(branch=_state.get("branch"), remote=_remote_name)
            _state["last_push_at"] = _now_iso()
            _state["detail"] = detail or "pushed"
            logger.info("[git-sync] Pushed")
        except GitError as exc:
            _state["detail"] = exc.detail
            logger.warning("[git-sync] Push failed: %s", exc.detail)
            await _report_state(client, git)
            return False
    await _report_state(client, git)
    return True


async def _sync_loop(client: httpx.AsyncClient, git: GitService) -> None:
    """Main loop: debounced commits, interval pushes/pulls, conflict pause."""
    global _pending_change_at
    vault = Path(settings.vault_path)
    last_commit = last_push = last_pull = time.monotonic()
    while not vault_watcher.shutdown_event.is_set():
        if _reload_event is not None and _reload_event.is_set():
            _reload_event.clear()
            return  # outer loop re-fetches the link
        eff = _effective_settings(vault)
        now = time.monotonic()

        conflict_open = _state.get("conflict_state") == "conflict"
        if conflict_open:
            async with _op_lock:
                resolved = not await git.has_conflicts()
            if resolved:
                _state["conflict_state"] = None
                _state["detail"] = "conflict resolved"
                logger.info("[git-sync] Conflict resolved — auto-commit resumed")
                await _report_state(client, git)
        elif (
            _pending_change_at is not None
            and now - last_commit >= eff["commit_interval"]
            and now - _pending_change_at >= SETTLE_DEBOUNCE
        ):
            if await _do_commit(client, git, eff):
                last_commit = time.monotonic()
                if eff["auto_push"]:
                    if await _do_push(client, git):
                        last_push = time.monotonic()

        if eff["pull_interval"] > 0 and now - last_pull >= eff["pull_interval"]:
            await _do_pull(client, git, eff)
            last_pull = time.monotonic()

        if now - last_push >= eff["push_interval"]:
            try:
                st = await git.status(upstream=_upstream_ref(), remote=_remote_name)
            except GitError as exc:
                st = None
                logger.debug("[git-sync] status() failed: %s", exc.detail)
            if st and st["ahead"] > 0 and not st["conflict"]:
                if await _do_push(client, git):
                    last_push = time.monotonic()
            else:
                last_push = now  # re-check on the next interval

        # Sleep until the next plausible deadline; the change listener and
        # the reload event wake us early.
        deadlines = [now + 1.0]
        if _pending_change_at is not None:
            deadlines.append(max(last_commit + eff["commit_interval"], _pending_change_at + SETTLE_DEBOUNCE))
        if eff["pull_interval"] > 0:
            deadlines.append(last_pull + eff["pull_interval"])
        deadlines.append(last_push + eff["push_interval"])
        delay = max(0.5, min(deadlines) - time.monotonic())
        try:
            if _wake is not None:
                _wake.clear()
                await asyncio.wait_for(_wake.wait(), timeout=delay)
            else:
                await asyncio.sleep(delay)
        except TimeoutError:
            pass


async def watch_git_sync() -> None:
    """Supervised task entry point (#768)."""
    global _wake, _reload_event, _link
    if not settings.git_sync_enabled:
        logger.info("[git-sync] GIT_SYNC_ENABLED is off — git sync disabled")
        _state["enabled"] = False
        return
    _state["enabled"] = True
    _wake = asyncio.Event()
    _reload_event = asyncio.Event()
    vault_watcher.register_vault_event_listener(_on_vault_change)
    logger.info("[git-sync] Vault git sync enabled")

    async with httpx.AsyncClient(timeout=LINK_FETCH_TIMEOUT) as client:
        while not vault_watcher.shutdown_event.is_set():
            link = await _fetch_link(client)
            if not link or not link.get("linked"):
                _state["linked"] = False
                if _wake is not None:
                    _wake.clear()
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(
                        _wake.wait() if _wake is not None else asyncio.sleep(3600),
                        timeout=settings.git_sync_link_poll_interval,
                    )
                continue
            _state["linked"] = True
            git = await _ensure_repo(client, link)
            if git is None:
                # Setup failed (transient API/network/git error) — back off
                # instead of hot-looping fetch+clone.
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(
                        _wake.wait() if _wake is not None else asyncio.sleep(3600),
                        timeout=settings.git_sync_link_poll_interval,
                    )
                continue
            await _report_state(client, git)
            await _sync_loop(client, git)


# ── Manual triggers (metrics_server endpoints, run on the main loop) ────


async def status_snapshot() -> dict:
    """Current sync state for ``GET /git/status``; enriches with a live
    ``git status`` when a repo is present."""
    snapshot = dict(_state)
    git = _git or GitService(settings.vault_path, token=(_link or {}).get("token"))
    if await git.is_repo():
        try:
            st = await git.status(upstream=_upstream_ref(), remote=_remote_name)
            snapshot.update(
                {
                    "branch": st["branch"],
                    "ahead": st["ahead"],
                    "behind": st["behind"],
                    "dirty": st["dirty"],
                    "conflict_state": "conflict" if st["conflict"] else _state.get("conflict_state"),
                }
            )
        except GitError:
            pass
    return snapshot


async def _manual_op(op: str, message: str | None = None) -> dict:
    """Shared path for the manual pull/push/commit HTTP endpoints."""
    global _pending_change_at, _remote_name
    if not settings.git_sync_enabled:
        return {"ok": False, "detail": "git sync disabled (GIT_SYNC_ENABLED=false)", "lastSync": _state}
    async with httpx.AsyncClient(timeout=LINK_FETCH_TIMEOUT) as client:
        link = await _fetch_link(client)
        if not link or not link.get("linked"):
            return {"ok": False, "detail": "no vault git link configured", "lastSync": _state}
        git = _git or GitService(settings.vault_path, token=link.get("token"))
        _remote_name = await git.resolve_remote(link.get("repo_url"), link.get("branch"))
        if not await git.is_repo():
            return {"ok": False, "detail": "vault is not a git repo", "lastSync": _state}
        eff = _effective_settings(Path(settings.vault_path))
        if op == "pull":
            await _do_pull(client, git, eff)
        elif op == "push":
            await _do_push(client, git)
        elif op == "commit":
            _pending_change_at = time.monotonic()
            await _do_commit(client, git, {**eff, "commit_message": message or eff["commit_message"]})
    return {"ok": _state.get("conflict_state") is None, "detail": _state.get("detail") or "", "lastSync": dict(_state)}


async def manual_pull() -> dict:
    return await _manual_op("pull")


async def manual_push() -> dict:
    return await _manual_op("push")


async def manual_commit(message: str | None = None) -> dict:
    return await _manual_op("commit", message)


async def manual_init_repo(
    repo_url: str,
    branch: str = "main",
    *,
    commit_message: str = "Initial commit from Joidy",
    auto_push: bool = True,
    token: str | None = None,
) -> dict:
    """One-click vault repo initialization triggered by the API (#770).

    Serialized behind ``_op_lock`` so it never interleaves with background
    git sync. Works even if ``GIT_SYNC_ENABLED`` is off because this is an
    explicit user-initiated action.
    """
    global _git, _remote_name
    git = GitService(settings.vault_path, token=token)
    async with _op_lock:
        result = await git.init_vault_repo(
            repo_url,
            branch=branch,
            commit_message=commit_message,
            auto_push=auto_push,
        )
        if result.get("ok"):
            _git = git
            _remote_name = result.get("remote") or "origin"
            _state["branch"] = result.get("branch") or branch
            _state["detail"] = result.get("detail") or ""
            now = _now_iso()
            if result.get("commitSha"):
                _state["last_commit_at"] = now
            if result.get("pushed"):
                _state["last_push_at"] = now
    return result
