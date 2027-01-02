"""
Generic webhook sync service.

Processes create/update/delete events from external sources (vault
editors, future integrations) and synchronizes them with the database.

Designed to be source-agnostic: the caller passes a ``source`` label
(the vault webhook passes "obsidian" for backward compatibility with
existing rows) and the service handles the DB operations using existing
note_service functions.
"""

import logging
import re
from datetime import UTC, datetime
from pathlib import Path

from models.note import Note
from models.sync_state import SyncState
from services.joidy_vault_writer import is_objectives_vault_path
from services.note_service import (
    create_note,
    delete_note,
    update_note,
)
from services.sync_service import detect_conflict, to_utc_naive
from services.vault_paths import normalize_source_path, resolve_confined_source_path
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)


def _parse_frontmatter(content: str) -> tuple[dict, str]:
    """Extract YAML frontmatter and body from markdown."""
    frontmatter = {}
    body = content
    if content.startswith("---"):
        end = content.find("---", 3)
        if end != -1:
            fm_text = content[3:end].strip()
            body = content[end + 3 :].strip()
            for line in fm_text.splitlines():
                if ":" in line:
                    key, _, value = line.partition(":")
                    frontmatter[key.strip()] = value.strip()
    return frontmatter, body


def _extract_tags(content: str, frontmatter: dict) -> list[str]:
    """Extract tags from frontmatter and inline #tags."""
    tags = []
    if "tags" in frontmatter:
        raw = frontmatter["tags"].strip("[]")
        tags.extend([t.strip() for t in raw.split(",") if t.strip()])
    inline = re.findall(r"#([a-zA-Z][a-zA-Z0-9_-]+)", content)
    tags.extend(inline)
    return list({t.lower() for t in tags if t})


def _title_from_path(path: str) -> str:
    """Derive a note title from a file path."""
    return Path(path).stem.replace("-", " ").replace("_", " ").title()


def _find_note_by_path(db: Session, path: str, user_id: int = 1) -> Note | None:
    """Find an existing note by its source_path within one owner's vault."""
    return db.query(Note).filter(Note.source_path == path, Note.user_id == user_id).first()


def _update_sync_state(
    db: Session,
    note_id: int,
    remote_mtime: datetime | None,
    *,
    allow_conflict_flag: bool = True,
    user_id: int = 1,
) -> SyncState:
    """Create or update the SyncState record for a note.

    Detects conflicts by comparing local_mtime vs remote_mtime. When
    ``allow_conflict_flag`` is False the conflict flag is left untouched —
    callers that cannot prove the request carried the webhook secret must
    not arm a ``keep_remote`` vault read by forging a mtime (#1314).
    ``user_id`` stamps the denormalized owner on new rows (#2594).
    """
    sync = db.query(SyncState).filter(SyncState.note_id == note_id).first()
    if not sync:
        sync = SyncState(note_id=note_id, user_id=user_id)
        db.add(sync)

    sync.remote_mtime = remote_mtime
    sync.last_synced_at = to_utc_naive(datetime.now(UTC))
    if allow_conflict_flag:
        sync.conflict = detect_conflict(sync.local_mtime, remote_mtime)
    return sync


def process_webhook_event(
    db: Session,
    *,
    event: str,
    path: str,
    content: str | None = None,
    mtime: int | None = None,
    source: str = "obsidian",
    allow_conflict_flag: bool = True,
    user_id: int = 1,
) -> dict:
    """Process a single webhook event.

    Args:
        event: One of "create", "update", "delete".
        path: The file path relative to the vault root.
        content: The file content (required for create/update, ignored for delete).
        mtime: Optional remote modification time as Unix timestamp.
        source: The source label (e.g. "obsidian").
        allow_conflict_flag: Whether this event may write the conflict flag.
            HTTP callers pass False unless the request carried a configured
            ``VAULT_WEBHOOK_SECRET`` — fail closed so an unauthenticated
            or JWT-only caller cannot arm a ``keep_remote`` read (#1314).

    Returns:
        A dict with status info: {"status", "note_id", "action", "conflict"}
    """
    event = event.lower().strip()
    if event not in ("create", "update", "delete"):
        raise ValueError(f"Unsupported event type: {event}")

    # Confinement (#1314): the supplied path becomes a note's source_path —
    # it must resolve inside the *requesting user's* effective vault root
    # (#2595), be a ``.md`` file, and stay clear of hidden dirs
    # (``.obsidian`` …) and hidden directories.
    normalized = normalize_source_path(path, user_id)
    if normalized is None or resolve_confined_source_path(normalized, user_id=user_id) is None:
        raise ValueError("Invalid path")
    path = normalized

    # Goal files (managed objectives folder) belong to the Goal domain, not
    # notes — acknowledge the event and move on. Same outcome the
    # watcher's create-side 204 skip produces for live file events.
    if is_objectives_vault_path(path, user_id):
        logger.info("[webhook] Skipping objectives-folder event: %s %s", event, path)
        return {"status": "ok", "note_id": None, "action": "skipped", "conflict": False}

    remote_mtime = to_utc_naive(datetime.fromtimestamp(mtime, tz=UTC)) if mtime else None

    if event == "delete":
        note = _find_note_by_path(db, path, user_id)
        if note is None:
            logger.info("[webhook] Delete event for unknown path: %s", path)
            return {"status": "ok", "note_id": None, "action": "noop", "conflict": False}

        note_id = note.id
        # Remove SyncState first to avoid FK constraint when note is deleted
        sync = db.query(SyncState).filter(SyncState.note_id == note_id).first()
        if sync:
            db.delete(sync)
        delete_note(db, note_id, user_id=user_id, deleted_by="vault")
        logger.info("[webhook] Deleted note %d for path %s", note_id, path)
        return {"status": "ok", "note_id": note_id, "action": "deleted", "conflict": False}

    if content is None:
        raise ValueError(f"Content is required for {event} events")

    frontmatter, _ = _parse_frontmatter(content)
    title = frontmatter.get("title") or _title_from_path(path)
    tags = _extract_tags(content, frontmatter)

    existing = _find_note_by_path(db, path, user_id)

    if existing is not None:
        note, _ = update_note(
            db,
            existing.id,
            title=title,
            content=content,
            tags=tags,
            source=source,
            source_path=path,
            from_vault=True,
            user_id=user_id,
        )
        action = "updated"
    else:
        note, _ = create_note(
            db,
            title=title,
            content=content,
            tags=tags,
            source=source,
            source_path=path,
            from_vault=True,
            user_id=user_id,
        )
        action = "created"

    if note is None:
        raise RuntimeError(f"Note disappeared during webhook upsert for {path}")

    # The notes tenancy column (#2591) is part of this base — the SyncState
    # owner is the note's real tenant.
    sync = _update_sync_state(
        db,
        note.id,
        remote_mtime,
        allow_conflict_flag=allow_conflict_flag,
        user_id=int(note.user_id or 1),
    )
    db.commit()

    logger.info("[webhook] %s note %d for path %s", action, note.id, path)
    return {
        "status": "ok",
        "note_id": note.id,
        "action": action,
        "conflict": sync.conflict,
    }
