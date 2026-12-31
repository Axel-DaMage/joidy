"""Per-user tenancy for goals, calendar tasks and planning (#2592).

Multi-user epic #2554, phase 3: ``goals``, ``calendar_tasks`` and
``planning_assignments`` carry ``user_id`` (backfilled to the bootstrap
admin, id=1) and every request path reads/writes its own tenant only.
These tests run the HTTP surface as two different users by re-binding the
``get_current_user`` dependency override — the same pattern
``test_focus.TestAuthIsolation`` established.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import UTC, date, datetime

from database import get_db
from fastapi.testclient import TestClient
from main import app
from models.calendar_task import CalendarTask
from models.goal import Goal, GoalState, GoalTemporality
from models.note import Note, Tag
from models.planning import PlanningAssignment
from services.auth_service import get_current_user, get_current_user_or_internal
from sqlalchemy.orm import Session


@contextmanager
def client_as(db_session: Session, user_id: int):
    """TestClient bound to ``db_session`` authenticated as ``user_id``."""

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


def _create_goal(client: TestClient, title: str = "Tenant Goal") -> dict:
    resp = client.post("/goals/", json={"title": title, "temporality": "DAILY", "target_value": 1})
    assert resp.status_code == 201, resp.text
    return dict(resp.json())


def _seed_goal(db_session: Session, *, user_id: int, state: GoalState = GoalState.ACTIVE, **kw) -> Goal:
    goal = Goal(user_id=user_id, title=f"u{user_id}-{kw.pop('title', 'seeded')}", state=state, **kw)
    db_session.add(goal)
    db_session.flush()
    return goal


def _seed_note(db_session: Session, **kw) -> Note:
    note = Note(title=kw.pop("title", "n"), content="body", source="joidy", **kw)
    db_session.add(note)
    db_session.flush()
    return note


def _seed_tag(db_session: Session, name: str = "tenant-tag") -> Tag:
    tag = Tag(name=name)
    db_session.add(tag)
    db_session.flush()
    return tag


# ─── Model defaults / migration backfill ──────────────────────────────────────


def test_models_default_to_bootstrap_user(db_session: Session):
    """Rows created without an explicit owner land on user 1 — the same value
    the migration backfills onto pre-existing rows (single-user parity)."""
    goal = Goal(title="defaulted", temporality=GoalTemporality.ONEOFF)
    task = CalendarTask(title="defaulted")
    db_session.add_all([goal, task])
    db_session.flush()
    assignment = PlanningAssignment(date=date(2030, 1, 1), goal_id=goal.id)
    db_session.add(assignment)
    db_session.flush()
    assert goal.user_id == 1
    assert task.user_id == 1
    assert assignment.user_id == 1


# ─── Goals ────────────────────────────────────────────────────────────────────


def test_goal_create_stamps_authenticated_user(client: TestClient, db_session: Session):
    with client_as(db_session, 2) as other:
        created = _create_goal(other, "User2 Goal")
    goal = db_session.get(Goal, created["id"])
    assert goal is not None and goal.user_id == 2


def test_goal_list_is_per_user(client: TestClient, db_session: Session):
    mine = _create_goal(client, "Mine Goal")
    with client_as(db_session, 2) as other:
        theirs = _create_goal(other, "Theirs Goal")

        listed = other.get("/goals/")
        assert listed.status_code == 200
        ids = {g["id"] for g in listed.json()}
        assert theirs["id"] in ids
        assert mine["id"] not in ids

    listed = client.get("/goals/")
    ids = {g["id"] for g in listed.json()}
    assert mine["id"] in ids
    assert theirs["id"] not in ids


def test_goal_detail_mutations_scoped(client: TestClient, db_session: Session):
    mine = _create_goal(client, "Protected Goal")
    with client_as(db_session, 2) as other:
        assert other.get(f"/goals/{mine['id']}").status_code == 404
        assert other.put(f"/goals/{mine['id']}", json={"title": "hijack"}).status_code == 404
        assert other.delete(f"/goals/{mine['id']}").status_code == 404
        assert other.post(f"/goals/{mine['id']}/fail").status_code == 404
        assert other.post(f"/goals/{mine['id']}/pause").status_code == 404
        assert other.get(f"/goals/{mine['id']}/content").status_code == 404
    # The row is untouched.
    goal = db_session.get(Goal, mine["id"])
    assert goal is not None and goal.title == "Protected Goal"


def test_goal_parent_validation_rejects_cross_user_parent(client: TestClient, db_session: Session):
    mine = _create_goal(client, "My Parent")
    with client_as(db_session, 2) as other:
        resp = other.post(
            "/goals/",
            json={"title": "Orphan", "temporality": "DAILY", "target_value": 1, "parent_id": mine["id"]},
        )
        assert resp.status_code in (400, 404, 422), resp.text


def test_goal_streak_is_per_user(client: TestClient, db_session: Session):
    # A completed daily goal belonging to user 2 must not feed user 1's streak.
    _seed_goal(
        db_session,
        user_id=2,
        title="other-done",
        temporality=GoalTemporality.DAILY,
        state=GoalState.COMPLETED,
        completed_at=datetime.now(UTC),
    )
    resp = client.get("/goals/streak")
    assert resp.status_code == 200
    assert resp.json()["current_streak"] == 0


def test_goal_sort_scoped_to_caller(client: TestClient, db_session: Session):
    mine = _create_goal(client, "Sortable")
    with client_as(db_session, 2) as other:
        resp = other.patch("/goals/sort", json={"items": [{"id": mine["id"], "priority": 5}]})
        assert resp.status_code == 404


def test_review_decision_rejects_foreign_goal(client: TestClient, db_session: Session):
    mine = _seed_goal(db_session, user_id=1, title="review-me")
    with client_as(db_session, 2) as other:
        resp = other.post("/goals/review/decision", json={"goal_id": mine.id})
        assert resp.status_code == 404


# ─── Goal ↔ note/tag link tenancy ───────────────────────────────────────────
# ``notes``/``tags`` gain a real ``user_id`` column in the parallel #2591
# slice; until then every row counts as bootstrap-owned (user_id=1) — the
# same backfill the tenancy migrations apply and the same getattr fallback
# ``sync_goals_from_note`` uses. So on this base: user 1 links freely, any
# other tenant gets the same 404 as a non-existent id — no cross-tenant
# link, no existence oracle (#2654 tracked the unscoped validators).


def test_goal_create_link_requires_own_note_and_tag(client: TestClient, db_session: Session):
    note = _seed_note(db_session)
    tag = _seed_tag(db_session)

    # The owner can link their own note/tag.
    resp = client.post("/goals/", json={"title": "linked", "note_id": note.id, "tag_id": tag.id})
    assert resp.status_code == 201, resp.text
    data = resp.json()
    assert data["note_id"] == note.id
    assert data["tag_id"] == tag.id

    # Another tenant cannot link them — same 404 as a non-existent id.
    with client_as(db_session, 2) as other:
        resp = other.post("/goals/", json={"title": "leech", "note_id": note.id})
        assert resp.status_code == 404, resp.text
        resp = other.post("/goals/", json={"title": "leech", "tag_id": tag.id})
        assert resp.status_code == 404, resp.text


def test_goal_update_link_requires_own_note_and_tag(client: TestClient, db_session: Session):
    note = _seed_note(db_session)
    tag = _seed_tag(db_session)
    theirs = _seed_goal(db_session, user_id=2, title="u2-update")

    with client_as(db_session, 2) as other:
        assert other.put(f"/goals/{theirs.id}", json={"note_id": note.id}).status_code == 404
        assert other.put(f"/goals/{theirs.id}", json={"tag_id": tag.id}).status_code == 404

    db_session.refresh(theirs)
    assert theirs.note_id is None and theirs.tag_id is None

    # Sanity: the owner can still re-link their own note on update.
    mine = _seed_goal(db_session, user_id=1, title="u1-update")
    resp = client.put(f"/goals/{mine.id}", json={"note_id": note.id, "tag_id": tag.id})
    assert resp.status_code == 200, resp.text
    assert resp.json()["note_id"] == note.id and resp.json()["tag_id"] == tag.id


def test_goal_content_save_link_requires_own_note_and_tag(client: TestClient, db_session: Session):
    note = _seed_note(db_session)
    tag = _seed_tag(db_session)
    theirs = _seed_goal(db_session, user_id=2, title="u2-content")

    # The content re-parse path applies the same owner-scoped validation.
    with client_as(db_session, 2) as other:
        resp = other.post(
            f"/goals/{theirs.id}/content",
            json={"title": "u2-content", "content": "body", "note_id": note.id},
        )
        assert resp.status_code == 404, resp.text
        resp = other.post(
            f"/goals/{theirs.id}/content",
            json={"title": "u2-content", "content": "body", "tag_id": tag.id},
        )
        assert resp.status_code == 404, resp.text

    db_session.refresh(theirs)
    assert theirs.note_id is None and theirs.tag_id is None

    # The owner can link their own note/tag through the same path.
    mine = _seed_goal(db_session, user_id=1, title="u1-content")
    resp = client.post(
        f"/goals/{mine.id}/content",
        json={"title": "u1-content", "content": "body", "note_id": note.id, "tag_id": tag.id},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["note_id"] == note.id and resp.json()["tag_id"] == tag.id


# ─── Calendar tasks ───────────────────────────────────────────────────────────


def test_calendar_task_create_stamps_user_and_list_scopes(client: TestClient, db_session: Session):
    mine = client.post("/calendar/tasks", json={"title": "Mine Task", "date": "2030-01-05"})
    assert mine.status_code == 201, mine.text
    mine = mine.json()
    with client_as(db_session, 2) as other:
        theirs = other.post("/calendar/tasks", json={"title": "Their Task", "date": "2030-01-05"})
        assert theirs.status_code == 201, theirs.text
        theirs = theirs.json()

        listed = other.get("/calendar/tasks", params={"date": "2030-01-05"})
        ids = {t["id"] for t in listed.json()}
        assert theirs["id"] in ids
        assert mine["id"] not in ids

        # Mutations on the foreign row all 404.
        assert other.post(f"/calendar/tasks/{mine['id']}/done").status_code == 404
        assert other.patch(f"/calendar/tasks/{mine['id']}", json={"title": "hijack"}).status_code == 404
        assert other.delete(f"/calendar/tasks/{mine['id']}").status_code == 404
        assert other.post(f"/calendar/tasks/{mine['id']}/duplicate").status_code == 404

    task = db_session.get(CalendarTask, mine["id"])
    assert task is not None and task.user_id == 1 and task.title == "Mine Task"
    theirs_task = db_session.get(CalendarTask, theirs["id"])
    assert theirs_task is not None and theirs_task.user_id == 2


def test_calendar_task_goal_link_must_be_own_goal(client: TestClient, db_session: Session):
    mine = _create_goal(client, "My Linked Goal")
    with client_as(db_session, 2) as other:
        resp = other.post("/calendar/tasks", json={"title": "leech", "goal_id": mine["id"]})
        assert resp.status_code == 404
        # Existing own task cannot be re-linked to a foreign goal either.
        own = other.post("/calendar/tasks", json={"title": "own"}).json()
        resp = other.patch(f"/calendar/tasks/{own['id']}", json={"goal_id": mine["id"]})
        assert resp.status_code == 404


def test_calendar_task_note_link_must_be_own_note(client: TestClient, db_session: Session):
    foreign = _seed_note(db_session, user_id=1, title="foreign-note")
    own_note = _seed_note(db_session, user_id=2, title="own-note")
    with client_as(db_session, 2) as other:
        own = other.post("/calendar/tasks", json={"title": "own"}).json()
        resp = other.patch(f"/calendar/tasks/{own['id']}", json={"note_id": foreign.id})
        assert resp.status_code == 404
        resp = other.patch(f"/calendar/tasks/{own['id']}", json={"note_id": own_note.id})
        assert resp.status_code == 200
        assert resp.json()["note_id"] == own_note.id


# ─── Planning ─────────────────────────────────────────────────────────────────


def test_planning_assignments_scoped_and_owned(client: TestClient, db_session: Session):
    mine = _create_goal(client, "Planned Mine")
    with client_as(db_session, 2) as other:
        theirs = _create_goal(other, "Planned Theirs")

        # The assignment payload mixes own + foreign ids — foreign is dropped.
        resp = other.post(
            "/planning/assignments",
            json={"date": "2030-02-02", "goal_ids": [theirs["id"], mine["id"]]},
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["goal_ids"] == [theirs["id"]]

        rows = db_session.query(PlanningAssignment).filter(PlanningAssignment.date == date(2030, 2, 2)).all()
        assert {(r.goal_id, r.user_id) for r in rows} == {(theirs["id"], 2)}

        # The mirrored calendar task belongs to the assigning user.
        mirror = db_session.query(CalendarTask).filter(CalendarTask.goal_id == theirs["id"]).first()
        assert mirror is not None and mirror.user_id == 2

        # GET is per-tenant too (cache key carries user_id).
        got = other.get("/planning/assignments", params={"date": "2030-02-02"})
        assert got.status_code == 200
        assert got.json()["goal_ids"] == [theirs["id"]]

    # User 1's view of the same date never sees user 2's assignment.
    got = client.get("/planning/assignments", params={"date": "2030-02-02"})
    assert got.status_code == 200
    assert got.json()["goal_ids"] == []


# ─── Inbox ────────────────────────────────────────────────────────────────────


def test_inbox_goal_source_is_per_user(client: TestClient, db_session: Session):
    theirs = _seed_goal(db_session, user_id=2, title="inbox-goal", state=GoalState.INBOX)
    mine = _seed_goal(db_session, user_id=1, title="my-inbox-goal", state=GoalState.INBOX)

    resp = client.get("/inbox")
    assert resp.status_code == 200
    goal_refs = {i["ref_id"] for i in resp.json()["items"] if i["kind"] == "goal"}
    assert mine.id in goal_refs
    assert theirs.id not in goal_refs

    with client_as(db_session, 2) as other:
        resp = other.get("/inbox")
        goal_refs = {i["ref_id"] for i in resp.json()["items"] if i["kind"] == "goal"}
        assert theirs.id in goal_refs
        assert mine.id not in goal_refs


def test_inbox_triage_rejects_foreign_goal(client: TestClient, db_session: Session):
    mine = _seed_goal(db_session, user_id=1, title="foreign-inbox", state=GoalState.INBOX)
    with client_as(db_session, 2) as other:
        resp = other.post("/inbox/triage", json={"kind": "goal", "ref_id": mine.id, "action": "goal"})
        assert resp.status_code == 404
    # The goal stays in the inbox, untouched.
    goal = db_session.get(Goal, mine.id)
    assert goal is not None and goal.state == GoalState.INBOX


def test_inbox_triage_goal_create_stamps_caller(client: TestClient, db_session: Session):
    theirs = _seed_goal(db_session, user_id=2, title="triage-me", state=GoalState.INBOX)
    with client_as(db_session, 2) as other:
        resp = other.post(
            "/inbox/triage",
            json={"kind": "goal", "ref_id": theirs.id, "action": "task_today"},
        )
        assert resp.status_code == 200, resp.text
    goal = db_session.get(Goal, theirs.id)
    assert goal is not None and goal.state == GoalState.ACTIVE and goal.user_id == 2
    # Today's planning assignment + mirror task carry the same tenant.
    pa = db_session.query(PlanningAssignment).filter(PlanningAssignment.goal_id == theirs.id).first()
    assert pa is not None and pa.user_id == 2
    mirror = db_session.query(CalendarTask).filter(CalendarTask.goal_id == theirs.id).first()
    assert mirror is not None and mirror.user_id == 2
