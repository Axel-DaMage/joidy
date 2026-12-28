"""Configurable trigger engine for Vault Git Sync (#772).

Evaluates time-, event-, and threshold-based conditions for automated
commit, push, and pull operations:

- Precedence: explicit user-set values > obsidian-git ``data.json`` >
  stored conditions > defaults. Setting ``IGNORE_OBSIDIAN_GIT_CONFIG`` (env
  or ``ignoreObsidianGitConfig`` in stored conditions) disables plugin
  overrides altogether.
- Disabled representation: ``enabled: false`` (never ``0``).
- Independent timers/counters: a commit resets only the commit timer and
  changed-file counter; a push resets only the push timer and pending-commit
  counter; a pull resets only the pull timer.
- Retry policy: a failed operation schedules a single retry after 60 seconds;
  if the retry also fails, the caller surfaces the failure via
  ``vault.git.status`` WebSocket state report.
- Deduplication: simultaneous matching triggers for the same operation
  collapse to a single scheduled git operation, and in-flight operations are
  never double-scheduled.
"""

from __future__ import annotations

import copy
import time
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_SETTLE_DEBOUNCE_SEC = 5.0
RETRY_DELAY_SEC = 60.0


def _sec_to_min(sec: int) -> int | float | None:
    if sec <= 0:
        return None
    return (sec // 60) if sec % 60 == 0 else (sec / 60)


def default_conditions(
    *,
    commit_interval_sec: int = 900,
    push_interval_sec: int = 3600,
    pull_interval_sec: int = 0,
    auto_push: bool = False,
    pull_on_startup: bool = True,
    merge_strategy: str = "merge",
) -> dict:
    """Return a fresh copy of the default ``GitSyncConditions`` dict (#772)."""
    return {
        "autoCommit": {
            "enabled": True,
            "intervalMin": _sec_to_min(commit_interval_sec),
            "onChanges": 5,
            "onSave": False,
            "onIdleSec": None,
        },
        "autoPush": {
            "enabled": True,
            "intervalMin": _sec_to_min(push_interval_sec),
            "onCommit": auto_push,
            "onCommits": None,
        },
        "autoPull": {
            "enabled": True,
            "intervalMin": _sec_to_min(pull_interval_sec),
            "onStartup": pull_on_startup,
            "beforePush": True,
        },
        "commitMessage": "vault sync: {{date}}",
        "ignoreObsidianGitConfig": False,
        "mergeStrategy": "rebase" if merge_strategy == "rebase" else "merge",
    }


def _positive_int(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int) and value > 0:
        return value
    if isinstance(value, str):
        try:
            parsed = int(value)
            return parsed if parsed > 0 else None
        except ValueError:
            return None
    return None


def resolve_conditions(
    stored: dict | None = None,
    explicit_fields: Iterable[str] | None = None,
    obsidian_cfg: dict | None = None,
    *,
    ignore_obsidian_env: bool = False,
    commit_interval_sec_default: int = 900,
    push_interval_sec_default: int = 3600,
    pull_interval_sec_default: int = 0,
    auto_push_default: bool = False,
    pull_on_startup_default: bool = True,
    merge_strategy_default: str = "merge",
) -> dict:
    """Merge defaults, stored conditions, obsidian-git plugin config, and
    explicit user-set overrides.

    Precedence (highest to lowest):
      1. Explicit user-set fields (``explicit_fields`` from ``PUT /vault/git/conditions``)
      2. obsidian-git ``data.json`` (unless ``ignore_obsidian_env`` or
         ``ignoreObsidianGitConfig`` is True)
      3. Stored conditions (when ``explicit_fields`` is omitted) / worker env defaults
      4. Built-in defaults
    """
    eff = default_conditions(
        commit_interval_sec=commit_interval_sec_default,
        push_interval_sec=push_interval_sec_default,
        pull_interval_sec=pull_interval_sec_default,
        auto_push=auto_push_default,
        pull_on_startup=pull_on_startup_default,
        merge_strategy=merge_strategy_default,
    )
    has_explicit_list = explicit_fields is not None
    explicit = set(explicit_fields or ())

    # Layer 1: stored conditions over env/built-in defaults.
    # When ``explicit_fields`` is supplied (from the API link payload), apply
    # only user-explicit keys so unedited API defaults never clobber worker env
    # settings.
    if isinstance(stored, dict):
        for section in ("autoCommit", "autoPush", "autoPull"):
            sub = stored.get(section)
            if isinstance(sub, dict):
                for key, val in sub.items():
                    if key in eff[section] and (not has_explicit_list or f"{section}.{key}" in explicit):
                        eff[section][key] = val
        if (
            isinstance(stored.get("commitMessage"), str)
            and stored["commitMessage"].strip()
            and (not has_explicit_list or "commitMessage" in explicit)
        ):
            eff["commitMessage"] = stored["commitMessage"]
        if isinstance(stored.get("ignoreObsidianGitConfig"), bool) and (
            not has_explicit_list or "ignoreObsidianGitConfig" in explicit
        ):
            eff["ignoreObsidianGitConfig"] = stored["ignoreObsidianGitConfig"]

    # Layer 2: obsidian-git data.json overrides unless disabled or explicitly set by user.
    ignore_plugin = ignore_obsidian_env or bool(eff["ignoreObsidianGitConfig"])
    if not ignore_plugin and isinstance(obsidian_cfg, dict) and obsidian_cfg:
        auto_save_min = _positive_int(obsidian_cfg.get("autoSaveInterval"))
        if auto_save_min is not None and "autoCommit.intervalMin" not in explicit:
            eff["autoCommit"]["intervalMin"] = auto_save_min

        auto_push_min = _positive_int(obsidian_cfg.get("autoPushInterval"))
        if auto_push_min is not None and "autoPush.intervalMin" not in explicit:
            eff["autoPush"]["intervalMin"] = auto_push_min

        auto_pull_min = _positive_int(obsidian_cfg.get("autoPullInterval"))
        if auto_pull_min is not None and "autoPull.intervalMin" not in explicit:
            eff["autoPull"]["intervalMin"] = auto_pull_min

        if "autoPush" in obsidian_cfg and isinstance(obsidian_cfg["autoPush"], bool):
            if "autoPush.onCommit" not in explicit:
                eff["autoPush"]["onCommit"] = obsidian_cfg["autoPush"]

        if "pullUpdatesOnStartup" in obsidian_cfg and isinstance(obsidian_cfg["pullUpdatesOnStartup"], bool):
            if "autoPull.onStartup" not in explicit:
                eff["autoPull"]["onStartup"] = obsidian_cfg["pullUpdatesOnStartup"]

        if "pullBeforePush" in obsidian_cfg and isinstance(obsidian_cfg["pullBeforePush"], bool):
            if "autoPull.beforePush" not in explicit:
                eff["autoPull"]["beforePush"] = obsidian_cfg["pullBeforePush"]

        plugin_msg = obsidian_cfg.get("commitMessage")
        if isinstance(plugin_msg, str) and plugin_msg.strip() and "commitMessage" not in explicit:
            eff["commitMessage"] = plugin_msg

        sync_method = obsidian_cfg.get("syncMethod")
        if isinstance(sync_method, str) and sync_method in ("merge", "rebase"):
            eff["mergeStrategy"] = sync_method

    return eff


@dataclass
class _RetrySlot:
    retry_at: float | None = None
    in_retry: bool = False


@dataclass
class GitConditionEngine:
    """Pure-state condition evaluator for automated vault git sync (#772)."""

    conditions: dict = field(default_factory=default_conditions)
    settle_debounce_sec: float = DEFAULT_SETTLE_DEBOUNCE_SEC
    retry_delay_sec: float = RETRY_DELAY_SEC
    now_fn: object = field(default=time.monotonic, repr=False)

    last_commit_at: float = field(default=0.0)
    last_push_at: float = field(default=0.0)
    last_pull_at: float = field(default=0.0)
    last_change_at: float | None = field(default=None)
    changed_files: set[str] = field(default_factory=set)
    _file_change_ts: dict[str, float] = field(default_factory=dict)
    _commit_started_at: float | None = field(default=None)
    pending_commits_count: int = field(default=0)
    _last_seen_ahead: int = field(default=0)
    _failed_push_ahead: int = field(default=0)
    in_flight: set[str] = field(default_factory=set)
    _retries: dict[str, _RetrySlot] = field(
        default_factory=lambda: {
            "commit": _RetrySlot(),
            "push": _RetrySlot(),
            "pull": _RetrySlot(),
        }
    )

    def __post_init__(self) -> None:
        now = self._now()
        if self.last_commit_at == 0.0:
            self.last_commit_at = now
        if self.last_push_at == 0.0:
            self.last_push_at = now
        if self.last_pull_at == 0.0:
            self.last_pull_at = now

    def _now(self) -> float:
        fn = self.now_fn
        return float(fn()) if callable(fn) else time.monotonic()

    @property
    def pending_changes_count(self) -> int:
        return len(self.changed_files)

    def update_conditions(self, conditions: dict) -> None:
        self.conditions = copy.deepcopy(conditions)

    def record_file_change(self, path: str, *, now: float | None = None) -> bool:
        """Record a vault file change event; ignores ``.git/`` internal paths."""
        if ".git" in Path(path).parts:
            return False
        ts = self._now() if now is None else now
        key = str(path)
        self.changed_files.add(key)
        self._file_change_ts[key] = ts
        self.last_change_at = ts
        return True

    def mark_started(self, op: str, *, now: float | None = None) -> bool:
        """Mark ``op`` in-flight; returns False if already running (dedupe)."""
        if op in self.in_flight:
            return False
        self.in_flight.add(op)
        if op == "commit":
            self._commit_started_at = self._now() if now is None else now
        slot = self._retries.get(op)
        if slot is not None and slot.retry_at is not None:
            slot.retry_at = None
            slot.in_retry = True
        return True

    def mark_succeeded(self, op: str, *, now: float | None = None, committed: bool = True) -> None:
        """Reset only ``op``'s own timer/counter and clear its retry slot."""
        ts = self._now() if now is None else now
        self.in_flight.discard(op)
        if op in self._retries:
            self._retries[op] = _RetrySlot()
        if op == "commit":
            self.last_commit_at = ts
            started = self._commit_started_at
            self._commit_started_at = None
            if started is not None:
                kept = {p for p in self.changed_files if self._file_change_ts.get(p, -1.0) > started}
                self.changed_files = kept
                self._file_change_ts = {p: self._file_change_ts[p] for p in kept}
                self.last_change_at = max(self._file_change_ts.values(), default=None)
            else:
                self.changed_files.clear()
                self._file_change_ts.clear()
                self.last_change_at = None
            if committed:
                self.pending_commits_count += 1
        elif op == "push":
            self.last_push_at = ts
            self.pending_commits_count = 0
            self._failed_push_ahead = 0
        elif op == "pull":
            self.last_pull_at = ts

    def mark_failed(self, op: str, *, now: float | None = None) -> bool:
        """Record a failed git op.

        Returns True if the caller should surface the failure now (the single
        60s retry already ran and failed). Returns False when a single retry
        has been scheduled in ``retry_delay_sec`` seconds.
        """
        ts = self._now() if now is None else now
        self.in_flight.discard(op)
        slot = self._retries.setdefault(op, _RetrySlot())
        if not slot.in_retry:
            slot.retry_at = ts + self.retry_delay_sec
            return False
        # Retry already ran and failed — reset slot, consume the overdue
        # trigger cycle so the engine waits for a new trigger/interval instead
        # of tight-looping, and surface the failure.
        self._retries[op] = _RetrySlot()
        if op == "commit":
            self.last_commit_at = ts
            self._commit_started_at = None
            self.changed_files.clear()
            self._file_change_ts.clear()
            self.last_change_at = None
        elif op == "push":
            self.last_push_at = ts
            self.pending_commits_count = 0
            self._failed_push_ahead = self._last_seen_ahead
        elif op == "pull":
            self.last_pull_at = ts
        return True

    def _commit_due(self, now: float, *, conflict_open: bool) -> bool:
        if conflict_open or "commit" in self.in_flight:
            return False
        slot = self._retries["commit"]
        if slot.retry_at is not None:
            return now >= slot.retry_at

        ac = self.conditions.get("autoCommit") or {}
        if not ac.get("enabled", True):
            return False
        if self.last_change_at is None and self.pending_changes_count == 0:
            return False

        # Threshold trigger: commit when N unique files changed.
        on_changes = ac.get("onChanges")
        if on_changes is not None and self.pending_changes_count >= on_changes:
            return True

        if self.last_change_at is None:
            return False

        # Event trigger: debounced save.
        if ac.get("onSave") and (now - self.last_change_at) >= self.settle_debounce_sec:
            return True

        # Event trigger: explicit idle seconds.
        on_idle_sec = ac.get("onIdleSec")
        if on_idle_sec is not None and (now - self.last_change_at) >= on_idle_sec:
            return True

        # Time trigger: interval (minutes) + settle debounce.
        interval_min = ac.get("intervalMin")
        if (
            interval_min is not None
            and (now - self.last_commit_at) >= interval_min * 60
            and (now - self.last_change_at) >= self.settle_debounce_sec
        ):
            return True

        return False

    def _pull_due(self, now: float, *, conflict_open: bool = False) -> bool:
        if conflict_open or "pull" in self.in_flight:
            return False
        slot = self._retries["pull"]
        if slot.retry_at is not None:
            return now >= slot.retry_at

        ap = self.conditions.get("autoPull") or {}
        if not ap.get("enabled", True):
            return False
        interval_min = ap.get("intervalMin")
        return interval_min is not None and (now - self.last_pull_at) >= interval_min * 60

    def _push_due(self, now: float, *, conflict_open: bool, commits_ahead: int = 0) -> bool:
        if conflict_open or "push" in self.in_flight:
            return False
        slot = self._retries["push"]
        if slot.retry_at is not None:
            return now >= slot.retry_at

        ap = self.conditions.get("autoPush") or {}
        if not ap.get("enabled", True):
            return False

        self._last_seen_ahead = commits_ahead
        if commits_ahead < self._failed_push_ahead:
            self._failed_push_ahead = commits_ahead
        unconsumed_ahead = max(0, commits_ahead - self._failed_push_ahead)
        total_pending = max(self.pending_commits_count, unconsumed_ahead)

        # Event trigger: push immediately after commit.
        if ap.get("onCommit") and self.pending_commits_count > 0:
            return True

        # Threshold trigger: push after N accumulated commits.
        on_commits = ap.get("onCommits")
        if on_commits is not None and total_pending >= on_commits:
            return True

        # Time trigger: periodic push interval.
        interval_min = ap.get("intervalMin")
        if interval_min is not None and (now - self.last_push_at) >= interval_min * 60:
            return True

        return False

    def evaluate(
        self,
        now: float | None = None,
        *,
        conflict_open: bool = False,
        commits_ahead: int = 0,
    ) -> list[str]:
        """Return a deduplicated ordered list of due operations (``commit``, ``pull``, ``push``)."""
        ts = self._now() if now is None else now
        ops: list[str] = []
        if self._commit_due(ts, conflict_open=conflict_open):
            ops.append("commit")
        if self._pull_due(ts, conflict_open=conflict_open):
            ops.append("pull")
        if self._push_due(ts, conflict_open=conflict_open, commits_ahead=commits_ahead):
            ops.append("push")
        return ops

    def should_pull_before_push(self) -> bool:
        ap = self.conditions.get("autoPull") or {}
        return bool(ap.get("enabled", True) and ap.get("beforePush", True))

    def should_pull_on_startup(self) -> bool:
        ap = self.conditions.get("autoPull") or {}
        return bool(ap.get("enabled", True) and ap.get("onStartup", True))

    def next_schedule(self, now: float | None = None) -> dict:
        """Compute live preview metadata for Settings UI (#772)."""
        ts = self._now() if now is None else now
        ac = self.conditions.get("autoCommit") or {}
        ap = self.conditions.get("autoPush") or {}

        next_commit_sec: int | None = None
        if ac.get("enabled", True):
            candidates: list[float] = []
            if self._retries["commit"].retry_at is not None:
                candidates.append(max(0.0, self._retries["commit"].retry_at - ts))
            interval_min = ac.get("intervalMin")
            if interval_min is not None:
                candidates.append(max(0.0, (self.last_commit_at + interval_min * 60) - ts))
            if self.last_change_at is not None:
                if ac.get("onSave"):
                    candidates.append(max(0.0, (self.last_change_at + self.settle_debounce_sec) - ts))
                on_idle_sec = ac.get("onIdleSec")
                if on_idle_sec is not None:
                    candidates.append(max(0.0, (self.last_change_at + on_idle_sec) - ts))
            if candidates:
                next_commit_sec = int(round(min(candidates)))

        next_push_sec: int | None = None
        if ap.get("enabled", True):
            push_candidates: list[float] = []
            if self._retries["push"].retry_at is not None:
                push_candidates.append(max(0.0, self._retries["push"].retry_at - ts))
            interval_min = ap.get("intervalMin")
            if interval_min is not None:
                push_candidates.append(max(0.0, (self.last_push_at + interval_min * 60) - ts))
            if push_candidates:
                next_push_sec = int(round(min(push_candidates)))

        return {
            "next_commit_in_sec": next_commit_sec,
            "next_push_in_sec": next_push_sec,
            "pending_changes": self.pending_changes_count,
            "pending_commits": self.pending_commits_count,
        }

    def next_deadline(self, now: float | None = None) -> float:
        """Earliest monotonic timestamp when the sync loop should wake next."""
        ts = self._now() if now is None else now
        deadlines = [ts + 1.0]

        for slot in self._retries.values():
            if slot.retry_at is not None:
                deadlines.append(slot.retry_at)

        ac = self.conditions.get("autoCommit") or {}
        if ac.get("enabled", True) and self.last_change_at is not None:
            if ac.get("onSave"):
                deadlines.append(self.last_change_at + self.settle_debounce_sec)
            if ac.get("onIdleSec") is not None:
                deadlines.append(self.last_change_at + ac["onIdleSec"])
            if ac.get("intervalMin") is not None:
                deadlines.append(
                    max(
                        self.last_commit_at + ac["intervalMin"] * 60,
                        self.last_change_at + self.settle_debounce_sec,
                    )
                )

        apull = self.conditions.get("autoPull") or {}
        if apull.get("enabled", True) and apull.get("intervalMin") is not None:
            deadlines.append(self.last_pull_at + apull["intervalMin"] * 60)

        apush = self.conditions.get("autoPush") or {}
        if apush.get("enabled", True) and apush.get("intervalMin") is not None:
            deadlines.append(self.last_push_at + apush["intervalMin"] * 60)

        return min(deadlines)
