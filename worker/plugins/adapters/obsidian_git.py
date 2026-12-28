# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Bridge adapter for the ``obsidian-git`` Obsidian plugin (#767).

Reads ``.obsidian/plugins/obsidian-git/data.json`` and exposes a
normalized configuration object for the worker's git-sync logic.
UI-only keys (such as ``showStatusBar``) and unknown keys are ignored.

Reference: https://github.com/Vinzent03/obsidian-git/blob/master/src/types.ts
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, ClassVar, Literal

from plugins.registry import PluginAdapter

SyncMethod = Literal["merge", "rebase"]

DEFAULT_COMMIT_MESSAGE = "vault backup: {{date}}"


def _non_negative_int(value: Any, default: int = 0) -> int:
    """Coerce a raw JSON value to a non-negative int, ignoring bools."""
    if isinstance(value, bool) or value is None:
        return default
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    return max(0, parsed)


def _optional_bool(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    return default


def _optional_str(value: Any) -> str | None:
    if isinstance(value, str):
        stripped = value.strip()
        return stripped or None
    return None


@dataclass(frozen=True)
class ObsidianGitConfig:
    """Normalized ``obsidian-git`` settings consumed by Joidy's git sync."""

    auto_pull: bool = False
    auto_pull_interval_min: int = 0
    auto_commit: bool = False
    auto_commit_interval_min: int = 0
    commit_message: str = DEFAULT_COMMIT_MESSAGE
    pull_on_startup: bool = False
    sync_method: SyncMethod = "merge"

    # Additional optional obsidian-git fields preserved for worker git ops.
    auto_push: bool = False
    auto_push_interval_min: int = 0
    pull_before_push: bool = False
    git_path: str | None = None
    custom_message: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """Return the canonical normalized schema for ``obsidian-git``."""
        return {
            "autoPull": self.auto_pull,
            "autoPullIntervalMin": self.auto_pull_interval_min,
            "autoCommit": self.auto_commit,
            "autoCommitIntervalMin": self.auto_commit_interval_min,
            "commitMessage": self.commit_message,
            "pullOnStartup": self.pull_on_startup,
            "syncMethod": self.sync_method,
        }


class ObsidianGitAdapter(PluginAdapter):
    """Adapter for ``obsidian-git`` (https://github.com/Vinzent03/obsidian-git)."""

    plugin_id: ClassVar[str] = "obsidian-git"

    def parse_config(self, raw_config: dict[str, Any]) -> ObsidianGitConfig:
        """Normalize raw ``obsidian-git`` ``data.json`` into :class:`ObsidianGitConfig`.

        Missing, null, or mistyped fields fall back to safe off/default values.
        UI-only fields like ``showStatusBar`` are ignored.
        """
        raw = raw_config if isinstance(raw_config, dict) else {}

        auto_pull_min = _non_negative_int(raw.get("autoPullInterval"), 0)
        auto_commit_min = _non_negative_int(raw.get("autoSaveInterval"), 0)
        auto_push_min = _non_negative_int(raw.get("autoPushInterval"), 0)

        custom_msg = _optional_str(raw.get("customMessage"))
        commit_msg = _optional_str(raw.get("commitMessage")) or custom_msg or DEFAULT_COMMIT_MESSAGE

        # Upstream obsidian-git uses ``autoPullOnBoot``; Joidy #768 also
        # accepts ``pullUpdatesOnStartup``. Support both, defaulting to False.
        if "pullUpdatesOnStartup" in raw:
            pull_on_startup = _optional_bool(raw.get("pullUpdatesOnStartup"), False)
        elif "autoPullOnBoot" in raw:
            pull_on_startup = _optional_bool(raw.get("autoPullOnBoot"), False)
        else:
            pull_on_startup = False

        raw_sync = raw.get("syncMethod")
        sync_method: SyncMethod = "rebase" if isinstance(raw_sync, str) and raw_sync.strip() == "rebase" else "merge"

        auto_push = _optional_bool(raw.get("autoPush"), False)
        pull_before_push = _optional_bool(raw.get("pullBeforePush"), False)
        git_path = _optional_str(raw.get("gitPath"))

        return ObsidianGitConfig(
            auto_pull=auto_pull_min > 0,
            auto_pull_interval_min=auto_pull_min,
            auto_commit=auto_commit_min > 0,
            auto_commit_interval_min=auto_commit_min,
            commit_message=commit_msg,
            pull_on_startup=pull_on_startup,
            sync_method=sync_method,
            auto_push=auto_push,
            auto_push_interval_min=auto_push_min,
            pull_before_push=pull_before_push,
            git_path=git_path,
            custom_message=custom_msg,
        )
