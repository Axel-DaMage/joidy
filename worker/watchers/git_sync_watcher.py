"""Vault Git Sync watcher (#768).

Runs alongside ``vault_watcher`` as a supervised worker task. When
``GIT_SYNC_ENABLED`` is on and a vault is linked to a GitHub repo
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

Multi-tenancy (#2595): the watcher discovers every linked ``vault_id``
through ``GET /vault/git/internal/links`` and runs one independent sync
loop per link — the bootstrap ``default`` vault plus each ``user:{id}``
root at ``{vault}/.users/{id}``. Each vault's state lives in a
``_VaultRuntime``; the module-level ``_state``/``_git``/``_link``/… names
are proxied onto the ``default`` runtime so existing callers and tests
keep working unchanged.

All git ops serialize behind one lock per vault, shared with the manual
pull/push/commit HTTP triggers so they can never interleave.
"""

import asyncio
import contextlib
import json
import logging
import sys
import time
import types
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import auth as shared_auth
import httpx
import task_status
from config import settings
from services.git_conditions import GitConditionEngine, resolve_conditions
from services.git_service import GitError, GitService
from watchfiles import Change

from watchers import vault_watcher

logger = logging.getLogger(__name__)

# Seconds of quiet required after the last change event before an
# auto-commit fires — on top of GIT_SYNC_COMMIT_INTERVAL spacing.
SETTLE_DEBOUNCE = 5.0
LINK_FETCH_TIMEOUT = 15.0
DEFAULT_VAULT_ID = "default"

# Tenancy layout (#2595): non-bootstrap vaults live inside the same bind
# mount under ``.users/{id}`` and use ``user:{id}`` as their vault_id —
# mirrors services.vault_paths on the API side.
PER_USER_VAULT_DIRNAME = ".users"
USER_VAULT_ID_PREFIX = "user:"

# Shared shape for a runtime's reported sync state.
_STATE_TEMPLATE: dict = {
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


class _VaultRuntime:
    """All per-vault mutable state for one sync loop (#2595).

    The bootstrap vault's runtime is the canonical one — the module-level
    ``_state``/``_git``/``_link``/``_engine``/``_remote_name``/
    ``_pending_change_at``/``_obsidian_cfg*``/``_wake``/``_reload_event``/
    ``_op_lock`` names are proxied onto it (see ``_RuntimeModule`` below).
    """

    def __init__(self, vault_id: str) -> None:
        self.vault_id = vault_id
        self.state: dict = dict(_STATE_TEMPLATE)
        self.git: GitService | None = None
        self.link: dict | None = None
        self.engine: GitConditionEngine | None = None
        # Remote serving the linked repository. Usually ``origin``, but #770
        # can deliberately create ``joidy-origin`` when origin already
        # belongs elsewhere.
        self.remote_name = "origin"
        self.pending_change_at: float | None = None
        self.obsidian_cfg_mtime = -1.0
        self.obsidian_cfg: dict = {}
        self.wake: asyncio.Event | None = None
        self.reload_event: asyncio.Event | None = None
        self.op_lock = asyncio.Lock()
        self.task: asyncio.Task | None = None

    def vault_dir(self) -> Path:
        """Filesystem root for this vault — resolved lazily so
        ``settings.vault_path`` patches at runtime/tests are honored."""
        return _vault_dir_for_id(self.vault_id) or Path(settings.vault_path)


# Every live runtime keyed by vault_id — the ``default`` entry always
# exists (created lazily by ``_runtime()``); ``user:{id}`` entries appear
# when a link for them is discovered.
_runtimes: dict[str, _VaultRuntime] = {}

# Set by ``request_link_reload`` / wake signals: tells the outer link-poll
# loop to re-fetch ``/git/internal/links`` ahead of the poll interval.
_links_wake: asyncio.Event | None = None


def _runtime() -> _VaultRuntime:
    """The canonical bootstrap-vault runtime — always present."""
    rt = _runtimes.get(DEFAULT_VAULT_ID)
    if rt is None:
        rt = _VaultRuntime(DEFAULT_VAULT_ID)
        _runtimes[DEFAULT_VAULT_ID] = rt
    return rt


def _vault_dir_for_id(vault_id: str) -> Path | None:
    """Filesystem root for a vault_id (#2595).

    ``default`` → the bind mount itself; ``user:{id}`` →
    ``{mount}/.users/{id}``. ``None`` for malformed ids — callers skip the
    vault rather than risk a wrong-root git op.
    """
    if vault_id == DEFAULT_VAULT_ID:
        return Path(settings.vault_path)
    if vault_id.startswith(USER_VAULT_ID_PREFIX):
        suffix = vault_id[len(USER_VAULT_ID_PREFIX) :]
        if suffix.isascii() and suffix.isdigit() and int(suffix) >= 1:
            return Path(settings.vault_path) / PER_USER_VAULT_DIRNAME / suffix
    return None


def _runtime_for_id(vault_id: str | None) -> _VaultRuntime:
    """Runtime for a manual-op/snapshot ``vault_id`` — created lazily so
    non-bootstrap vaults get a state view even before the loop links them."""
    vid = vault_id or DEFAULT_VAULT_ID
    rt = _runtimes.get(vid)
    if rt is None:
        rt = _VaultRuntime(vid)
        _runtimes[vid] = rt
    return rt


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _runtime_for_event_path(path: str) -> _VaultRuntime | None:
    """Route a vault file event to its owning runtime (#2595).

    ``.users/{uid}/`` paths belong to ``user:{uid}`` — only when a runtime
    for that vault exists (i.e. a link was discovered); stray ``.users``
    trees are ignored entirely. Bootstrap paths always map to the
    canonical runtime.
    """
    try:
        resolved = Path(path).resolve()
        root = Path(settings.vault_path).resolve()
        if not resolved.is_relative_to(root):
            return None
        tenancy = vault_watcher._tenancy_for_path(resolved, root)
    except OSError:
        return None
    if tenancy is None:
        return None
    uid = tenancy[0]
    if uid <= 1:
        return _runtime()
    return _runtimes.get(f"{USER_VAULT_ID_PREFIX}{uid}")


def _on_vault_change(path: str, change_type: Change) -> None:
    """Vault watcher listener: mark the owning vault dirty for its commit
    loop.

    Paths under any ``.git/`` segment are skipped — they are produced by
    our own git operations and would re-trigger the loop forever. With
    per-user roots (#2595) that check also covers ``.users/{id}/.git/``.
    """
    parts = Path(path).parts
    if ".git" in parts:
        return
    rt = _runtime_for_event_path(path)
    if rt is None:
        return
    now = time.monotonic()
    rt.pending_change_at = now
    if rt.engine is not None:
        rt.engine.record_file_change(path, now=now)
    if rt.wake is not None:
        rt.wake.set()


def request_link_reload() -> None:
    """Wake every sync loop + the link poller so links are re-fetched (API
    hook) — a link edit in the API applies to that vault's loop on the next
    iteration (#2595)."""
    if _links_wake is not None:
        _links_wake.set()
    for rt in _runtimes.values():
        if rt.reload_event is not None:
            rt.reload_event.set()
        if rt.wake is not None:
            rt.wake.set()


def _load_obsidian_git_config(vault_path: Path, *, rt: _VaultRuntime | None = None) -> dict:
    """Read ``.obsidian/plugins/obsidian-git/data.json`` overrides (#768).

    Re-read only when the file's mtime changed. Values override env
    defaults but never the DB link. Supported keys mirror the plugin:
    ``commitMessage`` (``{{date}}`` placeholder), ``syncMethod``
    (merge|rebase), ``autoSaveInterval`` / ``autoPushInterval`` /
    ``autoPullInterval`` (minutes) and ``pullUpdatesOnStartup``.
    """
    rt = rt or _runtime()
    cfg_path = vault_path / ".obsidian" / "plugins" / "obsidian-git" / "data.json"
    try:
        mtime = cfg_path.stat().st_mtime
    except OSError:
        rt.obsidian_cfg_mtime = -1.0
        rt.obsidian_cfg = {}
        return rt.obsidian_cfg
    if mtime == rt.obsidian_cfg_mtime:
        return rt.obsidian_cfg
    try:
        rt.obsidian_cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        rt.obsidian_cfg_mtime = mtime
        logger.info("[git-sync] Loaded obsidian-git config overrides")
    except Exception:
        logger.warning("[git-sync] obsidian-git data.json unreadable; env defaults apply")
        rt.obsidian_cfg = {}
        rt.obsidian_cfg_mtime = mtime
    return rt.obsidian_cfg


def _effective_settings(
    vault_path: Path,
    *,
    stored_conditions: dict | None = None,
    explicit_fields: list[str] | None = None,
    rt: _VaultRuntime | None = None,
) -> dict:
    """Merge defaults, stored conditions, and obsidian-git plugin config (#768, #772)."""
    rt = rt or _runtime()
    cfg = _load_obsidian_git_config(vault_path, rt=rt)
    link_stored = stored_conditions if stored_conditions is not None else (rt.link or {}).get("conditions")
    link_explicit = explicit_fields if explicit_fields is not None else (rt.link or {}).get("explicit_fields")
    resolved = resolve_conditions(
        stored=link_stored,
        explicit_fields=link_explicit,
        obsidian_cfg=cfg,
        ignore_obsidian_env=settings.ignore_obsidian_git_config,
        commit_interval_sec_default=settings.git_sync_commit_interval,
        push_interval_sec_default=settings.git_sync_push_interval,
        pull_interval_sec_default=settings.git_sync_pull_interval,
        auto_push_default=settings.git_sync_auto_push,
        pull_on_startup_default=settings.git_sync_pull_on_startup,
        merge_strategy_default=settings.git_sync_merge_strategy,
    )
    ac = resolved["autoCommit"]
    ap = resolved["autoPush"]
    apull = resolved["autoPull"]
    commit_interval = (
        ac["intervalMin"] * 60 if ac["enabled"] and ac["intervalMin"] else settings.git_sync_commit_interval
    )
    push_interval = ap["intervalMin"] * 60 if ap["enabled"] and ap["intervalMin"] else settings.git_sync_push_interval
    pull_interval = (
        apull["intervalMin"] * 60 if apull["enabled"] and apull["intervalMin"] else settings.git_sync_pull_interval
    )
    return {
        "commit_message": resolved["commitMessage"],
        "merge_strategy": resolved["mergeStrategy"],
        "pull_on_startup": bool(apull["enabled"] and apull["onStartup"]),
        "pull_before_push": bool(apull["enabled"] and apull["beforePush"]),
        "commit_interval": commit_interval,
        "push_interval": push_interval,
        "pull_interval": pull_interval,
        "auto_push": bool(ap["enabled"] and ap["onCommit"]) or settings.git_sync_auto_push,
        "obsidian_git_detected": bool(cfg),
        "conditions": resolved,
    }


def _render_commit_message(template: str, num_files: int = 0) -> str:
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    return template.replace("{{date}}", stamp).replace("{{numFiles}}", str(num_files)) or "vault sync"


async def _api_headers(client: httpx.AsyncClient, *, force: bool = False) -> dict[str, str]:
    token = await shared_auth.get_auth_token(client, force=force)
    return {"Authorization": f"Bearer {token}"} if token else {}


async def _fetch_link(client: httpx.AsyncClient, vault_id: str = DEFAULT_VAULT_ID) -> dict | None:
    """Ask the API for one vault's git link + resolved auth token."""
    for attempt in range(2):
        try:
            headers = await _api_headers(client, force=attempt > 0)
            r = await client.get(
                f"{settings.api_url}/vault/git/internal/link",
                params={"vault_id": vault_id},
                headers=headers,
                timeout=LINK_FETCH_TIMEOUT,
            )
            if r.status_code == 401:
                continue
            r.raise_for_status()
            return dict(r.json())
        except Exception as exc:
            logger.warning("[git-sync] Link fetch failed: %s", type(exc).__name__)
            return None
    return None


async def _fetch_links(client: httpx.AsyncClient) -> list[dict] | None:
    """Ask the API for EVERY linked vault (#2595) — one sync loop each."""
    for attempt in range(2):
        try:
            headers = await _api_headers(client, force=attempt > 0)
            r = await client.get(
                f"{settings.api_url}/vault/git/internal/links", headers=headers, timeout=LINK_FETCH_TIMEOUT
            )
            if r.status_code == 401:
                continue
            r.raise_for_status()
            data = r.json()
            links = data.get("links") if isinstance(data, dict) else None
            if not isinstance(links, list):
                logger.warning("[git-sync] Unexpected links payload — treating as fetch failure")
                return None
            return links
        except Exception as exc:
            logger.warning("[git-sync] Links fetch failed: %s", type(exc).__name__)
            return None
    return None


async def _report_state(
    client: httpx.AsyncClient,
    git: GitService | None = None,
    *,
    rt: _VaultRuntime | None = None,
) -> None:
    """Push the current sync state to the API (persisted + WS broadcast)."""
    rt = rt or _runtime()
    if git is not None:
        try:
            st = await git.status(upstream=_upstream_ref(rt=rt), remote=rt.remote_name)
            rt.state.update(
                {
                    "branch": st["branch"],
                    "ahead": st["ahead"],
                    "behind": st["behind"],
                    "dirty": st["dirty"],
                }
            )
        except Exception as exc:
            logger.debug("[git-sync] status() failed during report: %s", type(exc).__name__)
    payload = {"vault_id": rt.vault_id, **rt.state}
    try:
        headers = await _api_headers(client)
        await client.post(
            f"{settings.api_url}/vault/git/internal/state", json=payload, headers=headers, timeout=LINK_FETCH_TIMEOUT
        )
    except Exception as exc:
        logger.debug("[git-sync] State report failed: %s", type(exc).__name__)


def _upstream_ref(*, rt: _VaultRuntime | None = None) -> str | None:
    rt = rt or _runtime()
    branch = rt.state.get("branch")
    return f"{rt.remote_name}/{branch}" if branch else None


async def _ensure_repo(
    client: httpx.AsyncClient,
    link: dict,
    *,
    rt: _VaultRuntime | None = None,
) -> GitService | None:
    """Make the vault a working repo for ``link``: pull if already a repo,
    clone into an empty vault, adopt a non-empty one (#768)."""
    rt = rt or _runtime()
    vault = rt.vault_dir()
    git = GitService(str(vault), token=link.get("token"))
    branch = link.get("branch") or settings.git_sync_branch or None
    try:
        if await git.is_repo():
            rt.git = git
            rt.remote_name = await git.resolve_remote(link.get("repo_url"), branch)
            rt.state["branch"] = (
                branch or await git.current_branch() or await git.remote_default_branch(remote=rt.remote_name)
            )
            eff = _effective_settings(vault, rt=rt)
            if eff["pull_on_startup"]:
                await _do_pull(client, git, eff, rt=rt)
        else:
            vault.mkdir(parents=True, exist_ok=True)
            if any(vault.iterdir()):
                logger.info("[git-sync] Vault is not a git repo — adopting linked repo")
                resolved = await git.adopt_existing(link["repo_url"], branch)
                rt.state["branch"] = resolved
            else:
                logger.info("[git-sync] Cloning linked repo into vault")
                await git.clone(link["repo_url"], branch)
                rt.state["branch"] = branch or await git.current_branch() or await git.remote_default_branch()
            rt.remote_name = "origin"  # clone/adopt always create origin
            rt.git = git
            await git.ensure_gitignore()
        return rt.git
    except GitError as exc:
        rt.state["detail"] = exc.detail
        if exc.conflict:
            rt.state["conflict_state"] = "conflict"
        logger.warning("[git-sync] Repo setup failed: %s", exc.detail)
        await _report_state(client, rt.git, rt=rt)
        return rt.git  # keep going — loop can recover once conflicts resolve


async def _do_pull(
    client: httpx.AsyncClient,
    git: GitService,
    eff: dict,
    *,
    report_on_error: bool = True,
    rt: _VaultRuntime | None = None,
) -> bool:
    rt = rt or _runtime()
    ok = False
    conflict = False
    async with rt.op_lock:
        try:
            detail = await git.pull(
                branch=rt.state.get("branch"), strategy=eff["merge_strategy"], remote=rt.remote_name
            )
            rt.state["last_pull_at"] = _now_iso()
            rt.state["detail"] = detail or "pulled"
            if rt.state.get("conflict_state"):
                rt.state["conflict_state"] = None
            ok = True
        except GitError as exc:
            rt.state["detail"] = exc.detail
            if exc.conflict:
                conflict = True
                rt.state["conflict_state"] = "conflict"
                logger.warning("[git-sync] Pull stopped on conflicts — auto-commit and push paused until resolved")
            else:
                logger.warning("[git-sync] Pull failed: %s", exc.detail)
    if ok or conflict or report_on_error:
        await _report_state(client, git, rt=rt)
    return ok


async def _do_commit(
    client: httpx.AsyncClient,
    git: GitService,
    eff: dict,
    *,
    report_on_error: bool = True,
    num_files: int = 0,
    rt: _VaultRuntime | None = None,
) -> bool:
    rt = rt or _runtime()
    async with rt.op_lock:
        if await git.has_conflicts():
            rt.state["conflict_state"] = "conflict"
            rt.pending_change_at = None
            return False
        try:
            sha = await git.commit(_render_commit_message(eff["commit_message"], num_files=num_files))
            rt.pending_change_at = None
            if sha is None:
                return False
            rt.state["last_commit_at"] = _now_iso()
            rt.state["detail"] = f"committed {sha[:7]}"
            logger.info("[git-sync] Committed %s", sha[:7])
        except GitError as exc:
            rt.state["detail"] = exc.detail
            logger.warning("[git-sync] Commit failed: %s", exc.detail)
            if report_on_error:
                await _report_state(client, git, rt=rt)
            return False
    await _report_state(client, git, rt=rt)
    return True


async def _do_push(
    client: httpx.AsyncClient,
    git: GitService,
    *,
    report_on_error: bool = True,
    rt: _VaultRuntime | None = None,
) -> bool:
    rt = rt or _runtime()
    async with rt.op_lock:
        try:
            detail = await git.push(branch=rt.state.get("branch"), remote=rt.remote_name)
            rt.state["last_push_at"] = _now_iso()
            rt.state["detail"] = detail or "pushed"
            logger.info("[git-sync] Pushed")
        except GitError as exc:
            rt.state["detail"] = exc.detail
            logger.warning("[git-sync] Push failed: %s", exc.detail)
            if report_on_error:
                await _report_state(client, git, rt=rt)
            return False
    await _report_state(client, git, rt=rt)
    return True


async def _run_engine_tick(
    client: httpx.AsyncClient,
    git: GitService,
    engine: GitConditionEngine,
    eff: dict,
    *,
    now: float | None = None,
    rt: _VaultRuntime | None = None,
) -> None:
    """Evaluate ``engine`` once and execute any due operations (#772)."""
    rt = rt or _runtime()
    ts = time.monotonic() if now is None else now
    conflict_open = rt.state.get("conflict_state") == "conflict"
    if conflict_open:
        async with rt.op_lock:
            resolved = not await git.has_conflicts()
        if resolved:
            rt.state["conflict_state"] = None
            rt.state["detail"] = "conflict resolved"
            logger.info("[git-sync] Conflict resolved — auto-commit resumed")
            await _report_state(client, git, rt=rt)
            conflict_open = False

    commits_ahead = 0
    ap_cfg = engine.conditions.get("autoPush") or {}
    if not conflict_open and ap_cfg.get("enabled", True) and ap_cfg.get("onCommits") is not None:
        try:
            pre_st = await git.status(upstream=_upstream_ref(rt=rt), remote=rt.remote_name)
            commits_ahead = int(pre_st.get("ahead") or 0)
        except GitError as exc:
            logger.debug("[git-sync] pre-evaluate status() failed: %s", exc.detail)

    ops = engine.evaluate(ts, conflict_open=conflict_open, commits_ahead=commits_ahead)

    if "commit" in ops and engine.mark_started("commit"):
        num_files = engine.pending_changes_count
        prev_detail = rt.state.get("detail")
        rt.state["detail"] = ""
        committed = await _do_commit(client, git, eff, report_on_error=False, num_files=num_files, rt=rt)
        if committed:
            engine.mark_succeeded("commit", committed=True)
            # Re-evaluate push immediately so onCommit / onCommits fire without waiting.
            if "push" not in ops and "push" in engine.evaluate(conflict_open=False):
                ops.append("push")
        elif rt.state.get("conflict_state") == "conflict":
            engine.in_flight.discard("commit")
            await _report_state(client, git, rt=rt)
        elif rt.state.get("detail"):
            # Commit raised GitError — retry once in 60s, then surface via WS.
            if engine.mark_failed("commit"):
                await _report_state(client, git, rt=rt)
        else:
            # Working tree was clean — no error, reset commit timer.
            rt.state["detail"] = prev_detail or ""
            engine.mark_succeeded("commit", committed=False)

    if "pull" in ops and engine.mark_started("pull"):
        pulled = await _do_pull(client, git, eff, report_on_error=False, rt=rt)
        if pulled:
            engine.mark_succeeded("pull")
        elif rt.state.get("conflict_state") == "conflict":
            engine.in_flight.discard("pull")
            engine.last_pull_at = ts
        elif engine.mark_failed("pull"):
            await _report_state(client, git, rt=rt)

    if "push" in ops and rt.state.get("conflict_state") != "conflict" and engine.mark_started("push"):
        try:
            st = await git.status(upstream=_upstream_ref(rt=rt), remote=rt.remote_name)
        except GitError as exc:
            st = None
            logger.debug("[git-sync] status() failed: %s", exc.detail)
        has_commits_to_push = bool(
            st is not None and not st["conflict"] and (st["ahead"] > 0 or engine.pending_commits_count > 0)
        )
        if has_commits_to_push:
            pull_ok = True
            if engine.should_pull_before_push():
                pull_ok = await _do_pull(client, git, eff, report_on_error=False, rt=rt)
                if pull_ok:
                    engine.mark_succeeded("pull")
            if not pull_ok:
                if rt.state.get("conflict_state") == "conflict":
                    # Conflict already surfaced via vault.git.status + notify_git_conflict; do not push.
                    engine.in_flight.discard("push")
                elif engine.mark_failed("push"):
                    await _report_state(client, git, rt=rt)
            else:
                pushed = await _do_push(client, git, report_on_error=False, rt=rt)
                if pushed:
                    engine.mark_succeeded("push")
                elif engine.mark_failed("push"):
                    await _report_state(client, git, rt=rt)
        else:
            engine.mark_succeeded("push")


async def _sync_loop(client: httpx.AsyncClient, git: GitService, *, rt: _VaultRuntime | None = None) -> None:
    """Main loop: condition-driven commits, pulls, pushes, conflict pause (#772)."""
    rt = rt or _runtime()
    vault = rt.vault_dir()
    eff = _effective_settings(vault, rt=rt)
    rt.engine = GitConditionEngine(conditions=eff["conditions"], settle_debounce_sec=SETTLE_DEBOUNCE)
    if rt.pending_change_at is not None:
        rt.engine.last_change_at = rt.pending_change_at

    while not vault_watcher.shutdown_event.is_set():
        # Each iteration proves the loop still advances — record_activity is
        # task-driven (#2306), so /health goes stale when the loop stalls.
        task_status.record_activity("git_sync")
        if rt.reload_event is not None and rt.reload_event.is_set():
            rt.reload_event.clear()
            return  # outer loop re-fetches the link + stored conditions
        eff = _effective_settings(vault, rt=rt)
        rt.engine.update_conditions(eff["conditions"])
        now = time.monotonic()

        await _run_engine_tick(client, git, rt.engine, eff, now=now, rt=rt)

        deadline = rt.engine.next_deadline(time.monotonic())
        delay = max(0.5, deadline - time.monotonic())
        try:
            if rt.wake is not None:
                rt.wake.clear()
                await asyncio.wait_for(rt.wake.wait(), timeout=delay)
            else:
                await asyncio.sleep(delay)
        except TimeoutError:
            pass


async def _vault_lifecycle(client: httpx.AsyncClient, rt: _VaultRuntime, link: dict) -> None:
    """One linked vault's repo setup + sync loop (#2595).

    Returns when the inner loop exits (reload requested or shutdown); the
    outer poller respawns it with the freshest link data.
    """
    try:
        git = await _ensure_repo(client, link, rt=rt)
        if git is None:
            return
        await _report_state(client, git, rt=rt)
        await _sync_loop(client, git, rt=rt)
    except asyncio.CancelledError:
        raise
    except Exception:
        logger.exception("[git-sync] Lifecycle for vault %s crashed — poller will retry", rt.vault_id)


async def watch_git_sync() -> None:
    """Supervised task entry point (#768) — one sync loop per linked vault (#2595)."""
    global _links_wake
    rt0 = _runtime()
    if not settings.git_sync_enabled:
        logger.info("[git-sync] GIT_SYNC_ENABLED is off — git sync disabled")
        rt0.state["enabled"] = False
        return
    rt0.state["enabled"] = True
    rt0.wake = asyncio.Event()
    rt0.reload_event = asyncio.Event()
    _links_wake = asyncio.Event()
    vault_watcher.register_vault_event_listener(_on_vault_change)
    logger.info("[git-sync] Vault git sync enabled")

    async with httpx.AsyncClient(timeout=LINK_FETCH_TIMEOUT) as client:
        while not vault_watcher.shutdown_event.is_set():
            task_status.record_activity("git_sync")  # #2306 — loop progress
            links = await _fetch_links(client)
            if links is not None:
                wanted = {
                    link["vault_id"]: link for link in links if _vault_dir_for_id(str(link.get("vault_id") or ""))
                }
                # Retire loops whose link disappeared.
                for vid, rt in list(_runtimes.items()):
                    if vid not in wanted:
                        rt.state["linked"] = False
                        if rt.reload_event is not None:
                            rt.reload_event.set()
                        if rt.wake is not None:
                            rt.wake.set()
                for vid, link in wanted.items():
                    rt = _runtime_for_id(vid)
                    rt.link = link
                    rt.state["linked"] = True
                    if rt.wake is None:
                        rt.wake = asyncio.Event()
                    if rt.reload_event is None:
                        rt.reload_event = asyncio.Event()
                    if rt.task is None or rt.task.done():
                        rt.task = asyncio.create_task(_vault_lifecycle(client, rt, link), name=f"git_sync_{vid}")
            # Poll again on interval, or immediately when a link edit lands.
            if _links_wake is not None:
                _links_wake.clear()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(
                    _links_wake.wait() if _links_wake is not None else asyncio.sleep(3600),
                    timeout=settings.git_sync_link_poll_interval,
                )


# ── Manual triggers (metrics_server endpoints, run on the main loop) ────


async def status_snapshot(vault_id: str = DEFAULT_VAULT_ID) -> dict:
    """Current sync state for ``GET /git/status``; enriches with a live
    ``git status`` and next-scheduled-op preview when a repo is present.

    ``vault_id`` selects the tenancy vault (#2595) — the API forwards the
    caller-scoped id as a query param.
    """
    rt = _runtime_for_id(vault_id)
    snapshot = dict(rt.state)
    vault = rt.vault_dir()
    eff = _effective_settings(vault, rt=rt)
    snapshot["obsidian_git_detected"] = eff["obsidian_git_detected"]
    if rt.engine is not None:
        snapshot["schedule"] = rt.engine.next_schedule()
    else:
        ac = eff["conditions"]["autoCommit"]
        ap = eff["conditions"]["autoPush"]
        snapshot["schedule"] = {
            "next_commit_in_sec": ac["intervalMin"] * 60 if ac["enabled"] and ac["intervalMin"] else None,
            "next_push_in_sec": ap["intervalMin"] * 60 if ap["enabled"] and ap["intervalMin"] else None,
            "pending_changes": 0,
            "pending_commits": 0,
        }
    git = rt.git or GitService(str(vault), token=(rt.link or {}).get("token"))
    if await git.is_repo():
        try:
            st = await git.status(upstream=_upstream_ref(rt=rt), remote=rt.remote_name)
            snapshot.update(
                {
                    "branch": st["branch"],
                    "ahead": st["ahead"],
                    "behind": st["behind"],
                    "dirty": st["dirty"],
                    "conflict_state": "conflict" if st["conflict"] else rt.state.get("conflict_state"),
                }
            )
        except GitError:
            pass
    return snapshot


async def _manual_op(op: str, message: str | None = None, *, vault_id: str = DEFAULT_VAULT_ID) -> dict:
    """Shared path for the manual pull/push/commit HTTP endpoints (bypasses conditions)."""
    rt = _runtime_for_id(vault_id)
    if not settings.git_sync_enabled:
        return {"ok": False, "detail": "git sync disabled (GIT_SYNC_ENABLED=false)", "lastSync": rt.state}
    async with httpx.AsyncClient(timeout=LINK_FETCH_TIMEOUT) as client:
        link = await _fetch_link(client, rt.vault_id)
        if link is None:
            return {"ok": False, "detail": "vault git link lookup failed", "lastSync": rt.state}
        rt.link = link
        if not link.get("linked"):
            rt.state["linked"] = False
            return {"ok": False, "detail": "no vault git link configured", "lastSync": rt.state}
        rt.state["linked"] = True
        vault = rt.vault_dir()
        git = rt.git or GitService(str(vault), token=link.get("token"))
        rt.remote_name = await git.resolve_remote(link.get("repo_url"), link.get("branch"))
        if not await git.is_repo():
            return {"ok": False, "detail": "vault is not a git repo", "lastSync": rt.state}
        eff = _effective_settings(vault, rt=rt)
        if op == "pull":
            if await _do_pull(client, git, eff, rt=rt) and rt.engine is not None:
                rt.engine.mark_succeeded("pull")
        elif op == "push":
            if await _do_push(client, git, rt=rt) and rt.engine is not None:
                rt.engine.mark_succeeded("push")
        elif op == "commit":
            rt.pending_change_at = time.monotonic()
            if (
                await _do_commit(client, git, {**eff, "commit_message": message or eff["commit_message"]}, rt=rt)
                and rt.engine is not None
            ):
                rt.engine.mark_succeeded("commit")
    return {
        "ok": rt.state.get("conflict_state") is None,
        "detail": rt.state.get("detail") or "",
        "lastSync": dict(rt.state),
    }


async def manual_pull(vault_id: str = DEFAULT_VAULT_ID) -> dict:
    return await _manual_op("pull", vault_id=vault_id)


async def manual_push(vault_id: str = DEFAULT_VAULT_ID) -> dict:
    return await _manual_op("push", vault_id=vault_id)


async def manual_commit(message: str | None = None, vault_id: str = DEFAULT_VAULT_ID) -> dict:
    return await _manual_op("commit", message, vault_id=vault_id)


async def manual_init_repo(
    repo_url: str,
    branch: str = "main",
    *,
    commit_message: str = "Initial commit from Joidy",
    auto_push: bool = True,
    token: str | None = None,
    vault_id: str = DEFAULT_VAULT_ID,
) -> dict:
    """One-click vault repo initialization triggered by the API (#770).

    Serialized behind the vault's ``op_lock`` so it never interleaves with
    background git sync. Works even if ``GIT_SYNC_ENABLED`` is off because
    this is an explicit user-initiated action. ``vault_id`` selects the
    tenancy root to initialize (#2595).
    """
    rt = _runtime_for_id(vault_id)
    vault = rt.vault_dir()
    git = GitService(str(vault), token=token)
    async with rt.op_lock:
        result = await git.init_vault_repo(
            repo_url,
            branch=branch,
            commit_message=commit_message,
            auto_push=auto_push,
        )
        if result.get("ok"):
            rt.git = git
            rt.remote_name = result.get("remote") or "origin"
            rt.state["branch"] = result.get("branch") or branch
            rt.state["detail"] = result.get("detail") or ""
            now = _now_iso()
            if result.get("commitSha"):
                rt.state["last_commit_at"] = now
            if result.get("pushed"):
                rt.state["last_push_at"] = now
    return result


# ── Canonical default-vault globals (#2595) ─────────────────────────────
#
# Pre-#2595 this module kept its whole sync state in module globals
# (``_state``, ``_git``, ``_link``, ``_engine``, ``_remote_name``,
# ``_pending_change_at``, ``_obsidian_cfg*``, ``_wake``, ``_reload_event``,
# ``_op_lock``). Those names now live on the ``default`` ``_VaultRuntime``;
# this module subclass transparently reads/writes them there so existing
# call sites and tests keep working without a compat shim per name.


class _RuntimeModule(types.ModuleType):
    _PROXIED_FIELDS = {
        "_state": "state",
        "_git": "git",
        "_link": "link",
        "_engine": "engine",
        "_remote_name": "remote_name",
        "_pending_change_at": "pending_change_at",
        "_obsidian_cfg": "obsidian_cfg",
        "_obsidian_cfg_mtime": "obsidian_cfg_mtime",
        "_wake": "wake",
        "_reload_event": "reload_event",
        "_op_lock": "op_lock",
    }

    def __getattr__(self, name: str) -> Any:
        field = self._PROXIED_FIELDS.get(name)
        if field is None:
            raise AttributeError(f"module {self.__name__!r} has no attribute {name!r}")
        return getattr(_runtime(), field)

    def __setattr__(self, name: str, value: Any) -> None:
        field = self._PROXIED_FIELDS.get(name)
        if field is not None:
            setattr(_runtime(), field, value)
        else:
            super().__setattr__(name, value)


sys.modules[__name__].__class__ = _RuntimeModule
