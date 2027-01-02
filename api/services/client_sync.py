# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Client-sync primitives (#2793): tombstones and write idempotency.

Two additive mechanisms backing the offline-first sync engine (#2792):

- **Tombstones** — every hard-delete path records a ``SyncTombstone`` so a
  client pulling with ``GET /sync/tombstones?since=`` learns about
  deletions without a full-ID-set reconciliation.
- **Idempotency keys** — mutating POST endpoints accept an optional
  ``client_request_id`` (UUID); the first response is stored in
  ``client_idempotency`` and replayed verbatim on retry, so a write can
  never duplicate after a lost response. Generalizes the
  ``client_session_id`` precedent from ``/focus/sessions``.
"""

import json
import logging
from datetime import datetime

from models.client_sync import ClientIdempotency, SyncTombstone
from sqlalchemy import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

# entity_type values written to sync_tombstones. A tombstone is recorded for
# every hard delete a sync client can hold a local copy of — notes and goals
# today (mood entries and focus sessions have no delete path).
ENTITY_NOTE = "note"
ENTITY_GOAL = "goal"

# Endpoint keys stored in client_idempotency.endpoint — the logical route
# the key was minted against, so the same UUID on a different endpoint is a
# different request.
ENDPOINT_NOTES_CREATE = "POST /notes/"
ENDPOINT_GOALS_CREATE = "POST /goals/"
ENDPOINT_MOOD_CREATE = "POST /mood/"

# Bound on the tombstone pull (#2275 precedent): sync pages are generous but
# never unbounded — overflow rows surface on the next pull via the since
# cursor.
MAX_LISTED_TOMBSTONES = 1000


def record_tombstone(
    db: Session,
    *,
    entity_type: str,
    entity_id: int,
    user_id: int,
    deleted_by: str = "api",
) -> None:
    """Record a hard deletion inside the caller's transaction.

    Bookkeeping must never fail the delete itself — no unique constraint on
    (entity_type, entity_id), so a double-record degrades to a duplicate
    tombstone row the client dedupes instead of a 500.
    """
    db.add(
        SyncTombstone(
            user_id=user_id,
            entity_type=entity_type,
            entity_id=entity_id,
            deleted_by=deleted_by,
        )
    )


def record_tombstones_bulk(
    db: Session,
    *,
    entity_type: str,
    entity_ids: list[int],
    user_id: int,
    deleted_by: str = "api",
) -> int:
    """Set-level counterpart of :func:`record_tombstone` for batched deletes.

    One executemany INSERT — same statement-count discipline as
    ``bulk_delete_notes`` (#1520). Returns the number of tombstones written.
    """
    if not entity_ids:
        return 0
    db.execute(
        insert(SyncTombstone),
        [
            {
                "user_id": user_id,
                "entity_type": entity_type,
                "entity_id": entity_id,
                "deleted_by": deleted_by,
            }
            for entity_id in entity_ids
        ],
    )
    return len(entity_ids)


def list_tombstones(
    db: Session,
    *,
    user_id: int,
    since: datetime | None = None,
    entity_type: str | None = None,
    limit: int = 200,
    offset: int = 0,
) -> tuple[list[SyncTombstone], int]:
    """Deletion records for incremental pull, oldest first.

    ``since`` is inclusive (the pull cursor is the max ``deleted_at`` the
    client already consumed — replaying the boundary row is cheap and
    closes the same-timestamp gap). Ordered by ``deleted_at`` with an ``id``
    tiebreak so pagination is stable.
    """
    query = db.query(SyncTombstone).filter(SyncTombstone.user_id == user_id)
    if since is not None:
        query = query.filter(SyncTombstone.deleted_at >= since)
    if entity_type is not None:
        query = query.filter(SyncTombstone.entity_type == entity_type)
    total = query.count()
    rows = query.order_by(SyncTombstone.deleted_at.asc(), SyncTombstone.id.asc()).offset(offset).limit(limit).all()
    return rows, total


def find_replay(
    db: Session,
    *,
    user_id: int,
    endpoint: str,
    client_request_id: str,
) -> dict | None:
    """Return the stored response for an idempotency key, or ``None``."""
    row = (
        db.query(ClientIdempotency)
        .filter(
            ClientIdempotency.user_id == user_id,
            ClientIdempotency.endpoint == endpoint,
            ClientIdempotency.client_request_id == client_request_id,
        )
        .first()
    )
    if row is None or row.response_json is None:
        return None
    try:
        payload = json.loads(row.response_json)
    except (TypeError, ValueError):  # corrupt row — treat as no replay
        return None
    return payload if isinstance(payload, dict) else None


def store_replay(
    db: Session,
    *,
    user_id: int,
    endpoint: str,
    client_request_id: str,
    entity_type: str | None,
    entity_id: int | None,
    response: dict,
) -> dict | None:
    """Persist the first response under the idempotency key.

    Returns ``None`` on success. When a racing request with the same key
    already committed its row, the unique constraint fires — the loser's
    entity write stands (its response matched the request) but the caller
    replays the winner's stored payload, returned here, so concurrent
    duplicates still converge on one canonical response (#2793).
    """
    row = ClientIdempotency(
        user_id=user_id,
        endpoint=endpoint,
        client_request_id=client_request_id,
        entity_type=entity_type,
        entity_id=entity_id,
        response_json=json.dumps(response),
    )
    db.add(row)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        return find_replay(db, user_id=user_id, endpoint=endpoint, client_request_id=client_request_id)
    return None


def tombstone_to_response(tombstone: SyncTombstone) -> dict:
    return {
        "entity_type": tombstone.entity_type,
        "entity_id": tombstone.entity_id,
        "deleted_by": tombstone.deleted_by,
        "deleted_at": tombstone.deleted_at.isoformat() + "Z" if tombstone.deleted_at else None,
    }
