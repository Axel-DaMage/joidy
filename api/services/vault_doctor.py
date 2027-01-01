"""Vault doctor — validate the configured vault against the Joidy vault
format spec (``docs/vault-format.md``, #2496).

Read-only health report powering ``GET /vault/doctor`` and ``joidy vault
doctor``:

- configured managed-folder names must resolve (inbox / objectives /
  daily / skills / learning notes — a name that fails validation falls
  back to its default and is reported);
- managed-marker conventions must hold — no ``joidy:begin``/``joidy:end``
  sections without a ``joidy_managed``/``joidy_generated`` marker, no
  unbalanced section markers, and no Joidy markers outside the resolved
  managed folders;
- the watcher-importable file set is counted under the same rules the
  vault watcher applies (``*.md`` only, no hidden/dot-dir segments, no
  symlinks, regular files under the size cap, ``joidy_generated`` files
  excluded from import).
"""

import logging
import os
from pathlib import Path
from typing import Any

from config import settings
from repositories import ConfigRepository
from services.inbox_service import (
    DEFAULT_INBOX_FOLDER,
    _inbox_config_key,
    get_inbox_folder,
)
from services.joidy_vault_writer import (
    _SECTION_BEGIN,
    _SECTION_END,
    DAILY_DIR,
    OBJECTIVES_DIR,
    _split_frontmatter,
    get_vault_path,
    validate_managed_folder,
)
from services.learn_vault_service import (
    DEFAULT_LEARN_FOLDER,
    _learn_config_key,
    get_learn_folder,
)
from services.vault_paths import get_effective_vault_path, resolve_confined_source_path
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

# Mirrors ``worker/config.py`` ``max_note_file_size`` — files over the cap
# are never imported by the watcher (``_read_vault_file`` refuses them).
MAX_IMPORTABLE_FILE_BYTES = 5 * 1024 * 1024

# Bound on the issue list so a pathological vault cannot produce an
# unbounded response; ``issue_count`` still reports the true total.
_MAX_ISSUES = 200

_DEFAULT_SKILLS_FOLDER = "Habilidades"

STATUS_OK = "ok"
STATUS_WARN = "warn"
STATUS_NO_VAULT = "no_vault"


def _issue(issues: list[dict], code: str, detail: str, path: str | None = None) -> None:
    if len(issues) >= _MAX_ISSUES:
        return
    issues.append({"severity": STATUS_WARN, "code": code, "path": path, "detail": detail})


def _folder_entries(db: Session, vault_root: str | None, user_id: int | None = 1) -> list[dict[str, Any]]:
    """Resolve each configured managed folder and flag invalid settings.

    ``configured`` is the raw stored value (``None`` = unset → the default
    applies); ``resolved`` is the effective vault-relative path after
    validation/fallback. ``valid`` is False when the raw value was rejected
    and the default is in effect instead.
    """

    def env_folder(raw: str | None, default: str) -> tuple[str | None, str, bool]:
        resolved = validate_managed_folder(raw, default)
        clean = (raw or "").strip() or default
        return (raw or None), resolved, resolved == clean

    folders: list[tuple[str, str, str | None, str, bool]] = []

    inbox_key = _inbox_config_key(user_id)
    inbox_raw = ConfigRepository(db).get(inbox_key)
    inbox_resolved = get_inbox_folder(db, user_id)
    inbox_clean = (inbox_raw or "").strip() or DEFAULT_INBOX_FOLDER
    folders.append(
        (
            "inbox",
            f"system_config:{inbox_key}",
            inbox_raw or None,
            inbox_resolved,
            inbox_resolved == inbox_clean,
        )
    )
    # Learning-notes folder (#2717): DB-backed like the inbox — its key is
    # per-user (#2595) so each tenancy root validates its own folder.
    learn_key = _learn_config_key(user_id)
    learn_raw = ConfigRepository(db).get(learn_key)
    learn_resolved = get_learn_folder(db, user_id)
    learn_clean = (learn_raw or "").strip() or DEFAULT_LEARN_FOLDER
    folders.append(
        (
            "learn",
            f"system_config:{learn_key}",
            learn_raw or None,
            learn_resolved,
            learn_resolved == learn_clean,
        )
    )
    for name, setting, raw, default in (
        ("objectives", "VAULT_OBJECTIVES_FOLDER", settings.vault_objectives_folder, OBJECTIVES_DIR),
        ("daily", "DAILY_NOTES_FOLDER", settings.daily_notes_folder, DAILY_DIR),
        ("skills", "VAULT_SKILLS_FOLDER", settings.vault_skills_folder, _DEFAULT_SKILLS_FOLDER),
    ):
        configured, resolved, valid = env_folder(raw, default)
        folders.append((name, setting, configured, resolved, valid))

    entries: list[dict[str, Any]] = []
    for name, setting, configured, resolved, valid in folders:
        exists = False
        if vault_root is not None:
            resolved_abs = resolve_confined_source_path(
                os.path.join(vault_root, resolved), require_markdown=False, user_id=user_id
            )
            exists = resolved_abs is not None and os.path.isdir(resolved_abs)
        entries.append(
            {
                "name": name,
                "setting": setting,
                "configured": configured,
                "resolved": resolved,
                "valid": valid,
                "exists": exists,
            }
        )
    return entries


def _scan_vault_files(vault_root: str, managed_dirs: list[str]) -> tuple[dict[str, int], list[dict], int]:
    """Walk the vault and classify every ``*.md`` under watcher rules.

    Returns ``(counts, issues, issue_count)``. ``managed_dirs`` are the
    resolved vault-relative managed folders — Joidy markers outside them
    are flagged as orphans.
    """
    counts = {
        "markdown_total": 0,
        "watcher_importable": 0,
        "skipped_hidden": 0,
        "skipped_symlink": 0,
        "skipped_non_regular": 0,
        "skipped_oversized": 0,
        "skipped_generated": 0,
        "managed": 0,
        "unreadable": 0,
    }
    issues: list[dict] = []
    issue_count = 0

    def flag(code: str, detail: str, path: str | None = None) -> None:
        nonlocal issue_count
        issue_count += 1
        _issue(issues, code, detail, path)

    managed_prefixes = tuple(d.rstrip("/") + "/" for d in managed_dirs)

    def rel_in_managed(rel: str) -> bool:
        return any(rel.startswith(prefix) for prefix in managed_prefixes)

    for root, dirs, files in os.walk(vault_root):
        # Never descend into symlinked dirs (os.walk already skips them with
        # followlinks=False; keep the list explicit for clarity) and never
        # into dot-dirs — files under them are counted but not scanned, so a
        # huge .git object store costs one scandir pass at most.
        md_in_hidden = 0
        kept_dirs = []
        for d in dirs:
            full = os.path.join(root, d)
            if d.startswith("."):
                try:
                    for _r, _sd, sf in os.walk(full):
                        md_in_hidden += sum(1 for f in sf if f.endswith(".md"))
                except OSError:
                    pass
                continue
            if os.path.islink(full):
                continue
            kept_dirs.append(d)
        dirs[:] = kept_dirs
        counts["skipped_hidden"] += md_in_hidden
        counts["markdown_total"] += md_in_hidden

        rel_root = os.path.relpath(root, vault_root).replace(os.sep, "/")
        if rel_root == ".":
            rel_root = ""

        for filename in files:
            # Case-sensitive, matching the watcher's ``path.endswith(".md")``
            # filter exactly — ``NOTE.MD`` is not a note candidate.
            if not filename.endswith(".md"):
                continue
            counts["markdown_total"] += 1
            if filename.startswith("."):
                counts["skipped_hidden"] += 1
                continue
            rel = f"{rel_root}/{filename}" if rel_root else filename
            fpath = os.path.join(root, filename)
            try:
                if os.path.islink(fpath):
                    counts["skipped_symlink"] += 1
                    continue
                if not os.path.isfile(fpath):
                    counts["skipped_non_regular"] += 1
                    continue
                if os.path.getsize(fpath) > MAX_IMPORTABLE_FILE_BYTES:
                    counts["skipped_oversized"] += 1
                    continue
                try:
                    content = Path(fpath).read_text(encoding="utf-8", errors="replace")
                except OSError:
                    counts["unreadable"] += 1
                    continue
            except OSError:
                counts["unreadable"] += 1
                continue

            frontmatter, _ = _split_frontmatter(content)
            generated = str(frontmatter.get("joidy_generated", "")).lower() == "true"
            managed = str(frontmatter.get("joidy_managed", "")).lower() == "true"
            begins = 0
            ends = 0
            for line in content.splitlines():
                stripped = line.strip()
                if _SECTION_BEGIN.match(stripped):
                    begins += 1
                elif stripped == _SECTION_END:
                    ends += 1

            if begins != ends:
                flag(
                    "unbalanced_managed_sections",
                    f"{begins} joidy:begin marker(s) vs {ends} joidy:end marker(s)",
                    rel,
                )
            if (begins or ends) and not (managed or generated):
                flag(
                    "unmarked_managed_sections",
                    "joidy:begin/end sections present but no joidy_managed/joidy_generated marker",
                    rel,
                )
            if generated:
                counts["skipped_generated"] += 1
            if managed:
                counts["managed"] += 1
            if generated and begins == 0:
                flag(
                    "generated_without_sections",
                    "joidy_generated file has no joidy:begin/end sections",
                    rel,
                )
            if (managed or generated) and not rel_in_managed(rel):
                flag(
                    "marker_outside_managed_folder",
                    "joidy marker outside the resolved managed folders",
                    rel,
                )
            if not generated:
                counts["watcher_importable"] += 1

    return counts, issues, issue_count


def run_vault_doctor(db: Session, user_id: int | None = 1) -> dict[str, Any]:
    """Validate the configured vault against the format spec (#2496).

    ``status`` is ``no_vault`` when no vault is configured or the path is
    not a directory, ``warn`` when any issue is found, else ``ok``.
    ``user_id`` selects the tenancy root — each user validates their own
    ``.users/{id}`` subtree (#2595).
    """
    vault = get_vault_path(user_id)
    vault_root = str(vault.resolve()) if vault is not None and vault.is_dir() else None

    issues: list[dict] = []
    folders = _folder_entries(db, vault_root, user_id)

    for entry in folders:
        if not entry["valid"]:
            _issue(
                issues,
                "invalid_folder_setting",
                f"{entry['setting']}={entry['configured']!r} is invalid — falling back to {entry['resolved']!r}",
            )

    resolved_names: dict[str, str] = {}
    for entry in folders:
        key = entry["resolved"].strip().lower()
        prev = resolved_names.get(key)
        if prev is not None:
            _issue(
                issues,
                "duplicate_managed_folder",
                f"managed folders {prev!r} and {entry['name']!r} both resolve to {entry['resolved']!r}",
            )
        else:
            resolved_names[key] = entry["name"]

    files: dict[str, int] = {
        "markdown_total": 0,
        "watcher_importable": 0,
        "skipped_hidden": 0,
        "skipped_symlink": 0,
        "skipped_non_regular": 0,
        "skipped_oversized": 0,
        "skipped_generated": 0,
        "managed": 0,
        "unreadable": 0,
    }
    issue_count = len(issues)
    if vault_root is not None:
        managed_dirs = [entry["resolved"] for entry in folders]
        files, file_issues, file_issue_count = _scan_vault_files(vault_root, managed_dirs)
        issues.extend(file_issues)
        issue_count += file_issue_count

    status = STATUS_NO_VAULT if vault_root is None else (STATUS_WARN if issue_count else STATUS_OK)
    return {
        "status": status,
        "vault_path": get_effective_vault_path(user_id) or None,
        "folders": folders,
        "files": files,
        "issues": issues,
        "issue_count": issue_count,
        "issues_truncated": len(issues) < issue_count,
    }
