"""Regression tests for #1828 — anti-farming hardening on vault/import ingestion.

Two invariants:

- Ingested pre-existing content — the vault watcher (``X-From-Vault`` /
  ``X-Bulk-Import``), the Obsidian webhook, and the internal-only
  ``obsidian``/``import`` provenance labels — must never award XP or
  streak/first-of-day credit: not the creation event, and not one
  ``tag_added`` award per tag the file happens to carry. Live watcher writes
  cannot be distinguished from migration/sync drops, so the rule is
  deliberately conservative.
- Deletion reversal reconciles with the ``XPEvent`` ledger: it reverts the
  actual recorded lifetime award (``note_created`` plus the creation-time
  ``tag_added`` rows and every ``note_edited`` row attributed to the note),
  never a flat assumed value — so an imported note that earned nothing
  reverts zero, and create→edit→delete churn cannot farm ``note_edited`` XP.
"""

import json

from fastapi.testclient import TestClient
from models.gamification import UserStats, XPEvent
from models.note import Note
from services.gamification_engine import _today_utc, xp_for
from services.note_service import bulk_delete_notes, create_note, delete_note, update_note
from sqlalchemy.orm import Session

_VAULT_HEADERS = {"X-From-Vault": "1", "X-Bulk-Import": "1"}


def _xp_events(db_session: Session, *event_types: str) -> list[XPEvent]:
    return db_session.query(XPEvent).filter(XPEvent.event_type.in_(event_types)).all()


def _stats(db_session: Session) -> UserStats | None:
    return db_session.query(UserStats).filter(UserStats.id == 1).first()


def _require_stats(db_session: Session) -> UserStats:
    stats = _stats(db_session)
    assert stats is not None
    return stats


def _seed_active_today(db_session: Session) -> UserStats:
    """Suppress the first-of-day ``daily_activity`` bonus so award totals in
    these tests are exactly the creation-path events."""
    stats = UserStats(id=1, total_xp=0, current_streak=1, last_activity_date=_today_utc())
    db_session.add(stats)
    db_session.flush()
    return stats


# ── Import ingestion awards nothing ──────────────────────────────────────────


def test_vault_import_create_awards_no_xp(client: TestClient, db_session: Session, worker_headers):
    """An obsidian-sourced note ingested with multiple tags earns zero XP —
    no note_imported_obsidian and no per-tag tag_added awards (#1828)."""
    resp = client.post(
        "/notes/",
        json={
            "title": "Imported",
            "content": "pre-existing vault content",
            "tags": ["alpha", "beta", "gamma"],
            "source": "obsidian",
            "source_path": "/vault/imported.md",
        },
        headers={**worker_headers, **_VAULT_HEADERS},
    )
    assert resp.status_code == 201
    assert resp.json()["gamification"]["xp_awarded"] == 0
    assert _xp_events(db_session, "note_created", "note_imported_obsidian", "tag_added") == []

    # Streak/first-of-day state is untouched by the import.
    stats = _stats(db_session)
    assert stats is None or (stats.total_xp == 0 and stats.current_streak == 0 and stats.last_activity_date is None)


def test_internal_only_sources_award_no_xp(client: TestClient, db_session: Session, worker_headers):
    """``obsidian``/``import`` provenance is ingestion even without the vault
    trust headers — an internal client posting them still earns zero (#1828)."""
    for source in ("obsidian", "import"):
        resp = client.post(
            "/notes/",
            json={
                "title": f"via {source}",
                "content": "x",
                "tags": ["t1", "t2"],
                "source": source,
                "source_path": f"/vault/{source}-note.md",
            },
            headers=worker_headers,
        )
        assert resp.status_code == 201
        assert resp.json()["source"] == source
        assert resp.json()["gamification"]["xp_awarded"] == 0
    assert _xp_events(db_session, "note_created", "note_imported_obsidian", "tag_added") == []


def test_bulk_import_of_many_notes_does_not_farm(client: TestClient, db_session: Session, worker_headers):
    """Importing a 500+ note vault in one pass yields zero XP and zero streak."""
    for i in range(500):
        resp = client.post(
            "/notes/",
            json={
                "title": f"bulk-{i}",
                "content": "migrated content",
                "tags": [f"tag-{i}", "shared"],
                "source": "obsidian",
                "source_path": f"/vault/bulk-{i}.md",
            },
            headers={**worker_headers, **_VAULT_HEADERS},
        )
        assert resp.status_code == 201
    assert _xp_events(db_session, "note_created", "note_imported_obsidian", "tag_added") == []
    stats = _stats(db_session)
    assert stats is None or stats.total_xp == 0


def test_repeated_import_of_same_file_does_not_farm(client: TestClient, db_session: Session, worker_headers):
    """Re-importing the same source_path hits the dedup path — still zero XP."""
    payload = {
        "title": "reimported",
        "content": "same file",
        "tags": ["dup"],
        "source": "obsidian",
        "source_path": "/vault/reimported.md",
    }
    headers = {**worker_headers, **_VAULT_HEADERS}
    for _ in range(3):
        assert client.post("/notes/", json=payload, headers=headers).status_code == 201
    assert db_session.query(Note).filter(Note.source_path == "/vault/reimported.md").count() == 1
    assert _xp_events(db_session, "note_created", "note_imported_obsidian", "tag_added") == []


def test_vault_watcher_update_awards_no_xp(client: TestClient, db_session: Session, worker_headers):
    """A watcher/webhook update (``X-From-Vault``) is ingestion too — no
    note_edited XP and no streak credit (#1828)."""
    resp = client.post(
        "/notes/",
        json={
            "title": "watched",
            "content": "original",
            "tags": [],
            "source": "obsidian",
            "source_path": "/vault/watched.md",
        },
        headers={**worker_headers, "X-From-Vault": "1"},
    )
    note_id = resp.json()["id"]

    resp = client.put(
        f"/notes/{note_id}",
        json={"content": "rewritten " * 50},
        headers={**worker_headers, "X-From-Vault": "1"},
    )
    assert resp.status_code == 200
    assert resp.json()["gamification"]["xp_awarded"] == 0
    assert _xp_events(db_session, "note_edited") == []


def test_goal_generated_backing_note_awards_no_xp(client: TestClient, db_session: Session):
    """The boilerplate backing note auto-created with a goal is system-generated,
    not substantive user work: creating/deleting goals cannot farm note XP."""
    resp = client.post("/goals/", json={"title": "Boilerplate goal", "description": "", "temporality": "ONEOFF"})
    assert resp.status_code == 201, resp.text
    note_id = resp.json()["note_id"]
    note = db_session.query(Note).filter(Note.id == note_id).one()
    assert len(note.content.strip()) >= 12  # suppression is provenance, not the floor
    assert _xp_events(db_session, "note_created", "tag_added") == []
    stats = _stats(db_session)
    assert stats is None or stats.total_xp == 0

    assert client.delete(f"/goals/{resp.json()['id']}").status_code == 204
    stats = _stats(db_session)
    assert stats is None or stats.total_xp == 0
    assert _xp_events(db_session, "note_created", "tag_added", "note_deleted") == []


# ── Genuine user activity still earns XP ──────────────────────────────────────


def test_joidy_note_still_awards_creation_and_tag_xp(client: TestClient, db_session: Session):
    """A normal user-created note keeps its existing reward: note_created
    plus one tag_added per tag — now carrying note_id metadata so deletion
    reversal can attribute them (#1828)."""
    resp = client.post(
        "/notes/",
        # Substantive content — the substance floor (#1828) floors short notes.
        json={"title": "Genuine", "content": "real work worth rewarding", "tags": ["a", "b"]},
    )
    assert resp.status_code == 201
    note_id = resp.json()["id"]
    assert resp.json()["gamification"]["xp_awarded"] == xp_for("note_created", db_session, 10)

    created = _xp_events(db_session, "note_created")
    tags = _xp_events(db_session, "tag_added")
    assert len(created) == 1
    assert len(tags) == 2
    for event in [*created, *tags]:
        assert json.loads(event.metadata_json)["note_id"] == note_id


# ── Deletion reversal reconciles with the ledger ──────────────────────────────


def test_delete_reverts_recorded_creation_award(client: TestClient, db_session: Session):
    """Deleting a note reverts exactly what creation recorded: note_created +
    the creation-time tag_added rows — not a flat assumed amount (#1828)."""
    _seed_active_today(db_session)
    resp = client.post(
        "/notes/",
        json={"title": "doomed", "content": "substantive doomed content", "tags": ["a", "b", "c"]},
    )
    note_id = resp.json()["id"]
    # Derive the expected award from the ledger itself: same-type repeats
    # within the day decay (#1828), so flat `xp_for` math no longer applies.
    expected = sum(e.xp for e in _xp_events(db_session, "note_created", "tag_added"))
    assert expected > 0
    assert _require_stats(db_session).total_xp == expected

    assert client.delete(f"/notes/{note_id}").status_code == 204

    stats = _require_stats(db_session)
    assert stats.total_xp == 0
    deleted = _xp_events(db_session, "note_deleted")
    assert len(deleted) == 1
    assert deleted[0].xp == -expected
    # The ledger reconciles: every recorded XP is accounted for.
    assert sum(e.xp for e in db_session.query(XPEvent).all()) == stats.total_xp


def test_delete_imported_note_reverts_zero(client: TestClient, db_session: Session, worker_headers):
    """An imported note was awarded nothing, so deleting it must not subtract
    the old flat note_created amount (#1828)."""
    _seed_active_today(db_session)
    resp = client.post(
        "/notes/",
        json={
            "title": "imported",
            "content": "x",
            "tags": ["a", "b"],
            "source": "obsidian",
            "source_path": "/vault/imported-delete.md",
        },
        headers={**worker_headers, **_VAULT_HEADERS},
    )
    note_id = resp.json()["id"]
    assert _require_stats(db_session).total_xp == 0

    assert client.delete(f"/notes/{note_id}").status_code == 204

    assert _require_stats(db_session).total_xp == 0
    assert _xp_events(db_session, "note_deleted") == []


def test_create_delete_churn_nets_zero(client: TestClient, db_session: Session):
    """Create→delete cycles cannot farm: each deletion reverts exactly the
    XP that creation recorded, so repeated churn accumulates zero (#1828)."""
    _seed_active_today(db_session)
    for i in range(3):
        resp = client.post(
            "/notes/",
            json={"title": f"churn-{i}", "content": f"churned content {i} with substance", "tags": ["farm"]},
        )
        note_id = resp.json()["id"]
        # Each cycle really did award something first — the reversal is what
        # brings the total back to zero, not a substance floor.
        assert resp.json()["gamification"]["xp_awarded"] > 0
        assert client.delete(f"/notes/{note_id}").status_code == 204
    assert _require_stats(db_session).total_xp == 0


def test_bulk_delete_reverts_each_recorded_award(db_session: Session):
    """bulk_delete reverts each note's own recorded creation award — an
    imported note (0 XP) alongside a genuine note reverts only the genuine
    award (#1828)."""
    _seed_active_today(db_session)
    genuine, _ = create_note(
        db_session,
        title="genuine",
        content="genuine substantive content",
        tags=["t1", "t2"],
        source="joidy",
        source_path=None,
        rebuild_derived_data=False,
    )
    assert genuine is not None
    imported, _ = create_note(
        db_session,
        title="imported",
        content="x",
        tags=["t1", "t2"],
        source="obsidian",
        source_path=None,
        from_vault=True,
        rebuild_derived_data=False,
    )
    assert imported is not None
    # Ledger-derived: tag_added repeats within the day decay (#1828).
    genuine_award = _require_stats(db_session).total_xp
    assert genuine_award > 0
    # The bulk delete's commit expires ORM objects — capture ids beforehand.
    genuine_id, imported_id = genuine.id, imported.id

    assert bulk_delete_notes(db_session, [genuine_id, imported_id]) == 2

    assert _require_stats(db_session).total_xp == 0
    deleted = _xp_events(db_session, "note_deleted")
    assert len(deleted) == 1
    assert deleted[0].xp == -genuine_award
    assert json.loads(deleted[0].metadata_json)["note_id"] == genuine_id


def test_imported_note_delete_via_service_reverts_zero(db_session: Session):
    """Service-level guard: an obsidian create awards nothing, and its
    deletion leaves UserStats untouched (#1828)."""
    _seed_active_today(db_session)
    note, gami = create_note(
        db_session,
        title="imported",
        content="x",
        tags=["t1"],
        source="obsidian",
        source_path=None,
        from_vault=True,
        rebuild_derived_data=False,
    )
    assert note is not None
    assert gami is not None
    assert gami.xp_awarded == 0
    assert delete_note(db_session, note.id) is True
    assert _require_stats(db_session).total_xp == 0


# ── Edit XP is reverted on deletion too ──────────────────────────────────────


def test_create_edit_delete_churn_nets_zero(client: TestClient, db_session: Session):
    """Create→edit→delete cycles cannot farm ``note_edited`` XP: the delete
    reverts the edit award recorded in the ledger along with creation (#1828
    follow-up)."""
    _seed_active_today(db_session)
    resp = client.post(
        "/notes/",
        json={"title": "edit-churn", "content": "original substantive content", "tags": ["farm"]},
    )
    note_id = resp.json()["id"]

    resp = client.put(f"/notes/{note_id}", json={"content": "substantially edited " * 10})
    assert resp.status_code == 200
    assert resp.json()["gamification"]["xp_awarded"] == xp_for("note_edited", db_session, 5)
    edited = _xp_events(db_session, "note_edited")
    assert len(edited) == 1
    assert json.loads(edited[0].metadata_json)["note_id"] == note_id

    # All first-of-type awards: flat table values apply (no decay yet).
    expected = (
        xp_for("note_created", db_session, 10)
        + xp_for("tag_added", db_session, 3)
        + xp_for("note_edited", db_session, 5)
    )
    assert _require_stats(db_session).total_xp == expected

    assert client.delete(f"/notes/{note_id}").status_code == 204

    stats = _require_stats(db_session)
    assert stats.total_xp == 0
    deleted = _xp_events(db_session, "note_deleted")
    assert len(deleted) == 1
    assert deleted[0].xp == -expected
    assert json.loads(deleted[0].metadata_json)["note_id"] == note_id
    # The ledger reconciles: every recorded XP is accounted for.
    assert sum(e.xp for e in db_session.query(XPEvent).all()) == stats.total_xp


def test_repeated_edits_are_all_reverted_on_delete(db_session: Session):
    """Every ``note_edited`` row attributed to the note is summed into the
    reversal — multiple edits leave nothing behind (#1828 follow-up)."""
    _seed_active_today(db_session)
    note, _ = create_note(
        db_session,
        title="multi-edit",
        content="original substantive content",
        tags=[],
        source="joidy",
        source_path=None,
        rebuild_derived_data=False,
    )
    assert note is not None
    note_id = note.id
    # Each revision must clear the 50-char edit-delta floor (#1828) — grow
    # monotonically so every delta is >= 50.
    for i in range(3):
        update_note(db_session, note_id, content=f"revision {i}: " + "p" * (60 * (i + 1)), rebuild_derived_data=False)
    # Ledger-derived: repeated note_edited awards decay within the day.
    expected = sum(e.xp for e in _xp_events(db_session, "note_created", "note_edited"))
    assert expected > xp_for("note_created", db_session, 10)  # edits really paid
    assert _require_stats(db_session).total_xp == expected

    assert delete_note(db_session, note_id) is True

    assert _require_stats(db_session).total_xp == 0
    deleted = _xp_events(db_session, "note_deleted")
    assert len(deleted) == 1
    assert deleted[0].xp == -expected


def test_vault_update_then_delete_reverts_zero(client: TestClient, db_session: Session, worker_headers):
    """An imported note updated by the watcher earned nothing at either step,
    so deleting it leaves UserStats untouched (#1828 follow-up)."""
    _seed_active_today(db_session)
    headers = {**worker_headers, "X-From-Vault": "1"}
    resp = client.post(
        "/notes/",
        json={
            "title": "watched-delete",
            "content": "original",
            "tags": ["a"],
            "source": "obsidian",
            "source_path": "/vault/watched-delete.md",
        },
        headers=headers,
    )
    note_id = resp.json()["id"]
    assert client.put(f"/notes/{note_id}", json={"content": "rewritten " * 50}, headers=headers).status_code == 200
    assert _xp_events(db_session, "note_created", "note_edited", "tag_added") == []
    assert _require_stats(db_session).total_xp == 0

    assert client.delete(f"/notes/{note_id}").status_code == 204

    assert _require_stats(db_session).total_xp == 0
    assert _xp_events(db_session, "note_deleted") == []


def test_joidy_edit_of_imported_note_reverted_on_delete(client: TestClient, db_session: Session, worker_headers):
    """A Joidy-side edit of an imported note legitimately earns note_edited —
    but that award is ledger-attributed, so deleting the note still nets zero
    (#1828 follow-up)."""
    _seed_active_today(db_session)
    resp = client.post(
        "/notes/",
        json={
            "title": "imported-then-edited",
            "content": "x",
            "tags": [],
            "source": "obsidian",
            "source_path": "/vault/imported-then-edited.md",
        },
        headers={**worker_headers, **_VAULT_HEADERS},
    )
    note_id = resp.json()["id"]
    assert _require_stats(db_session).total_xp == 0

    # A real user edit through the app (no vault trust headers) earns XP.
    resp = client.put(f"/notes/{note_id}", json={"content": "user rewritten " * 10})
    assert resp.status_code == 200
    edit_xp = xp_for("note_edited", db_session, 5)
    assert resp.json()["gamification"]["xp_awarded"] == edit_xp
    assert _require_stats(db_session).total_xp == edit_xp

    assert client.delete(f"/notes/{note_id}").status_code == 204

    assert _require_stats(db_session).total_xp == 0
    deleted = _xp_events(db_session, "note_deleted")
    assert len(deleted) == 1
    assert deleted[0].xp == -edit_xp


def test_bulk_delete_reverts_mixed_edit_awards(db_session: Session):
    """Bulk delete reconciles each note's own ledger rows: a twice-edited
    note, an untouched note and an imported note revert exactly their
    recorded awards — nothing more, nothing less (#1828 follow-up)."""
    _seed_active_today(db_session)
    edited_note, _ = create_note(
        db_session,
        title="edited",
        content="edited substantive content",
        tags=["t1"],
        source="joidy",
        source_path=None,
        rebuild_derived_data=False,
    )
    assert edited_note is not None
    untouched, _ = create_note(
        db_session,
        title="untouched",
        content="untouched substantive content",
        tags=[],
        source="joidy",
        source_path=None,
        rebuild_derived_data=False,
    )
    assert untouched is not None
    imported, _ = create_note(
        db_session,
        title="imported",
        content="x",
        tags=[],
        source="obsidian",
        source_path=None,
        from_vault=True,
        rebuild_derived_data=False,
    )
    assert imported is not None
    edited_id, untouched_id, imported_id = edited_note.id, untouched.id, imported.id
    # Each revision must clear the 50-char edit-delta floor (#1828).
    for i in range(2):
        update_note(db_session, edited_id, content=f"revision {i}: " + "p" * (60 * (i + 1)), rebuild_derived_data=False)

    # Ledger-derived per-note awards: same-type repeats decay within the day
    # (the second note_created and the second note_edited are not full price).
    def _note_award(nid: int) -> int:
        return sum(
            e.xp
            for e in _xp_events(db_session, "note_created", "tag_added", "note_edited")
            if json.loads(e.metadata_json).get("note_id") == nid
        )

    edited_award = _note_award(edited_id)
    untouched_award = _note_award(untouched_id)
    assert edited_award > xp_for("note_created", db_session, 10)  # edits paid
    assert untouched_award > 0
    assert _require_stats(db_session).total_xp == edited_award + untouched_award

    assert bulk_delete_notes(db_session, [edited_id, untouched_id, imported_id]) == 3

    assert _require_stats(db_session).total_xp == 0
    deleted = _xp_events(db_session, "note_deleted")
    reverts = {json.loads(e.metadata_json)["note_id"]: e.xp for e in deleted}
    assert reverts == {edited_id: -edited_award, untouched_id: -untouched_award}
    # The imported note earned nothing, so no note_deleted row exists for it.
    assert imported_id not in reverts
