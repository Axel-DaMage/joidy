"""Managed vault inbox folder + unified inbox triage (#1811).

The daily startup ritual (#1807) triages a single unified inbox that merges
three sources:

- notes tagged ``inbox`` — quick captures, stored with or without a vault
  file (older captures have no ``source_path`` and keep working);
- goals in ``INBOX`` state (#1198/#1200);
- ``.md`` files inside the managed vault inbox folder — notes dropped there
  from an external editor surface via the vault watcher even when Joidy never
  saw the capture, and notes triaged out in the vault (moved away) disappear.

The managed inbox folder is configured through the ``vault_inbox_folder``
``system_config`` key (via ``ConfigRepository`` — the same store the
gamification engine uses for user-configurable backend settings), editable
from Settings → Vault through ``POST /config``. It is created automatically —
never overwritten, never emptied. Renaming the setting renames the folder on
disk when the old one exists and the new one does not (DB ``source_path``
values are rewritten first so note ids/XP/history survive); when the new name
already exists it is adopted as-is and the old folder is left untouched —
never merged or deleted silently.

Vault-write rule update (#1811): Joidy never modifies files outside
its explicitly configured managed folders — this module is the
managed-folder implementation. Every filesystem access goes through the same
confinement boundary the folders router uses
(``resolve_confined_source_path``) plus an ``_is_hidden_or_internal``-style
denylist (``_validate_rel_folder``): no traversal, no hidden/internal dirs,
never the vault root.

Filesystem/DB ordering: stored ``source_path`` values are committed to the
new location *before* the on-disk rename/move, so the vault watcher's
delete+add pair resolves harmlessly (delete finds no note at the old path,
add dedups onto the already-updated path). If the filesystem op fails the DB
rewrite is reverted.
"""

import logging
import os
import re
from datetime import UTC, datetime

from models.goal import Goal, GoalContext, GoalState, GoalTemporality
from models.note import Note, NoteTag, Tag
from repositories import ConfigRepository, scoped_config_key
from services.joidy_vault_writer import (
    delete_goal_file,
    get_objectives_dir,
    slugify,
    write_goal_file,
)
from services.note_service import (
    create_note as create_note_service,
)
from services.note_service import (
    delete_note as delete_note_service,
)
from services.response_cache import invalidate_cache_groups
from services.skill_tree import sync_skills_for_tags
from services.tag_graph import sync_tag_cooccurrences_for_tags
from services.timezone_utils import get_local_today
from services.vault_paths import (
    _vault_roots,
    get_effective_vault_path,
    resolve_confined_source_path,
)
from sqlalchemy import or_
from sqlalchemy.orm import Session, selectinload

logger = logging.getLogger(__name__)

# ``system_config`` key for the managed inbox folder (#1811). Lives in the DB
# (not .env) so it applies immediately without container recreation — the
# same store gamification uses for user-configurable backend settings.
INBOX_FOLDER_CONFIG_KEY = "vault_inbox_folder"
DEFAULT_INBOX_FOLDER = "0 - Inbox"
INBOX_TAG = "inbox"

# Same forbidden characters as the folders router's ``_INVALID_NAME_CHARS``
# (vault folder names) — kept in sync intentionally: a managed folder must
# satisfy exactly the same naming rules as folders created via /folders.
_INVALID_NAME_CHARS = re.compile(r'[\\/:*?"<>|]')
_DRIVE_ABSOLUTE = re.compile(r"^[A-Za-z]:[/\\]")

_EXCERPT_LEN = 160
_FILE_HEAD_BYTES = 4096


class InboxError(Exception):
    """Base for inbox domain errors — the router maps each to an HTTP code."""


class InboxValidationError(InboxError, ValueError):
    """Bad client input (folder name, rel_path, action params) → 400."""


class InboxNotFoundError(InboxError):
    """Target item does not exist (anymore) → 404."""


class InboxConflictError(InboxError):
    """Filesystem/DB state conflicts with the action → 409."""


# ─── Folder name/path validation ─────────────────────────────────────────────


def _validate_rel_folder(name: str, *, allow_root: bool = False) -> str:
    """Validate a vault-relative folder path; return the cleaned value.

    Mirrors ``routers.folders._validate_folder_name`` +
    ``_is_hidden_or_internal`` on every segment: no empty/``.``/``..``
    segments, no vault-invalid characters, ≤255 chars per segment, no
    hidden (``.foo``) dirs, and no absolute paths.
    ``allow_root`` admits ``""`` — the vault root itself — for triage move
    targets (never for the managed folder name).
    """
    clean = (name or "").strip()
    if not clean:
        if allow_root:
            return ""
        raise InboxValidationError("Folder name cannot be empty")
    if clean.startswith(("/", "~")) or _DRIVE_ABSOLUTE.match(clean):
        raise InboxValidationError("Folder must be a vault-relative path")
    for part in clean.split("/"):
        if not part or part in (".", ".."):
            raise InboxValidationError("Invalid folder name")
        if _INVALID_NAME_CHARS.search(part):
            raise InboxValidationError("Invalid folder name")
        if len(part) > 255:
            raise InboxValidationError("Folder name too long")
        if part.startswith("."):
            raise InboxValidationError("Folder is hidden or internal")
    return clean


def _inbox_config_key(user_id: int | None) -> str:
    """Per-user ``system_config`` key for the managed inbox folder (#2595):
    each tenancy root keeps its own folder name — the bootstrap owner keeps
    the historical bare ``vault_inbox_folder`` key."""
    return scoped_config_key(INBOX_FOLDER_CONFIG_KEY, user_id)


def _vault_root(user_id: int | None = 1) -> str | None:
    """Real vault root for ``user_id`` when configured AND exists on disk."""
    vault = get_effective_vault_path(user_id)
    if not vault:
        return None
    real = os.path.realpath(vault)
    return real if os.path.isdir(real) else None


def _confined_dir(vault: str, rel: str, user_id: int | None = 1) -> str | None:
    """Resolve ``vault/rel`` inside the vault boundary, or ``None``."""
    return resolve_confined_source_path(os.path.join(vault, rel), require_markdown=False, user_id=user_id)


def _is_inside(path: str, directory: str) -> bool:
    try:
        return os.path.commonpath((directory, path)) == directory
    except (OSError, ValueError):
        return False


def _rel_of(vault: str, resolved: str) -> str:
    return os.path.relpath(resolved, vault).replace(os.sep, "/")


def _canonical_source_path(rel: str, user_id: int | None = 1) -> str:
    """``{effective_vault}/<rel>`` — the canonical ``source_path`` domain
    (#1099); for a non-bootstrap user that is ``/vault/.users/{id}/<rel>``
    (#2595)."""
    return f"{get_effective_vault_path(user_id)}/{rel}"


# ─── Managed inbox folder ─────────────────────────────────────────────────────


def get_inbox_folder(db: Session, user_id: int | None = 1) -> str:
    """Configured inbox folder (vault-relative), defaulting to ``0 - Inbox``.

    A corrupted stored value can never reach the filesystem: it is
    re-validated on read and falls back to the default. The setting is
    per-user (#2595) — a non-bootstrap user's rename never touches the
    bootstrap owner's ``vault_inbox_folder`` row.
    """
    raw = ConfigRepository(db).get(_inbox_config_key(user_id))
    clean = (raw or "").strip()
    if not clean:
        return DEFAULT_INBOX_FOLDER
    try:
        return _validate_rel_folder(clean)
    except InboxValidationError:
        logger.warning("Ignoring invalid stored %s=%r", _inbox_config_key(user_id), raw)
        return DEFAULT_INBOX_FOLDER


def resolve_inbox_dir(db: Session, user_id: int | None = 1) -> str | None:
    """Resolved absolute path of the managed inbox folder, or ``None``.

    ``None`` means either no vault is configured or the configured name fails
    confinement — callers treat both as "folder logic is a no-op".
    """
    vault = _vault_root(user_id)
    if vault is None:
        return None
    try:
        rel = _validate_rel_folder(get_inbox_folder(db, user_id))
    except InboxValidationError:
        return None
    return _confined_dir(vault, rel, user_id)


def ensure_inbox_folder(db: Session, user_id: int | None = 1) -> str | None:
    """Create the managed inbox folder if missing; return its resolved path.

    Never overwrites or empties an existing folder (``exist_ok``). No-op —
    ``None`` — when no vault is configured, so DB-only installs still work.
    """
    inbox_dir = resolve_inbox_dir(db, user_id)
    if inbox_dir is None:
        return None
    try:
        os.makedirs(inbox_dir, exist_ok=True)
    except OSError:
        logger.exception("Could not create vault inbox folder %s", inbox_dir)
        return None
    return inbox_dir


def _rewrite_stored_paths(
    db: Session,
    vault: str,
    old_dir: str,
    old_rel: str,
    new_rel: str,
    user_id: int | None = 1,
) -> int:
    """Point stored ``source_path`` values at ``new_rel`` (folder rename).

    Notes store ``{effective_vault}/<rel>`` (#1099) and are scoped to
    ``user_id`` (#2595); goals store vault-relative paths
    (``goal_file_source_path``) and are a single-tenant domain — their
    rewrite only runs for the bootstrap owner, since a non-bootstrap user's
    folder rename must not retarget shared ``Goal.source_path`` rows.
    Matching is done on the resolved realpath so non-canonical spellings
    also move. Runs BEFORE the on-disk rename — see module docstring for the
    watcher ordering.
    """
    rewritten = 0
    # Pre-filter before hydrating (#2275): only rows whose stored path sits
    # under the renamed folder can match, so bound the scan with a LIKE
    # prefix per known vault-domain spelling (effective + persisted host
    # root). LIKE wildcards inside the prefix can only widen the net — the
    # realpath confirm below stays authoritative.
    note_prefixes = {f"{root.rstrip('/')}/{old_rel}%" for root in _vault_roots(user_id)}
    notes = (
        db.query(Note)
        .filter(
            Note.user_id == (user_id or 1),
            Note.source_path.isnot(None),
            or_(*(Note.source_path.like(p) for p in note_prefixes)),
        )
        .all()
    )
    for note in notes:
        resolved = resolve_confined_source_path(note.source_path, user_id=user_id)
        if resolved is None or not _is_inside(resolved, old_dir):
            continue
        inner = os.path.relpath(resolved, old_dir).replace(os.sep, "/")
        note.source_path = _canonical_source_path(f"{new_rel}/{inner}", user_id)
        rewritten += 1
    # Goals store vault-relative paths — same bounded prefix pre-filter.
    # Single-tenant domain: only the bootstrap owner's rows are meaningful.
    if not user_id or int(user_id) <= 1:
        for goal in db.query(Goal).filter(Goal.source_path.isnot(None), Goal.source_path.like(f"{old_rel}%")).all():
            sp = goal.source_path or ""
            if sp == old_rel:
                goal.source_path = new_rel
                rewritten += 1
            elif sp.startswith(old_rel + "/"):
                goal.source_path = new_rel + sp[len(old_rel) :]
                rewritten += 1
    return rewritten


def set_inbox_folder(db: Session, raw_name: str, user_id: int | None = 1) -> dict:
    """Apply a new ``vault_inbox_folder`` value (rename/adopt/create matrix).

    - new == old → ensure the folder exists, report ``unchanged``;
    - empty value → reset to the default folder;
    - new folder already exists → ``adopted`` (old left untouched);
    - old exists + new does not → ``renamed`` on disk + DB paths rewritten;
    - neither exists → ``created``;
    - no vault configured → ``saved`` (setting only, disk untouched).
    """
    clean = (raw_name or "").strip()
    new_rel = _validate_rel_folder(clean) if clean else DEFAULT_INBOX_FOLDER
    repo = ConfigRepository(db)
    config_key = _inbox_config_key(user_id)
    old_rel = get_inbox_folder(db, user_id)

    if new_rel == old_rel:
        ensure_inbox_folder(db, user_id)
        return {"action": "unchanged", "folder": new_rel}

    vault = _vault_root(user_id)
    if vault is None:
        repo.set(config_key, new_rel)
        db.commit()
        return {"action": "saved", "folder": new_rel, "vault_configured": False}

    new_dir = _confined_dir(vault, new_rel, user_id)
    if new_dir is None:
        raise InboxValidationError("Folder is hidden or internal")

    # The old folder name could be invalid only if the stored row was
    # hand-edited — guard instead of letting it reach os.rename.
    old_dir = resolve_inbox_dir(db, user_id)

    if os.path.isdir(new_dir):
        # Adopt: never merge or delete — the old folder stays untouched.
        repo.set(config_key, new_rel)
        db.commit()
        return {"action": "adopted", "folder": new_rel, "previous": old_rel}

    if old_dir is not None and os.path.isdir(old_dir):
        rewritten = _rewrite_stored_paths(db, vault, old_dir, old_rel, new_rel, user_id)
        repo.set(config_key, new_rel)
        # Commit the DB rewrite BEFORE the on-disk rename (watcher ordering —
        # see module docstring). On failure the rewrite is reverted.
        db.commit()
        try:
            parent = os.path.dirname(new_dir)
            if parent and not os.path.isdir(parent):
                os.makedirs(parent, exist_ok=True)
            os.rename(old_dir, new_dir)
        except OSError as exc:
            logger.exception("Failed to rename vault inbox folder %s → %s", old_dir, new_dir)
            # Compensate: point the stored paths and the setting back.
            try:
                _rewrite_stored_paths(db, vault, new_dir, new_rel, old_rel, user_id)
                repo.set(config_key, old_rel)
                db.commit()
            except Exception:
                logger.exception("Failed to revert source_path rewrite after rename failure")
            raise InboxConflictError("Could not rename the inbox folder on disk") from exc
        return {"action": "renamed", "folder": new_rel, "previous": old_rel, "paths_rewritten": rewritten}

    os.makedirs(new_dir, exist_ok=True)
    repo.set(config_key, new_rel)
    db.commit()
    return {"action": "created", "folder": new_rel}


def next_inbox_capture_path(db: Session, title: str, user_id: int | None = 1) -> str | None:
    """Canonical ``source_path`` for a quick capture inside the inbox folder.

    Returns ``None`` (folderless note) when no vault is configured. The
    filename is ``<slug(title)>.md`` with a numeric suffix until it is both
    unused on disk and unowned by any note — the notes router's
    "existing file must be owned" check (#1314) and the create dedup (#1099)
    can never collide.
    """
    inbox_dir = ensure_inbox_folder(db, user_id)
    if inbox_dir is None:
        return None
    folder_rel = get_inbox_folder(db, user_id)
    slug = slugify(title) or "capture"
    for i in range(1, 1000):
        filename = f"{slug}.md" if i == 1 else f"{slug}-{i}.md"
        if os.path.exists(os.path.join(inbox_dir, filename)):
            continue
        rel = f"{folder_rel}/{filename}"
        source_path = _canonical_source_path(rel, user_id)
        if (
            db.query(Note.id).filter(Note.user_id == (user_id or 1), Note.source_path == source_path).first()
            is not None
        ):
            continue
        return source_path
    return None


# ─── Unified inbox listing ────────────────────────────────────────────────────


def _excerpt(text: str | None) -> str:
    clean = " ".join((text or "").split())
    return clean[:_EXCERPT_LEN]


def _note_item(note: Note, vault: str | None, inbox_dir: str | None, user_id: int | None = 1) -> dict:
    rel_path = None
    in_inbox = False
    resolved = resolve_confined_source_path(note.source_path, user_id=user_id) if note.source_path else None
    if resolved is not None and vault is not None:
        rel_path = _rel_of(vault, resolved)
        in_inbox = bool(inbox_dir and _is_inside(resolved, inbox_dir))
    return {
        "id": f"note:{note.id}",
        "kind": "note",
        "origins": ["note_tag"],
        "ref_id": note.id,
        "title": note.title,
        "excerpt": _excerpt(note.content),
        "tags": [nt.tag.name for nt in note.tags if nt.tag],
        "source_path": note.source_path,
        "rel_path": rel_path,
        "in_inbox_folder": in_inbox,
        "created_at": note.created_at.isoformat() + "Z" if note.created_at else None,
    }


def _file_head(resolved: str) -> tuple[str, str]:
    """(title, excerpt) from the first bytes of a markdown file."""
    try:
        with open(resolved, encoding="utf-8", errors="replace") as f:
            head = f.read(_FILE_HEAD_BYTES)
    except OSError:
        return "", ""
    title = ""
    for line in head.splitlines():
        stripped = line.strip()
        if stripped.startswith("# "):
            title = stripped[2:].strip()
            break
    return title, _excerpt(head)


def list_inbox(db: Session, user_id: int | None = 1) -> dict:
    """Merge the three inbox sources into a single item list (#1811).

    Every item is tagged with its origin(s); an item matching more than one
    source (e.g. an ``inbox``-tagged note whose file lives in the managed
    folder) appears once with both origins. Sources are scoped to
    ``user_id``: the goal source since #2592, the note/file sources via
    their ``inbox`` tag and the per-user vault root (#2595).
    """
    vault = _vault_root(user_id)
    folder = get_inbox_folder(db, user_id)
    inbox_dir = _confined_dir(vault, folder, user_id) if vault else None

    items: list[dict] = []
    by_note_id: dict[int, dict] = {}

    # Source 1 — notes tagged "inbox" (folderless legacy captures included).
    tag = db.query(Tag).filter(Tag.user_id == (user_id or 1), Tag.name == INBOX_TAG).first()
    if tag is not None:
        tagged_notes = (
            db.query(Note)
            .options(selectinload(Note.tags).selectinload(NoteTag.tag))
            .join(NoteTag)
            .filter(Note.user_id == (user_id or 1), NoteTag.tag_id == tag.id)
            .all()
        )
        for note in tagged_notes:
            item = _note_item(note, vault, inbox_dir, user_id)
            items.append(item)
            by_note_id[note.id] = item

    # Source 2 — goals in INBOX state (per tenant, #2592).
    for goal in db.query(Goal).filter(Goal.user_id == user_id, Goal.state == GoalState.INBOX).all():
        items.append(
            {
                "id": f"goal:{goal.id}",
                "kind": "goal",
                "origins": ["goal_state"],
                "ref_id": goal.id,
                "title": goal.title,
                "excerpt": _excerpt(goal.description),
                "tags": [],
                "source_path": None,
                "rel_path": None,
                "in_inbox_folder": False,
                "created_at": goal.created_at.isoformat() + "Z" if goal.created_at else None,
            }
        )

    # Source 3 — .md files inside the managed inbox folder (recursive; hidden
    # and internal dirs pruned exactly like _list_vault_folders). Entries
    # whose realpath escapes the managed folder (planted symlinks) are
    # skipped — the listing never surfaces files the triage actions refuse
    # to touch.
    if vault is not None and inbox_dir is not None and os.path.isdir(inbox_dir):
        # Lazily built resolved-path → owner map (#2275): previously each
        # walked file ran its own candidate query plus a full-table realpath
        # scan, making GET /inbox O(vault files × notes). One upfront query
        # keeps the query count O(1) in file count; zero files costs zero
        # extra queries.
        owners_by_path: dict[str, Note] | None = None
        for root, dirs, files in os.walk(inbox_dir):
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            for filename in files:
                if filename.startswith(".") or not filename.lower().endswith(".md"):
                    continue
                resolved = os.path.realpath(os.path.join(root, filename))
                if not _is_inside(resolved, inbox_dir):
                    continue
                rel_path = _rel_of(vault, resolved)
                if owners_by_path is None:
                    owners_by_path = _resolved_source_path_map(db, user_id)
                owner = owners_by_path.get(resolved)
                if owner is not None:
                    existing = by_note_id.get(owner.id)
                    if existing is None:
                        existing = _note_item(owner, vault, inbox_dir, user_id)
                        existing["origins"] = []
                        items.append(existing)
                        by_note_id[owner.id] = existing
                    if "vault_file" not in existing["origins"]:
                        existing["origins"].append("vault_file")
                    existing["rel_path"] = rel_path
                    existing["in_inbox_folder"] = True
                    continue
                title, excerpt = _file_head(resolved)
                try:
                    mtime = os.path.getmtime(resolved)
                    created = datetime.fromtimestamp(mtime, UTC).isoformat()
                except OSError:
                    created = None
                items.append(
                    {
                        "id": f"file:{rel_path}",
                        "kind": "file",
                        "origins": ["vault_file"],
                        "ref_id": None,
                        "title": title or os.path.splitext(filename)[0],
                        "excerpt": excerpt,
                        "tags": [],
                        "source_path": _canonical_source_path(rel_path, user_id),
                        "rel_path": rel_path,
                        "in_inbox_folder": True,
                        "created_at": created,
                    }
                )

    items.sort(key=lambda i: i["created_at"] or "", reverse=True)
    return {
        "folder": folder,
        "vault_configured": vault is not None,
        "count": len(items),
        "items": items,
    }


def _resolved_source_path_map(db: Session, user_id: int | None = 1) -> dict[str, Note]:
    """Resolved realpath → owning note for every stored ``source_path``.

    Built once per ``list_inbox`` call (#2275) so the vault walk matches
    files against notes without re-scanning the table per file. Covers the
    same realpath-compare semantics as the old ``_note_for_resolved_path``
    (#1516): canonical and non-canonical stored spellings resolve through
    ``resolve_confined_source_path`` uniformly. The lowest-id note wins on
    collisions, matching the previous ``order_by(Note.id)`` fast-path
    preference. Tags are selectin-loaded so ``_note_item`` stays lazy-load
    free.
    """
    owners: dict[str, Note] = {}
    notes = (
        db.query(Note)
        .options(selectinload(Note.tags).selectinload(NoteTag.tag))
        .filter(Note.user_id == (user_id or 1), Note.source_path.isnot(None))
        .order_by(Note.id)
        .all()
    )
    for note in notes:
        resolved = resolve_confined_source_path(note.source_path, user_id=user_id)
        if resolved is not None and resolved not in owners:
            owners[resolved] = note
    return owners


# ─── Triage actions ───────────────────────────────────────────────────────────


def _drop_inbox_tag(db: Session, note: Note, user_id: int | None = 1) -> bool:
    """Remove the ``inbox`` tag from a note (tag-graph + skills resync)."""
    tag = db.query(Tag).filter(Tag.user_id == (user_id or 1), Tag.name == INBOX_TAG).first()
    if tag is None:
        return False
    removed = (
        db.query(NoteTag).filter(NoteTag.note_id == note.id, NoteTag.tag_id == tag.id).delete(synchronize_session=False)
    )
    if not removed:
        return False
    db.flush()
    sync_tag_cooccurrences_for_tags(db, {tag.id})
    db.commit()
    sync_skills_for_tags(db, {tag.id})
    invalidate_cache_groups("notes")
    return True


def _move_vault_file(
    db: Session,
    resolved_src: str,
    target_folder: str | None,
    vault: str,
    note: Note | None = None,
    user_id: int | None = 1,
) -> str:
    """Move a vault file into ``target_folder`` (``""``/``None`` = vault root).

    Returns the new vault-relative path. The DB ``source_path`` is committed
    BEFORE the rename and reverted if the rename fails (module docstring).
    """
    target_rel = _validate_rel_folder(target_folder or "", allow_root=True)
    target_dir = vault if not target_rel else _confined_dir(vault, target_rel, user_id)
    if target_dir is None:
        raise InboxValidationError("Invalid target folder")
    dest = os.path.join(target_dir, os.path.basename(resolved_src))
    new_rel = _rel_of(vault, dest)
    if os.path.realpath(dest) == resolved_src:
        return new_rel  # already there — nothing to do
    if os.path.exists(dest):
        raise InboxConflictError(f"A file already exists at '{new_rel}'")

    old_source_path = note.source_path if note is not None else None
    if note is not None:
        note.source_path = _canonical_source_path(new_rel, user_id)
        db.commit()

    try:
        os.makedirs(target_dir, exist_ok=True)
        os.rename(resolved_src, dest)
    except OSError as exc:
        logger.exception("Failed to move vault file %s → %s", resolved_src, dest)
        if note is not None:
            note.source_path = old_source_path
            db.commit()
        raise InboxConflictError("Could not move the file on disk") from exc

    if note is not None:
        # Register the new path+mtime so vault sync sees the move as ours.
        try:
            from services.sync_service import update_local_mtime

            update_local_mtime(db, note.id, user_id=note.user_id)
            db.commit()
        except Exception:
            logger.warning("update_local_mtime failed after move", exc_info=True)
    return new_rel


def _create_goal_for_note(
    db: Session,
    note: Note,
    *,
    context: GoalContext,
    priority: int,
    today: bool,
    user_id: int | None = 1,
) -> Goal:
    """Create an ACTIVE ONEOFF goal linked to ``note`` (#1811 triage).

    Mirrors ``routers.goals.create_goal`` for the ``note_id`` path: the vault
    goal file is a best-effort side effect — a missing/unwritable vault never
    fails the triage (#1478).
    """
    goal = Goal(
        user_id=user_id,
        title=note.title,
        description=note.content or "",
        temporality=GoalTemporality.ONEOFF,
        context=context,
        state=GoalState.ACTIVE,
        note_id=note.id,
        priority=priority,
    )
    db.add(goal)
    db.commit()
    db.refresh(goal)
    try:
        obj_dir = get_objectives_dir(user_id)
        if obj_dir:
            write_goal_file(db, goal, obj_dir, user_id=user_id)
            db.commit()
    except Exception:
        db.rollback()
        logger.exception("Failed to write goal file")

    if today:
        _assign_goal_to_today(db, goal)
    return goal


def _assign_goal_to_today(db: Session, goal: Goal) -> None:
    """Assign ``goal`` to today's plan (+ pristine calendar mirror)."""
    from models.planning import PlanningAssignment
    from routers.planning import _mirror_new_assignments_to_tasks
    from services import task_google_sync

    # Local midnight is deliberate (#1818 audit): planning assignments mirror external calendar dates.
    today = get_local_today()
    exists = (
        db.query(PlanningAssignment)
        .filter(
            PlanningAssignment.user_id == goal.user_id,
            PlanningAssignment.date == today,
            PlanningAssignment.goal_id == goal.id,
        )
        .first()
    )
    if exists is None:
        db.add(PlanningAssignment(user_id=goal.user_id, date=today, goal_id=goal.id))
    mirrored = _mirror_new_assignments_to_tasks(db, today, [goal.id], goal.user_id) or []
    # #2356 — flag mirrors inside the assignment transaction (same commit).
    for task in mirrored:
        task_google_sync.queue_sync(db, task)
    db.commit()
    invalidate_cache_groups("planning")
    for task in mirrored:
        try:
            task_google_sync.push_task(db, task)
        except Exception:
            logger.warning("Google sync failed for mirror task %s", task.id, exc_info=True)


def _delete_goal(db: Session, goal: Goal, user_id: int | None = 1) -> None:
    """Delete a goal with the same semantics as ``DELETE /goals/{id}``.

    Best-effort vault file removal (#1478), then goal-linked calendar tasks:
    remote Google copy unpublished, pristine planning mirrors deleted,
    customized tasks orphaned (never destroyed) — mirroring the router.
    """
    from models.calendar_task import CalendarTask
    from routers.planning import _is_pristine_mirror
    from services import task_google_sync

    try:
        delete_goal_file(goal.id, user_id)
    except Exception:
        logger.exception("Failed to delete goal file")

    linked_tasks = db.query(CalendarTask).filter(CalendarTask.goal_id == goal.id).all()
    for task in linked_tasks:
        task_google_sync.unpublish_task(db, task)
        if _is_pristine_mirror(task, goal.title):
            db.delete(task)
        else:
            task.goal_id = None
            task.google_event_id = None
    # Tombstone for client-sync pulls (#2793) — same transaction as the row.
    from services.client_sync import ENTITY_GOAL, record_tombstone

    record_tombstone(
        db,
        entity_type=ENTITY_GOAL,
        entity_id=goal.id,
        user_id=user_id if user_id is not None else goal.user_id,
        deleted_by="inbox",
    )
    db.delete(goal)
    db.commit()
    invalidate_cache_groups("planning")


def _import_vault_file_as_note(db: Session, resolved: str, rel_path: str, user_id: int | None = 1) -> Note:
    """Import a vault file as a note — same provenance as the watcher."""
    try:
        with open(resolved, encoding="utf-8", errors="replace") as f:
            content = f.read()
    except OSError as exc:
        raise InboxNotFoundError("File could not be read") from exc
    title, _head = _file_head(resolved)
    if not title:
        title = os.path.splitext(os.path.basename(resolved))[0]
    try:
        note, _gami = create_note_service(
            db,
            title=title,
            content=content,
            tags=[],
            source="obsidian",
            source_path=_canonical_source_path(rel_path, user_id),
            from_vault=True,
            user_id=user_id or 1,
        )
    except ValueError as exc:
        raise InboxValidationError(str(exc)) from exc
    if not isinstance(note, Note):  # pragma: no cover - defensive
        raise InboxError("Vault file import did not produce a note")
    return note


def _resolve_inbox_file(db: Session, rel_path: str, user_id: int | None = 1) -> tuple[str, str]:
    """Resolve a triage ``rel_path`` — must live inside the managed inbox.

    The managed-folder bound is the file-op safety net for triage (#1811):
    ``kind=file`` can never reach outside the configured inbox folder, and
    ``resolve_confined_source_path`` covers traversal/symlink escapes.
    """
    folder = get_inbox_folder(db, user_id)
    clean = (rel_path or "").strip().replace("\\", "/").lstrip("/")
    if not clean or not clean.startswith(folder + "/"):
        raise InboxValidationError("File must live inside the managed inbox folder")
    vault = _vault_root(user_id)
    if vault is None:
        raise InboxValidationError("No vault configured")
    resolved = resolve_confined_source_path(os.path.join(vault, clean), user_id=user_id)
    inbox_dir = _confined_dir(vault, folder, user_id)
    # Confinement covers the vault boundary; the managed-folder bound is the
    # second net — a symlink inside the inbox pointing elsewhere in the vault
    # resolves outside ``inbox_dir`` and is refused like a path outside it.
    if resolved is None or inbox_dir is None or not _is_inside(resolved, inbox_dir):
        raise InboxValidationError("Invalid file path")
    if not os.path.isfile(resolved):
        raise InboxNotFoundError("File not found")
    return resolved, clean


def triage_item(
    db: Session,
    *,
    kind: str,
    ref_id: int | None,
    rel_path: str | None,
    action: str,
    target_folder: str | None = None,
    context: GoalContext = GoalContext.ANY,
    priority: int = 0,
    user_id: int | None = 1,
) -> dict:
    """Run one triage action on one inbox item (#1811).

    - ``task_today``: note/file → ACTIVE ONEOFF goal assigned to today's
      plan; INBOX goal → ACTIVE + today's plan.
    - ``goal``: note/file → ACTIVE ONEOFF goal (unscheduled); INBOX goal →
      ACTIVE.
    - ``keep_note``: note → ``inbox`` tag dropped + file moved out of the
      inbox folder; file → imported as a note + moved; INBOX goal → converted
      to a note.
    - ``delete``: note → row + file inside the inbox folder removed; file →
      unlinked; INBOX goal → deleted.

    ``user_id`` selects the tenancy root + note scope (#2595): a
    non-bootstrap user can only reach notes/files inside their own vault
    and their own ``inbox`` tag.
    """
    if kind == "note":
        note = db.get(Note, ref_id) if ref_id is not None else None
        if note is None or note.user_id != (user_id or 1):
            raise InboxNotFoundError("Note not found")
        return _triage_note(
            db,
            note,
            action,
            target_folder=target_folder,
            context=context,
            priority=priority,
            user_id=user_id,
        )
    if kind == "goal":
        goal = db.query(Goal).filter(Goal.id == ref_id, Goal.user_id == user_id).first() if ref_id is not None else None
        if goal is None:
            raise InboxNotFoundError("Goal not found")
        if goal.state != GoalState.INBOX:
            raise InboxConflictError("Goal is not in the inbox")
        return _triage_goal(db, goal, action, context=context, priority=priority, user_id=user_id)
    if kind == "file":
        resolved, clean = _resolve_inbox_file(db, rel_path or "", user_id)
        return _triage_file(
            db,
            resolved,
            clean,
            action,
            target_folder=target_folder,
            context=context,
            priority=priority,
            user_id=user_id,
        )
    raise InboxValidationError(f"Unknown inbox item kind: {kind!r}")


def _note_move_if_in_inbox(
    db: Session,
    note: Note,
    target_folder: str | None,
    vault: str | None,
    inbox_dir: str | None,
    user_id: int | None = 1,
) -> str | None:
    """Move the note's file out of the managed inbox folder when it is there."""
    if vault is None or inbox_dir is None or not note.source_path:
        return None
    resolved = resolve_confined_source_path(note.source_path, user_id=user_id)
    if resolved is None or not _is_inside(resolved, inbox_dir):
        return None
    if not os.path.isfile(resolved):
        return None
    return _move_vault_file(db, resolved, target_folder, vault, note=note, user_id=user_id)


def _triage_note(
    db: Session,
    note: Note,
    action: str,
    *,
    target_folder: str | None,
    context: GoalContext,
    priority: int,
    user_id: int | None = 1,
) -> dict:
    vault = _vault_root(user_id)
    inbox_dir = resolve_inbox_dir(db, user_id)

    if action == "delete":
        # The watcher deletes notes whose file disappears, so remove the file
        # first — both paths converge on the same end state; a file outside
        # the managed inbox folder is user data and stays put.
        resolved = resolve_confined_source_path(note.source_path, user_id=user_id) if note.source_path else None
        if resolved and inbox_dir and _is_inside(resolved, inbox_dir) and os.path.isfile(resolved):
            try:
                os.unlink(resolved)
            except OSError as exc:
                raise InboxConflictError("Could not delete the vault file") from exc
        delete_note_service(db, note.id, user_id or 1)
        return {"status": "ok", "action": "delete", "kind": "note", "note_id": note.id}

    if action in ("task_today", "goal"):
        goal = _create_goal_for_note(
            db,
            note,
            context=context,
            priority=priority,
            today=action == "task_today",
            user_id=user_id,
        )
        _drop_inbox_tag(db, note, user_id)
        moved_to = _note_move_if_in_inbox(db, note, target_folder, vault, inbox_dir, user_id)
        return {
            "status": "ok",
            "action": action,
            "kind": "note",
            "note_id": note.id,
            "goal_id": goal.id,
            "moved_to": moved_to,
        }

    if action == "keep_note":
        _drop_inbox_tag(db, note, user_id)
        moved_to = _note_move_if_in_inbox(db, note, target_folder, vault, inbox_dir, user_id)
        return {
            "status": "ok",
            "action": "keep_note",
            "kind": "note",
            "note_id": note.id,
            "moved_to": moved_to,
        }

    raise InboxValidationError(f"Unknown triage action: {action!r}")


def _triage_goal(
    db: Session,
    goal: Goal,
    action: str,
    *,
    context: GoalContext,
    priority: int,
    user_id: int | None = 1,
) -> dict:
    if action == "delete":
        goal_id = goal.id
        _delete_goal(db, goal, user_id)
        return {"status": "ok", "action": "delete", "kind": "goal", "goal_id": goal_id}

    if action == "keep_note":
        note, _gami = create_note_service(
            db,
            title=goal.title,
            content=goal.description or "",
            tags=[],
            source="joidy",
            source_path=None,
            sync_goals=False,
            user_id=user_id or 1,
        )
        if note is None:
            # Unreachable: source_path=None can never match the
            # objectives-folder skip, but create_note's contract allows it.
            raise InboxValidationError("note creation was skipped")
        _delete_goal(db, goal, user_id)
        return {
            "status": "ok",
            "action": "keep_note",
            "kind": "goal",
            "goal_id": goal.id,
            "note_id": note.id,
        }

    if action in ("task_today", "goal"):
        goal.state = GoalState.ACTIVE
        goal.context = context
        if priority:
            goal.priority = priority
        db.commit()
        try:
            obj_dir = get_objectives_dir(user_id)
            if obj_dir:
                write_goal_file(db, goal, obj_dir, user_id=user_id)
                db.commit()
        except Exception:
            db.rollback()
            logger.exception("Failed to update goal file")
        if action == "task_today":
            _assign_goal_to_today(db, goal)
        return {"status": "ok", "action": action, "kind": "goal", "goal_id": goal.id}

    raise InboxValidationError(f"Unknown triage action: {action!r}")


def _triage_file(
    db: Session,
    resolved: str,
    rel_path: str,
    action: str,
    *,
    target_folder: str | None,
    context: GoalContext,
    priority: int,
    user_id: int | None = 1,
) -> dict:
    vault = _vault_root(user_id)
    if vault is None:
        raise InboxValidationError("No vault configured")

    if action == "delete":
        try:
            os.unlink(resolved)
        except OSError as exc:
            raise InboxConflictError("Could not delete the vault file") from exc
        return {"status": "ok", "action": "delete", "kind": "file", "rel_path": rel_path}

    if action == "keep_note":
        note = _import_vault_file_as_note(db, resolved, rel_path, user_id)
        moved_to = _move_vault_file(db, resolved, target_folder, vault, note=note, user_id=user_id)
        return {
            "status": "ok",
            "action": "keep_note",
            "kind": "file",
            "note_id": note.id,
            "moved_to": moved_to,
        }

    if action in ("task_today", "goal"):
        note = _import_vault_file_as_note(db, resolved, rel_path, user_id)
        goal = _create_goal_for_note(
            db,
            note,
            context=context,
            priority=priority,
            today=action == "task_today",
            user_id=user_id,
        )
        moved_to = _move_vault_file(db, resolved, target_folder, vault, note=note, user_id=user_id)
        return {
            "status": "ok",
            "action": action,
            "kind": "file",
            "note_id": note.id,
            "goal_id": goal.id,
            "moved_to": moved_to,
        }

    raise InboxValidationError(f"Unknown triage action: {action!r}")
