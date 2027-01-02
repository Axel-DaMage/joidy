"""Client-sync foundation tests (#2793).

Covers the offline-first contract added for mobile/desktop sync:
incremental ``updated_since`` pulls on the list endpoints, the
``GET /sync/tombstones`` deletion feed, ``client_request_id`` idempotent
POSTs, and the ``expected_updated_at`` optimistic etag on PUT /notes/{id}.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import cast

from models.client_sync import SyncTombstone
from models.note import Note

EPOCH = "2000-01-01T00:00:00Z"


def _create_note(client, title: str, content: str = "body") -> dict:
    resp = client.post("/notes/", json={"title": title, "content": content})
    assert resp.status_code == 201
    return cast(dict, resp.json())


def _tombstones(client, **params) -> list[dict]:
    resp = client.get("/sync/tombstones", params=params)
    assert resp.status_code == 200
    return cast(list[dict], resp.json())


# ---------------------------------------------------------------------------
# Incremental pulls — updated_since
# ---------------------------------------------------------------------------


def test_notes_updated_since_returns_only_changed_oldest_first(client):
    _create_note(client, "sync-a")
    _create_note(client, "sync-b")
    _create_note(client, "sync-c")

    resp = client.get("/notes/", params={"updated_since": EPOCH})
    assert resp.status_code == 200
    rows = resp.json()
    titles = [r["title"] for r in rows]
    assert titles == ["sync-a", "sync-b", "sync-c"]
    # Ascending updated_at order — the client stores the last row's
    # timestamp as its next cursor.
    stamps = [r["updated_at"] for r in rows]
    assert stamps == sorted(stamps)

    # Inclusive cursor: replaying the last seen timestamp repeats every row
    # sharing it (clock granularity can tie several rows, e.g. second-level
    # CURRENT_TIMESTAMP on SQLite) — the client dedupes by id.
    resp = client.get("/notes/", params={"updated_since": stamps[-1]})
    assert resp.status_code == 200
    boundary = resp.json()
    assert boundary
    assert all(r["updated_at"] == stamps[-1] for r in boundary)
    assert boundary[-1]["title"] == "sync-c"
    # A cursor past every row returns nothing.
    assert client.get("/notes/", params={"updated_since": "2999-01-01T00:00:00Z"}).json() == []


def test_notes_updated_since_picks_up_later_edits(client):
    note = _create_note(client, "sync-edit")
    first = client.get("/notes/", params={"updated_since": EPOCH}).json()
    cursor = first[-1]["updated_at"]

    resp = client.put(f"/notes/{note['id']}", json={"title": "sync-edit-v2"})
    assert resp.status_code == 200

    rows = client.get("/notes/", params={"updated_since": cursor}).json()
    assert [r["title"] for r in rows] == ["sync-edit-v2"]


def test_notes_list_defers_content_unless_include_content(client):
    _create_note(client, "sync-body", content="full body text")

    rows = client.get("/notes/").json()
    assert rows[0]["content"] == ""

    rows = client.get("/notes/", params={"include_content": "true"}).json()
    assert rows[0]["content"] == "full body text"


def test_goals_updated_since_pull(client):
    resp = client.post("/goals/", json={"title": "sync goal", "target_value": 1})
    assert resp.status_code == 201
    goal_id = resp.json()["id"]

    rows = client.get("/goals/", params={"updated_since": EPOCH}).json()
    assert [g["id"] for g in rows] == [goal_id]

    cursor = rows[-1]["updated_at"]
    # A future cursor returns nothing.
    assert client.get("/goals/", params={"updated_since": "2999-01-01T00:00:00Z"}).json() == []
    # The boundary cursor repeats the row (inclusive semantics).
    assert [g["id"] for g in client.get("/goals/", params={"updated_since": cursor}).json()] == [goal_id]


def test_mood_history_updated_since_pull(client):
    resp = client.post("/mood/", json={"score": 4})
    assert resp.status_code in (200, 201)

    rows = client.get("/mood/history", params={"updated_since": EPOCH}).json()
    assert len(rows) == 1
    assert rows[0]["score"] == 4

    assert client.get("/mood/history", params={"updated_since": "2999-01-01T00:00:00Z"}).json() == []


# ---------------------------------------------------------------------------
# Tombstones
# ---------------------------------------------------------------------------


def test_note_delete_records_tombstone(client, db_session):
    note = _create_note(client, "doomed")

    resp = client.delete(f"/notes/{note['id']}")
    assert resp.status_code == 204

    rows = _tombstones(client, entity_type="note")
    assert len(rows) == 1
    assert rows[0]["entity_id"] == note["id"]
    assert rows[0]["entity_type"] == "note"
    assert rows[0]["deleted_by"] == "api"
    # And the note itself is really gone.
    assert db_session.query(Note).filter(Note.id == note["id"]).first() is None


def test_note_bulk_delete_records_one_tombstone_per_note(client):
    ids = [_create_note(client, f"bulk-{i}")["id"] for i in range(3)]

    resp = client.post("/notes/bulk-delete", json={"ids": ids})
    assert resp.status_code == 200

    rows = _tombstones(client, entity_type="note")
    assert sorted(r["entity_id"] for r in rows) == sorted(ids)


def test_goal_delete_records_tombstone(client):
    resp = client.post("/goals/", json={"title": "doomed goal", "target_value": 1})
    assert resp.status_code == 201
    goal_id = resp.json()["id"]

    resp = client.delete(f"/goals/{goal_id}")
    assert resp.status_code in (200, 204)

    rows = _tombstones(client, entity_type="goal")
    assert len(rows) == 1
    assert rows[0]["entity_id"] == goal_id


def test_tombstones_since_and_type_filters(client, db_session):
    base = datetime(2026, 1, 1, 12, 0, 0)
    for i in range(3):
        db_session.add(
            SyncTombstone(
                entity_type="note",
                entity_id=1000 + i,
                user_id=1,
                deleted_at=base.replace(minute=i),
            )
        )
    db_session.add(SyncTombstone(entity_type="goal", entity_id=2000, user_id=1, deleted_at=base - timedelta(minutes=1)))
    db_session.commit()

    rows = _tombstones(client)
    assert len(rows) == 4
    # Oldest → newest with the goal (deleted first) ahead of later notes.
    assert rows[0]["entity_id"] == 2000

    rows = _tombstones(client, entity_type="note")
    assert [r["entity_id"] for r in rows] == [1000, 1001, 1002]

    # Inclusive since: the boundary row repeats.
    rows = _tombstones(client, since=base.replace(minute=1).isoformat() + "Z")
    assert [r["entity_id"] for r in rows] == [1001, 1002]


# ---------------------------------------------------------------------------
# client_request_id idempotency
# ---------------------------------------------------------------------------


def test_post_notes_client_request_id_replays_first_response(client, db_session):
    key = str(uuid.uuid4())
    body = {"title": "idempotent note", "content": "once", "client_request_id": key}

    first = client.post("/notes/", json=body)
    assert first.status_code == 201
    second = client.post("/notes/", json=body)
    assert second.status_code == 201

    assert second.json()["id"] == first.json()["id"]
    assert db_session.query(Note).filter(Note.title == "idempotent note").count() == 1

    # A different key is a different request → a second note is allowed.
    other = client.post("/notes/", json={**body, "client_request_id": str(uuid.uuid4())})
    assert other.status_code == 201
    assert other.json()["id"] != first.json()["id"]


def test_post_goals_client_request_id_replays_first_response(client):
    key = str(uuid.uuid4())
    body = {"title": "idempotent goal", "target_value": 1, "client_request_id": key}

    first = client.post("/goals/", json=body)
    assert first.status_code == 201
    second = client.post("/goals/", json=body)
    assert second.status_code == 201
    assert second.json()["id"] == first.json()["id"]


def test_post_mood_client_request_id_replays_first_response(client):
    key = str(uuid.uuid4())
    body = {"score": 5, "note": "keyed", "client_request_id": key}

    first = client.post("/mood/", json=body)
    assert first.status_code in (200, 201)
    second = client.post("/mood/", json=body)
    assert second.status_code in (200, 201)
    assert second.json() == first.json()


def test_client_request_id_scoped_per_endpoint(client):
    """The same UUID on a different endpoint is a different request."""
    key = str(uuid.uuid4())
    note = client.post("/notes/", json={"title": "scoped", "client_request_id": key})
    assert note.status_code == 201
    goal = client.post("/goals/", json={"title": "scoped goal", "target_value": 1, "client_request_id": key})
    assert goal.status_code == 201
    assert goal.json()["id"] != note.json()["id"]


# ---------------------------------------------------------------------------
# expected_updated_at optimistic etag on PUT /notes/{id}
# ---------------------------------------------------------------------------


def test_put_note_expected_updated_at_match_succeeds(client):
    note = _create_note(client, "etag note")

    resp = client.put(
        f"/notes/{note['id']}",
        json={"title": "etag note v2", "expected_updated_at": note["updated_at"]},
    )
    assert resp.status_code == 200
    assert resp.json()["title"] == "etag note v2"


def test_put_note_expected_updated_at_mismatch_conflicts(client):
    note = _create_note(client, "stale etag")

    resp = client.put(
        f"/notes/{note['id']}",
        json={"title": "should not land", "expected_updated_at": EPOCH},
    )
    assert resp.status_code == 409

    # The rejected write did not touch the row.
    current = client.get(f"/notes/{note['id']}").json()
    assert current["title"] == "stale etag"


def test_put_note_without_etag_keeps_last_writer_wins(client):
    note = _create_note(client, "no etag")
    resp = client.put(f"/notes/{note['id']}", json={"title": "no etag v2"})
    assert resp.status_code == 200
