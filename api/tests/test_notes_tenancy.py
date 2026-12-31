"""Per-user tenancy isolation for the notes domain (#2591, epic #2554).

Every notes-domain surface scopes rows by ``user_id`` (default 1, the
bootstrap admin all pre-multi-user rows backfill to). These tests drive a
second user through ``dependency_overrides`` — the same pattern
``test_focus.py::TestAuthIsolation`` uses — and assert that user 2 can
neither see nor mutate user 1's notes/tags, that tag names may repeat
across accounts, and that wikilinks never resolve across the owner
boundary.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any, cast

from database import get_db
from fastapi.testclient import TestClient
from main import app
from models.note import Note, NoteLink, Tag
from services.auth_service import get_current_user, get_current_user_or_internal
from sqlalchemy.orm import Session


@contextmanager
def as_user(db_session: Session, user_id: int) -> Iterator[TestClient]:
    """Yield a TestClient authenticated as ``user_id`` sharing the test's
    SAVEPOINT session (mirrors test_focus.py's TestAuthIsolation)."""

    def override_db():
        yield db_session

    def override_user():
        return user_id

    original = dict(app.dependency_overrides)
    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_current_user] = override_user
    app.dependency_overrides[get_current_user_or_internal] = override_user
    try:
        with TestClient(app, client=("127.0.0.1", 50000)) as other:
            yield other
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(original)


def _create_note(client: TestClient, title: str, content: str = "", tags: list[str] | None = None) -> dict[str, Any]:
    res = client.post("/notes/", json={"title": title, "content": content, "tags": tags or []})
    assert res.status_code == 201, res.text
    return cast("dict[str, Any]", res.json())


class TestNoteIsolation:
    def test_list_scopes_to_owner(self, client: TestClient, db_session: Session):
        _create_note(client, "Owner note", "mine")

        with as_user(db_session, 2) as other:
            assert other.get("/notes/").json() == []

            _create_note(other, "Other note", "theirs")
            listed = other.get("/notes/").json()
            assert [n["title"] for n in listed] == ["Other note"]

        # User 1 still sees only their own note.
        assert [n["title"] for n in client.get("/notes/").json()] == ["Owner note"]

    def test_get_update_delete_other_users_note_404(self, client: TestClient, db_session: Session):
        note = _create_note(client, "Private", "secret")

        with as_user(db_session, 2) as other:
            assert other.get(f"/notes/{note['id']}").status_code == 404
            assert other.put(f"/notes/{note['id']}", json={"title": "hijacked"}).status_code == 404
            assert other.delete(f"/notes/{note['id']}").status_code == 404

        # Untouched for the owner.
        still = client.get(f"/notes/{note['id']}")
        assert still.status_code == 200
        assert still.json()["title"] == "Private"

    def test_bulk_operations_skip_foreign_notes(self, client: TestClient, db_session: Session):
        note = _create_note(client, "Owner bulk", "x")
        own = None
        with as_user(db_session, 2) as other:
            own = _create_note(other, "Other bulk", "y")
            res = other.post("/notes/bulk-delete", json={"ids": [note["id"], own["id"]]})
            assert res.status_code == 200

        # Only user 2's note was deleted; user 1's survives.
        assert client.get(f"/notes/{note['id']}").status_code == 200
        with as_user(db_session, 2) as other:
            assert other.get(f"/notes/{own['id']}").status_code == 404

    def test_system_stats_scope_notes_and_tags(self, client: TestClient, db_session: Session):
        _create_note(client, "Counted", "x", tags=["stat-tag"])
        stats1 = client.get("/stats/system").json()
        assert stats1["notes"] == 1
        assert stats1["tags"] == 1

        with as_user(db_session, 2) as other:
            stats2 = other.get("/stats/system").json()
            assert stats2["notes"] == 0
            assert stats2["tags"] == 0


class TestTagIsolation:
    def test_tag_names_repeat_across_users(self, client: TestClient, db_session: Session):
        _create_note(client, "u1 note", "x", tags=["work"])
        with as_user(db_session, 2) as other:
            _create_note(other, "u2 note", "y", tags=["work"])

            tags = other.get("/tags/").json()
            assert [t["name"] for t in tags] == ["work"]
            assert tags[0]["note_count"] == 1

        work_tags = db_session.query(Tag).filter(Tag.name == "work").all()
        assert len(work_tags) == 2
        assert {t.user_id for t in work_tags} == {1, 2}

    def test_create_tag_endpoint_same_name_both_users(self, client: TestClient, db_session: Session):
        res1 = client.post("/tags/", json={"name": "shared"})
        assert res1.status_code == 201
        with as_user(db_session, 2) as other:
            res2 = other.post("/tags/", json={"name": "shared"})
            assert res2.status_code == 201
            # ...but a duplicate for the SAME user still conflicts.
            assert other.post("/tags/", json={"name": "shared"}).status_code == 409

    def test_tag_graph_scopes_to_owner(self, client: TestClient, db_session: Session):
        _create_note(client, "u1 graph note", "x", tags=["u1-tag"])
        with as_user(db_session, 2) as other:
            _create_note(other, "u2 graph note", "y", tags=["u2-tag"])
            graph = other.get("/tags/graph").json()
            tag_names = {n["name"] for n in graph["nodes"] if n.get("type") == "tag"}
            assert "u2-tag" in tag_names
            assert "u1-tag" not in tag_names

    def test_set_parent_rejects_foreign_parent(self, client: TestClient, db_session: Session):
        """Cross-tenant parent edges must be rejected (#2591): the owned-only
        cycle-walk alone never refuses a foreign ``parent_id``, so the parent
        lookup itself is scoped to the caller and 404s."""
        parent = client.post("/tags/", json={"name": "u1-parent"}).json()
        with as_user(db_session, 2) as other:
            child = other.post("/tags/", json={"name": "u2-child"}).json()

            res = other.put(f"/tags/{child['id']}/parent?parent_id={parent['id']}")
            assert res.status_code == 404

            # No cross-tenant edge was persisted.
            listed = [t for t in other.get("/tags/").json() if t["id"] == child["id"]]
            assert listed[0]["parent_id"] is None

    def test_set_parent_accepts_own_parent(self, client: TestClient, db_session: Session):
        with as_user(db_session, 2) as other:
            parent = other.post("/tags/", json={"name": "u2-parent"}).json()
            child = other.post("/tags/", json={"name": "u2-child-2"}).json()
            res = other.put(f"/tags/{child['id']}/parent?parent_id={parent['id']}")
            assert res.status_code == 200
            assert res.json()["parent_id"] == parent["id"]

    def test_create_tag_rejects_foreign_parent(self, client: TestClient, db_session: Session):
        parent = client.post("/tags/", json={"name": "u1-parent-2"}).json()
        with as_user(db_session, 2) as other:
            res = other.post("/tags/", json={"name": "u2-orphan", "parent_id": parent["id"]})
            assert res.status_code == 400


class TestLinkIsolation:
    def test_wikilinks_resolve_within_owner_only(self, client: TestClient, db_session: Session):
        target = _create_note(client, "Shared Title", "target body")
        with as_user(db_session, 2) as other:
            linker = _create_note(other, "Linker", "see [[Shared Title]]")

        # User 2's [[Shared Title]] must not link to user 1's note.
        assert (
            db_session.query(NoteLink)
            .filter(NoteLink.source_note_id == linker["id"], NoteLink.target_note_id == target["id"])
            .count()
            == 0
        )
        # The link row, if any target existed, would carry the author's owner id.
        assert db_session.query(NoteLink).filter(NoteLink.source_note_id == linker["id"]).count() == 0

    def test_backlinks_scoped_to_owner(self, client: TestClient, db_session: Session):
        target = _create_note(client, "Backlink Target", "x")
        linker = _create_note(client, "Owner Linker", "[[Backlink Target]]")

        res = client.get(f"/notes/{target['id']}/backlinks")
        assert res.status_code == 200
        assert any(n["id"] == linker["id"] for n in res.json())

        with as_user(db_session, 2) as other:
            # User 2 cannot even address user 1's note for backlinks.
            assert other.get(f"/notes/{target['id']}/backlinks").status_code == 404


class TestAchievementIsolation:
    def test_foreign_rows_dont_satisfy_unlock(self, client: TestClient, db_session: Session):
        """Catalog verifiers count the caller's own notes/tags only (#2591):
        user 2 cannot ride user 1's data to an achievement."""
        _create_note(client, "u1 ach note", "x", tags=["u1-ach-tag"])

        with as_user(db_session, 2) as other:
            assert other.post("/achievements/unlock", json={"achievement_key": "first_note"}).status_code == 403
            assert other.post("/achievements/unlock", json={"achievement_key": "first_tag"}).status_code == 403

        # The owner still unlocks on their own rows.
        assert client.post("/achievements/unlock", json={"achievement_key": "first_note"}).status_code == 200
        assert client.post("/achievements/unlock", json={"achievement_key": "first_tag"}).status_code == 200


class TestModelDefaults:
    def test_new_rows_default_to_bootstrap_owner(self, db_session: Session):
        """Rows written without an explicit user_id backfill to 1 — the same
        convention the migration's ``server_default='1'`` encodes (#2591)."""
        note = Note(title="legacy", content="")
        db_session.add(note)
        db_session.flush()
        assert note.user_id == 1

        tag = Tag(name="legacy-tag")
        db_session.add(tag)
        db_session.flush()
        assert tag.user_id == 1
