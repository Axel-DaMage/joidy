"""
Sync conflict management endpoints.

Provides endpoints to list and resolve sync conflicts between
Joidy and external sources (e.g. vault editors).
"""

from datetime import UTC, datetime
from typing import Any, cast

from database import get_db
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from models.note import Note
from models.sync_state import SyncState
from pydantic import BaseModel, field_validator
from services.auth_service import get_current_user
from services.client_sync import MAX_LISTED_TOMBSTONES, list_tombstones, tombstone_to_response
from services.pagination import add_pagination_headers
from services.sync_service import ConflictResolution, list_conflicts, resolve_conflict, to_utc_naive
from sqlalchemy.orm import Session

router = APIRouter(prefix="/sync", tags=["sync"])


class ResolveConflictIn(BaseModel):
    resolution: str
    merged_content: str | None = None

    @field_validator("resolution")
    @classmethod
    def resolution_must_be_valid(cls, v: str) -> str:
        v = v.lower().strip()
        if v not in ("keep_local", "keep_remote", "merge"):
            raise ValueError("resolution must be 'keep_local', 'keep_remote', or 'merge'")
        return v


@router.get("/conflicts")
def get_conflicts(db: Session = Depends(get_db), user_id: int = Depends(get_current_user)) -> Any:
    """List all notes with unresolved sync conflicts."""
    conflicts = list_conflicts(db, user_id)
    return {"conflicts": conflicts, "count": len(conflicts)}


@router.post("/resolve/{note_id}")
def resolve_note_conflict(
    note_id: int,
    payload: ResolveConflictIn,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Any:
    """Resolve a sync conflict for a specific note.

    - ``keep_local``: Discard remote changes, keep DB content.
    - ``keep_remote``: Read vault file and overwrite DB with its content.
    - ``merge``: Use ``merged_content`` as the new content for both.
    """
    if payload.resolution == "merge" and not payload.merged_content:
        raise HTTPException(
            status_code=400,
            detail="merged_content is required for merge resolution",
        )

    result = resolve_conflict(
        db,
        note_id=note_id,
        # The field_validator above already narrowed this to the Literal set.
        resolution=cast(ConflictResolution, payload.resolution),
        merged_content=payload.merged_content,
        user_id=user_id,
    )

    if result["status"] == "error":
        raise HTTPException(status_code=400, detail=result["message"])

    return result


@router.get("/tombstones")
def get_tombstones(
    response: Response,
    since: datetime | None = Query(None),
    entity_type: str | None = Query(None, max_length=50),
    limit: int = Query(200, ge=1, le=MAX_LISTED_TOMBSTONES),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Any:
    """Deletion records for incremental client sync (#2793).

    Every hard delete on a syncable entity (notes, goals) leaves a
    tombstone so a client pulling with ``since=`` learns about removals
    without a full-ID-set reconciliation. ``since`` is inclusive — the
    client replays the max ``deleted_at`` it already consumed as its next
    cursor; the boundary row repeats and is deduped client-side.
    ``entity_type`` narrows the pull to one entity kind; rows are ordered
    oldest→newest by ``deleted_at`` with a stable id tiebreak.
    """
    rows, total = list_tombstones(
        db,
        user_id=user_id,
        since=to_utc_naive(since),
        entity_type=entity_type,
        limit=limit,
        offset=offset,
    )
    add_pagination_headers(response, total=total, limit=limit, offset=offset)
    return [tombstone_to_response(t) for t in rows]


@router.get("/status")
def get_sync_status(db: Session = Depends(get_db), user_id: int = Depends(get_current_user)) -> Any:
    """Return the current vault sync status (#73).

    Provides the last sync time, the number of pending conflicts, and the
    total number of notes synced from the vault — scoped to the caller's
    tenancy (#2594). The frontend polls this on load to display a sync
    status indicator.
    """
    # Most recent successful sync across the user's notes.
    last_sync_row = (
        db.query(SyncState.last_synced_at)
        .filter(SyncState.last_synced_at.isnot(None), SyncState.user_id == user_id)
        .order_by(SyncState.last_synced_at.desc())
        .first()
    )
    last_sync_time = None
    if last_sync_row and last_sync_row[0] is not None:
        last_sync_time = last_sync_row[0].isoformat() + "Z"

    # Pending (unresolved) conflicts for the user — rides the denormalized
    # SyncState.user_id owner column (#2594).
    pending_conflicts = db.query(SyncState).filter(SyncState.conflict.is_(True), SyncState.user_id == user_id).count()

    # Total notes synced from the vault.
    total_synced = db.query(Note).filter(Note.user_id == user_id, Note.source == "obsidian").count()

    return {
        "last_sync_time": last_sync_time,
        "pending_conflicts": pending_conflicts,
        "total_synced": total_synced,
        "server_time": datetime.now(UTC).isoformat() + "Z",
    }
