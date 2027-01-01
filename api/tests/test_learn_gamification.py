# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Learning Paths gamification tests (#2720, epic #2713).

Covers the evidence-scaled mastery award (tiers 1–3), the concept-linked
``concept_study_session`` XP emission on focus-session finish, the one-shot
``learning_path_completed`` bonus, the server-verified achievement catalog
entries, and the interplay with the #1828 economy (within-day decay, dedup
one-shots, substance floor). All amounts are asserted on xp_events ledger
rows — awards may also pay the first-of-day ``daily_activity`` bonus into
``total_xp``, which must never leak into the per-event assertions.
"""

import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from models.focus import FocusSession
from models.gamification import XPEvent
from models.learn import Concept, ConceptProgress, LearningPath
from models.note import Note
from services.gamification_engine import process_event
from services.response_cache import clear_api_caches

USER = 1  # client fixture authenticates every request as user_id=1


@pytest.fixture(autouse=True)
def _clear_caches():
    clear_api_caches()
    yield
    clear_api_caches()


def _slug(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


def _path(db, slug: str | None = None, *, user_id=None, is_system=True) -> LearningPath:
    path = LearningPath(slug=slug or _slug("path"), title="Path", is_system=is_system, user_id=user_id)
    db.add(path)
    db.flush()
    return path


def _concept(db, path: LearningPath, slug: str | None = None, *, requires=(), items=None, user_id=None) -> Concept:
    concept = Concept(
        path_id=path.id,
        slug=slug or _slug("c"),
        title=slug or "Concept",
        summary="summary",
        study_items=list(items) if items is not None else ["item-0", "item-1", "item-2", "item-3"],
        is_system=True,
        user_id=user_id,
    )
    for prereq in requires:
        concept.prerequisites.append(prereq)
    db.add(concept)
    db.flush()
    return concept


def _xp_rows(db, event_types: str | tuple[str, ...], user_id: int = USER):
    if isinstance(event_types, str):
        event_types = (event_types,)
    return (
        db.query(XPEvent)
        .filter(XPEvent.user_id == user_id, XPEvent.event_type.in_(event_types))
        .order_by(XPEvent.id)
        .all()
    )


def _mastery_rows(db, concept_id: int, user_id: int = USER):
    return [
        e
        for e in _xp_rows(db, ("concept_mastered_t1", "concept_mastered_t2", "concept_mastered_t3"), user_id)
        if e.dedup_key == f"learn:concept_mastered:{concept_id}"
    ]


def _meta(event: XPEvent) -> dict:
    return dict(json.loads(event.metadata_json or "{}"))


def _master(client: TestClient, concept_id: int) -> dict:
    resp = client.post(f"/learn/concepts/{concept_id}/master")
    assert resp.status_code == 200, resp.text
    return dict(resp.json())


def _linked_session(client: TestClient, db, concept_id: int, *, planned_minutes: int = 25) -> dict:
    """Start + finish a completed focus session bound to ``concept_id``."""
    body = {
        "client_session_id": f"learn-{uuid.uuid4().hex[:12]}",
        "planned_minutes": planned_minutes,
        "concept_id": concept_id,
    }
    res = client.post("/focus/sessions", json=body)
    assert res.status_code == 200, res.text
    session = res.json()
    elapsed = max(30, int(planned_minutes * 60 * 0.9))
    # Backdate so the claimed elapsed is physically possible.
    stored = db.query(FocusSession).filter(FocusSession.id == session["id"]).one()
    stored.started_at = datetime.now(UTC).replace(tzinfo=None) - timedelta(seconds=elapsed + 5)
    db.commit()
    fin = client.post(
        f"/focus/sessions/{session['id']}/finish",
        json={"status": "completed", "elapsed_seconds": elapsed},
    )
    assert fin.status_code == 200, fin.text
    return dict(fin.json())


def _link_note(db, concept_id: int) -> Note:
    """Simulate the vault→notes sync row for the concept's managed note.

    ``open`` materializes the managed vault file and stores its canonical
    ``note_path`` (#2717); the notes-table row the vault sync would create
    for that path is what ``note_edited`` ledger rows key off (#2720).
    """
    prog = db.query(ConceptProgress).filter(ConceptProgress.concept_id == concept_id).one()
    assert prog.note_path, "open should have materialized the managed note path"
    note = Note(title="Managed", content="x" * 100, source="obsidian", source_path=prog.note_path, user_id=USER)
    db.add(note)
    db.commit()
    db.refresh(note)
    return note


# ─── Mastery XP: evidence-scaled tiers ───────────────────────────────────────


def test_bare_master_awards_tier1_floor(client: TestClient, db_session):
    """Tier 1 — checklist untouched, no session, no note edits → minimal XP."""
    path = _path(db_session)
    concept = _concept(db_session, path)

    data = _master(client, concept.id)

    rows = _mastery_rows(db_session, concept.id)
    assert len(rows) == 1
    (event,) = rows
    assert event.event_type == "concept_mastered_t1"
    assert event.xp == 5
    meta = _meta(event)
    assert meta["evidence_tier"] == 1
    assert meta["checklist_done"] == 0
    assert data["gamification"]["xp_awarded"] >= 5


def test_checklist_half_awards_tier2(client: TestClient, db_session):
    """Tier 2 — checklist ≥50% → base award."""
    path = _path(db_session)
    concept = _concept(db_session, path, items=["a", "b", "c", "d"])
    client.post(f"/learn/concepts/{concept.id}/open")
    res = client.put(f"/learn/concepts/{concept.id}/items", json={"done": [0, 1]})
    assert res.status_code == 200, res.text

    _master(client, concept.id)

    (event,) = _mastery_rows(db_session, concept.id)
    assert event.event_type == "concept_mastered_t2"
    assert event.xp == 50
    assert _meta(event)["checklist_done"] == 2


def test_linked_session_alone_reaches_tier2(client: TestClient, db_session):
    """Tier 2 via one substantive linked focus session — no checklist needed."""
    path = _path(db_session)
    concept = _concept(db_session, path)
    _linked_session(client, db_session, concept.id)

    _master(client, concept.id)

    (event,) = _mastery_rows(db_session, concept.id)
    assert event.event_type == "concept_mastered_t2"
    assert event.xp == 50
    assert _meta(event)["focus_sessions"] == 1


def test_full_evidence_awards_tier3(client: TestClient, db_session):
    """Tier 3 — checklist complete + linked session + note activity → full."""
    path = _path(db_session)
    concept = _concept(db_session, path, items=["a", "b"])
    client.post(f"/learn/concepts/{concept.id}/open")
    client.put(f"/learn/concepts/{concept.id}/items", json={"done": [0, 1]})
    _linked_session(client, db_session, concept.id)
    note = _link_note(db_session, concept.id)
    process_event(db_session, "note_edited", {"note_id": note.id, "delta_chars": 60}, user_id=USER)

    _master(client, concept.id)

    (event,) = _mastery_rows(db_session, concept.id)
    assert event.event_type == "concept_mastered_t3"
    assert event.xp == 100
    meta = _meta(event)
    assert meta["evidence_tier"] == 3
    assert meta["note_edits"] == 1
    assert meta["focus_sessions"] == 1
    assert meta["checklist_done"] == 2


def test_checklist_and_session_without_note_stays_tier2(client: TestClient, db_session):
    """Tier boundary — complete checklist + session but no note edits → t2."""
    path = _path(db_session)
    concept = _concept(db_session, path, items=["a", "b"])
    client.post(f"/learn/concepts/{concept.id}/open")
    client.put(f"/learn/concepts/{concept.id}/items", json={"done": [0, 1]})
    _linked_session(client, db_session, concept.id)

    _master(client, concept.id)

    (event,) = _mastery_rows(db_session, concept.id)
    assert event.event_type == "concept_mastered_t2"
    assert event.xp == 50


def test_locked_concept_master_is_rejected_and_pays_nothing(client: TestClient, db_session):
    path = _path(db_session)
    a = _concept(db_session, path, "a")
    b = _concept(db_session, path, "b", requires=[a])

    res = client.post(f"/learn/concepts/{b.id}/master")
    assert res.status_code == 409
    assert _mastery_rows(db_session, b.id) == []


# ─── Idempotency: one mastery award per (user, concept), ever ────────────────


def test_master_replay_does_not_double_award(client: TestClient, db_session):
    path = _path(db_session)
    concept = _concept(db_session, path)

    _master(client, concept.id)
    second = _master(client, concept.id)  # already-mastered no-op

    assert second["gamification"] is None
    assert len(_mastery_rows(db_session, concept.id)) == 1


def test_reset_then_remaster_never_repays(client: TestClient, db_session):
    """A reset → re-master cycle must not mint a second award — even at a
    higher evidence tier (cross-tier dedup is the contract)."""
    path = _path(db_session)
    concept = _concept(db_session, path)
    _master(client, concept.id)  # t1 award
    assert len(_mastery_rows(db_session, concept.id)) == 1

    client.post(f"/learn/concepts/{concept.id}/reset")
    # Now accumulate real evidence before re-mastering — the tier would be
    # higher, but the one-shot award was already consumed.
    client.put(f"/learn/concepts/{concept.id}/items", json={"done": [0, 1, 2, 3]})
    data = _master(client, concept.id)

    assert data["state"] == "mastered"
    assert data["gamification"] is None
    rows = _mastery_rows(db_session, concept.id)
    assert len(rows) == 1
    assert rows[0].event_type == "concept_mastered_t1"


# ─── Path completion bonus ───────────────────────────────────────────────────


def test_path_completion_fires_once_per_user_per_path(client: TestClient, db_session):
    path = _path(db_session)
    a = _concept(db_session, path, "a")
    b = _concept(db_session, path, "b", requires=[a])

    _master(client, a.id)
    assert _xp_rows(db_session, "learning_path_completed") == []

    _master(client, b.id)
    rows = _xp_rows(db_session, "learning_path_completed")
    assert len(rows) == 1
    assert rows[0].xp == 150
    assert rows[0].dedup_key == f"learn:path_completed:{path.id}"
    assert _meta(rows[0])["path_id"] == path.id

    # Reset + re-master: the bonus must not re-fire.
    client.post(f"/learn/concepts/{b.id}/reset")
    _master(client, b.id)
    assert len(_xp_rows(db_session, "learning_path_completed")) == 1


def test_path_completion_is_per_path(client: TestClient, db_session):
    path1 = _path(db_session)
    path2 = _path(db_session)
    c1 = _concept(db_session, path1)
    c2 = _concept(db_session, path2)

    _master(client, c1.id)
    _master(client, c2.id)

    rows = _xp_rows(db_session, "learning_path_completed")
    assert len(rows) == 2
    assert {r.dedup_key for r in rows} == {
        f"learn:path_completed:{path1.id}",
        f"learn:path_completed:{path2.id}",
    }


def test_incomplete_path_pays_no_completion_bonus(client: TestClient, db_session):
    path = _path(db_session)
    a = _concept(db_session, path, "a")
    _concept(db_session, path, "b", requires=[a])

    _master(client, a.id)

    assert _xp_rows(db_session, "learning_path_completed") == []


# ─── concept_study_session on linked focus finishes ──────────────────────────


def test_linked_session_emits_study_xp(client: TestClient, db_session):
    path = _path(db_session)
    concept = _concept(db_session, path)

    fin = _linked_session(client, db_session, concept.id)

    # Clean + linked → both awards stack.
    assert fin["xp_events"] == ["focus_clean_session", "concept_study_session"]
    rows = _xp_rows(db_session, "concept_study_session")
    assert len(rows) == 1
    assert rows[0].xp == 10
    meta = _meta(rows[0])
    assert meta["concept_id"] == concept.id
    assert meta["session_id"] == fin["id"]


def test_unlinked_session_emits_no_study_xp(client: TestClient, db_session):
    body = {"client_session_id": f"focus-{uuid.uuid4().hex[:12]}", "planned_minutes": 25}
    res = client.post("/focus/sessions", json=body)
    session = res.json()
    stored = db_session.query(FocusSession).filter(FocusSession.id == session["id"]).one()
    stored.started_at = datetime.now(UTC).replace(tzinfo=None) - timedelta(seconds=1400)
    db_session.commit()
    fin = client.post(
        f"/focus/sessions/{session['id']}/finish",
        json={"status": "completed", "elapsed_seconds": 1350},
    )

    assert fin.json()["xp_events"] == ["focus_clean_session"]
    assert _xp_rows(db_session, "concept_study_session") == []


def test_study_session_decays_within_day(client: TestClient, db_session):
    """The repeatable event obeys #1828 within-day diminishing returns."""
    path = _path(db_session)
    concept = _concept(db_session, path)

    _linked_session(client, db_session, concept.id)
    _linked_session(client, db_session, concept.id)

    rows = _xp_rows(db_session, "concept_study_session")
    assert [r.xp for r in rows] == [10, 7]  # round(10 * 0.65)


def test_distracted_linked_session_still_counts_as_study(client: TestClient, db_session):
    """Distractions forfeit the clean bonus, not the study-session award."""
    path = _path(db_session)
    concept = _concept(db_session, path)
    body = {
        "client_session_id": f"learn-{uuid.uuid4().hex[:12]}",
        "planned_minutes": 25,
        "concept_id": concept.id,
    }
    res = client.post("/focus/sessions", json=body)
    session = res.json()
    client.post(
        f"/focus/sessions/{session['id']}/events",
        json={"type": "blur", "occurred_at": datetime.now(UTC).isoformat()},
    )
    stored = db_session.query(FocusSession).filter(FocusSession.id == session["id"]).one()
    stored.started_at = datetime.now(UTC).replace(tzinfo=None) - timedelta(seconds=1400)
    db_session.commit()
    fin = client.post(
        f"/focus/sessions/{session['id']}/finish",
        json={"status": "completed", "elapsed_seconds": 1350},
    )

    assert fin.json()["xp_events"] == ["concept_study_session"]


def test_short_linked_session_is_not_evidence(client: TestClient, db_session):
    """A session below the elapsed floor pays nothing and is not evidence."""
    path = _path(db_session)
    concept = _concept(db_session, path)
    body = {
        "client_session_id": f"learn-{uuid.uuid4().hex[:12]}",
        "planned_minutes": 25,
        "concept_id": concept.id,
    }
    res = client.post("/focus/sessions", json=body)
    session = res.json()
    fin = client.post(
        f"/focus/sessions/{session['id']}/finish",
        json={"status": "completed", "elapsed_seconds": 10},
    )
    assert fin.json()["xp_events"] == []

    _master(client, concept.id)
    (event,) = _mastery_rows(db_session, concept.id)
    assert event.event_type == "concept_mastered_t1"
    assert _meta(event)["focus_sessions"] == 0


def test_concept_link_is_server_verified(client: TestClient, db_session):
    """The link cannot be minted for invisible, foreign or locked concepts."""
    path = _path(db_session)
    a = _concept(db_session, path, "a")
    locked = _concept(db_session, path, "b", requires=[a])
    foreign_path = _path(db_session, user_id=7, is_system=False)
    foreign = _concept(db_session, foreign_path, user_id=7)

    body = {"client_session_id": "s", "planned_minutes": 25, "concept_id": 999999}
    assert client.post("/focus/sessions", json=body).status_code == 404

    body["concept_id"] = locked.id
    assert client.post("/focus/sessions", json=body).status_code == 409

    body["concept_id"] = foreign.id
    assert client.post("/focus/sessions", json=body).status_code == 404

    body["concept_id"] = a.id  # available (no prereqs) → links fine
    assert client.post("/focus/sessions", json=body).status_code == 200


# ─── Achievements: server-verified + auto-unlocked on mastery ────────────────


def test_first_concept_mastered_achievement(client: TestClient, db_session):
    """Unlock endpoint verifies criteria; mastery auto-unlocks it server-side."""
    path = _path(db_session)
    concept = _concept(db_session, path)

    # Criteria not met → the #1320 anti-cheat rejects the mint attempt.
    denied = client.post("/achievements/unlock", json={"achievement_key": "first_concept_mastered"})
    assert denied.status_code == 403

    _master(client, concept.id)

    listed = client.get("/achievements/")
    keys = {a["achievement_key"] for a in listed.json()}
    assert "first_concept_mastered" in keys

    replay = client.post("/achievements/unlock", json={"achievement_key": "first_concept_mastered"})
    assert replay.status_code == 200
    assert replay.json()["already_unlocked"] is True


def test_path_complete_achievement(client: TestClient, db_session):
    path = _path(db_session)
    a = _concept(db_session, path, "a")
    b = _concept(db_session, path, "b", requires=[a])

    denied = client.post("/achievements/unlock", json={"achievement_key": "path_complete"})
    assert denied.status_code == 403

    _master(client, a.id)
    denied = client.post("/achievements/unlock", json={"achievement_key": "path_complete"})
    assert denied.status_code == 403  # path still incomplete

    _master(client, b.id)
    listed = client.get("/achievements/").json()
    assert "path_complete" in {a_["achievement_key"] for a_ in listed}


def test_ten_concepts_mastered_achievement(client: TestClient, db_session):
    path = _path(db_session)
    concepts = [_concept(db_session, path, f"c{i}") for i in range(10)]
    for c in concepts:
        _master(client, c.id)

    listed = client.get("/achievements/").json()
    keys = {a["achievement_key"] for a in listed}
    assert "ten_concepts_mastered" in keys


def test_unknown_achievement_key_still_rejected(client: TestClient, db_session):
    res = client.post("/achievements/unlock", json={"achievement_key": "path_complete_javascript"})
    assert res.status_code == 400


# ─── Economy interplay (#1828) ───────────────────────────────────────────────


def test_mastery_awards_are_decay_exempt(client: TestClient, db_session):
    """Tier awards are one-shot per concept — same-type repeats across
    DIFFERENT concepts must still pay full price (weighting-exempt)."""
    path = _path(db_session)
    concepts = [_concept(db_session, path, f"c{i}", items=["x", "y"]) for i in range(2)]
    for c in concepts:
        client.post(f"/learn/concepts/{c.id}/open")
        client.put(f"/learn/concepts/{c.id}/items", json={"done": [0]})

    _master(client, concepts[0].id)
    _master(client, concepts[1].id)

    rows = _xp_rows(db_session, "concept_mastered_t2")
    assert [r.xp for r in rows] == [50, 50]  # not 50 then 33


def test_study_session_advances_daily_activity(client: TestClient, db_session):
    """A linked study session is a meaningful action — it pays the
    first-of-day daily bonus and marks the day active (#2720 choice: the
    streak semantics ride on the distinct event type)."""
    path = _path(db_session)
    concept = _concept(db_session, path)

    _linked_session(client, db_session, concept.id)

    assert len(_xp_rows(db_session, "daily_activity")) == 1


def test_import_like_activity_mints_no_progress(client: TestClient, db_session):
    """Import-proofing (#1828): nothing but an explicit mastery call can move
    concept progress — bulk note activity leaves the DAG untouched."""
    path = _path(db_session)
    concept = _concept(db_session, path)
    for i in range(5):
        note = Note(title=f"N{i}", content="x" * 100, source="obsidian", user_id=USER)
        db_session.add(note)
    db_session.commit()

    detail = client.get(f"/learn/paths/{path.slug}").json()
    by_id = {c["id"]: c for c in detail["concepts"]}
    assert by_id[concept.id]["state"] == "available"
    assert _mastery_rows(db_session, concept.id) == []
