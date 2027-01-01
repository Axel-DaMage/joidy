"""
Sync conflict detection and resolution service.

Detects simultaneous changes to the same note from Joidy (local) and
the vault (remote), and provides resolution strategies.

Conflict detection is timestamp-based: if ``local_mtime`` and
``remote_mtime`` differ beyond a tolerance window, the note is flagged
as conflicted. Resolution options:
  - ``keep_local``: discard remote changes, keep DB content
  - ``keep_remote``: accept remote content, overwrite DB
  - ``merge``: manually provided content overrides both
"""

import logging
from datetime import UTC, datetime
from typing import Literal

from config import settings
from models.note import Note
from models.sync_state import SyncState
from services.note_service import update_note
from services.vault_paths import open_confined_vault_file, resolve_confined_source_path
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

ConflictResolution = Literal["keep_local", "keep_remote", "merge"]

# Tolerance in seconds — mtimes within this window are considered equal
CONFLICT_TOLERANCE_SECONDS = 2

# Bound on the conflict listing (#2275): ``GET /sync/conflicts`` used to
# hydrate every conflicted ``(SyncState, Note)`` join row. A generous cap
# plus a deterministic order keeps the response bounded; conflicts beyond
# the cap resurface on the next call.
MAX_LISTED_CONFLICTS = 500


def to_utc_naive(dt: datetime | None) -> datetime | None:
    """Normalize a datetime to naive UTC for storage in DateTime columns.

    Aware datetimes are converted to UTC then stripped of tzinfo. Naive
    datetimes are assumed to already be UTC. Without this, PostgreSQL
    converts aware values into the session timezone before storing, so
    reads back interpret them as local and conflict detection misfires
    whenever the DB timezone is not UTC.
    """
    if dt is None:
        return None
    if dt.tzinfo is not None:
        return dt.astimezone(UTC).replace(tzinfo=None)
    return dt


def detect_conflict(
    local_mtime: datetime | None,
    remote_mtime: datetime | None,
) -> bool:
    """Return True if local and remote mtimes differ beyond tolerance."""
    if local_mtime is None or remote_mtime is None:
        return False

    def _to_utc(dt: datetime) -> datetime:
        if dt.tzinfo is None:
            return dt.replace(tzinfo=UTC)
        return dt.astimezone(UTC)

    diff = abs((_to_utc(local_mtime) - _to_utc(remote_mtime)).total_seconds())
    return diff > CONFLICT_TOLERANCE_SECONDS


def list_conflicts(db: Session, user_id: int = 1) -> list[dict]:
    """Return up to ``MAX_LISTED_CONFLICTS`` notes with unresolved sync conflicts.

    Scoping rides the denormalized ``SyncState.user_id`` (#2594) so the
    listing never depends on whichever tenancy column the notes domain
    carries.
    """
    rows = (
        db.query(SyncState, Note)
        .join(Note, SyncState.note_id == Note.id)
        .filter(SyncState.conflict.is_(True), SyncState.user_id == user_id)
        .order_by(Note.id)
        .limit(MAX_LISTED_CONFLICTS)
        .all()
    )
    return [
        {
            "note_id": note.id,
            "title": note.title,
            "source_path": note.source_path,
            "local_mtime": sync.local_mtime.isoformat() + "Z" if sync.local_mtime else None,
            "remote_mtime": sync.remote_mtime.isoformat() + "Z" if sync.remote_mtime else None,
            "last_synced_at": sync.last_synced_at.isoformat() + "Z" if sync.last_synced_at else None,
        }
        for sync, note in rows
    ]


def resolve_conflict(
    db: Session,
    note_id: int,
    resolution: ConflictResolution,
    merged_content: str | None = None,
    user_id: int = 1,
) -> dict:
    """Resolve a sync conflict for a note.

    Args:
        note_id: The ID of the conflicted note.
        resolution: How to resolve — keep_local, keep_remote, or merge.
        merged_content: Required for "merge" resolution. The manually
            merged content that overrides both local and remote.

    Returns:
        Dict with resolution status.
    """
    # Scope on the denormalized owner (#2594): a conflict row from another
    # tenant resolves as "not found", never as writable. The note lookup
    # stays owner-scoped too — either miss is a "not found".
    sync = db.query(SyncState).filter(SyncState.note_id == note_id, SyncState.user_id == user_id).first()
    note = db.query(Note).filter(Note.id == note_id, Note.user_id == user_id).first()

    if sync is None or note is None:
        return {"status": "error", "message": "Note or sync state not found"}

    if not sync.conflict:
        return {"status": "ok", "message": "No conflict to resolve", "note_id": note_id}

    if resolution == "keep_local":
        # Keep DB content as-is, just clear the conflict flag
        sync.conflict = False
        sync.last_synced_at = to_utc_naive(datetime.now(UTC))
        db.commit()
        logger.info("[sync] Resolved conflict for note %d: keep_local", note_id)

    elif resolution == "keep_remote":
        # Accept remote content — read from the vault file. The source path is
        # confined exactly like write_to_vault (#1287, #1314): realpath +
        # commonpath against the vault root, ``.md`` only, no hidden dirs or
        # hidden directories — so a stored path can never exfiltrate a file outside
        # the vault (e.g. through a planted symlink). Every failure below
        # returns the same generic message: distinguishing "outside vault"
        # from "does not exist" would leak a file-existence oracle (#1314).
        if not settings.vault_path or not note.source_path:
            return {"status": "error", "message": "Cannot read remote vault file"}

        full_path = resolve_confined_source_path(note.source_path, user_id=user_id)
        if full_path is None:
            return {"status": "error", "message": "Cannot read remote vault file"}

        try:
            with open_confined_vault_file(full_path, "r", user_id=user_id) as f:
                remote_content = f.read()
        except Exception:
            logger.warning("[sync] keep_remote: cannot read %s", full_path, exc_info=True)
            return {"status": "error", "message": "Cannot read remote vault file"}

        update_note(
            db,
            note_id,
            content=remote_content,
            from_vault=True,
            rebuild_derived_data=False,
            user_id=user_id,
        )
        sync.conflict = False
        sync.local_mtime = to_utc_naive(sync.remote_mtime)
        sync.last_synced_at = to_utc_naive(datetime.now(UTC))
        db.commit()
        logger.info("[sync] Resolved conflict for note %d: keep_remote", note_id)

    elif resolution == "merge":
        if merged_content is None:
            return {"status": "error", "message": "merged_content is required for merge resolution"}

        update_note(
            db,
            note_id,
            content=merged_content,
            from_vault=False,
            rebuild_derived_data=False,
            user_id=user_id,
        )
        sync.conflict = False
        now = to_utc_naive(datetime.now(UTC))
        sync.local_mtime = now
        sync.remote_mtime = now
        sync.last_synced_at = now
        db.commit()
        logger.info("[sync] Resolved conflict for note %d: merge", note_id)

    else:
        return {"status": "error", "message": f"Unknown resolution: {resolution}"}

    return {"status": "ok", "note_id": note_id, "resolution": resolution}


def _note_owner(db: Session, note_id: int) -> int:
    """Owner of ``note_id`` — falls back to 1 (the bootstrap tenant) when the
    note is gone or the column is unset."""
    return db.query(Note.user_id).filter(Note.id == note_id).scalar() or 1


def update_local_mtime(db: Session, note_id: int, user_id: int | None = None) -> None:
    """Record the current time as local_mtime for a note.

    Called when a note is created or updated from Joidy (not from vault).
    ``user_id`` stamps the denormalized owner on newly created rows (#2594);
    when omitted it is read back from the note.
    """
    sync = db.query(SyncState).filter(SyncState.note_id == note_id).first()
    if not sync:
        owner = user_id if user_id is not None else _note_owner(db, note_id)
        sync = SyncState(note_id=note_id, user_id=owner)
        db.add(sync)
    sync.local_mtime = to_utc_naive(datetime.now(UTC))
    db.flush()
