"""Regression tests for #2356 — google-sync request paths must commit atomically.

Before the fix, ``update_task``/``toggle_done``/``update_goal`` committed the
task mutation, then ``_apply_done_transition`` committed XP side-effects, then
``sync_task`` committed ``google_sync_pending`` — three windows where a crash
left divergent local/Google/XP state. Now the sync flag and the XP rows land
in the same commit as the mutation, and the Google push is a post-commit
best-effort step whose failure only leaves the flag set for ``flush_pending``.
"""

import datetime as dt

import pytest
from models.calendar_task import CalendarTask
from models.gamification import XPEvent
from models.goal import Goal
from models.google_calendar_sync import GoogleCalendarSyncState
from services import task_google_sync as tgs
from sqlalchemy.orm import sessionmaker


def _make_task(db_session, title="Test task", date=dt.date(2099, 7, 20), **kwargs):
    task = CalendarTask(title=title, date=date, **kwargs)
    db_session.add(task)
    db_session.commit()
    return task


def _make_goal(db_session, title="Goal", **kwargs):
    kwargs.setdefault("measurement_type", "COUNT")
    kwargs.setdefault("target_value", 3.0)
    goal = Goal(title=title, **kwargs)
    db_session.add(goal)
    db_session.commit()
    return goal


def _link_google(db_session):
    """Pretend Google was linked once, so ``queue_sync`` actually flags."""
    db_session.add(GoogleCalendarSyncState(user_id=1, calendar_id="primary"))
    db_session.commit()


def _fail_push(monkeypatch):
    """Make the post-commit Google push blow up mid-request."""

    async def _boom(db, task):
        raise RuntimeError("google exploded mid-request")

    monkeypatch.setattr(tgs, "_sync_async", _boom)


def _stub_google_ok(monkeypatch):
    """Token + in-memory patch/create so ``flush_pending`` can drain the queue."""
    calls = {"patch": [], "create": []}

    async def _token(db):
        return "tok"

    async def _patch(token, calendar_id, event_id, payload):
        calls["patch"].append((event_id, payload))
        return {"id": event_id}

    async def _create(token, calendar_id, payload):
        calls["create"].append(payload)
        return {"id": "gev-flushed"}

    monkeypatch.setattr(tgs, "get_valid_access_token", _token)
    monkeypatch.setattr(tgs.gs, "patch_event", _patch)
    monkeypatch.setattr(tgs.gs, "create_event", _create)
    return calls


def test_update_task_push_failure_leaves_mutation_and_flag_committed(client, db_session, monkeypatch):
    """Crash between the task mutation and the google push → single consistent
    state: the retitle IS committed AND the task is flagged for retry (#2356)."""
    _link_google(db_session)
    task = _make_task(db_session, title="v1")
    _fail_push(monkeypatch)

    response = client.patch(f"/calendar/tasks/{task.id}", json={"title": "v2"})

    assert response.status_code == 200
    db_session.expire_all()
    stored = db_session.get(CalendarTask, task.id)
    assert stored.title == "v2"
    assert stored.google_sync_pending is True

    # The queued change is picked up by the next flush with the latest state.
    calls = _stub_google_ok(monkeypatch)
    assert tgs.flush_pending(db_session) == 1
    db_session.expire_all()
    stored = db_session.get(CalendarTask, task.id)
    assert stored.google_sync_pending is False
    assert calls["create"] and calls["create"][0]["summary"] == "v2"


def test_toggle_done_push_failure_keeps_flag_for_retry(client, db_session, monkeypatch):
    _link_google(db_session)
    task = _make_task(db_session)
    _fail_push(monkeypatch)

    response = client.post(f"/calendar/tasks/{task.id}/done")

    assert response.status_code == 200
    db_session.expire_all()
    stored = db_session.get(CalendarTask, task.id)
    assert stored.done is True
    assert stored.google_sync_pending is True


def test_goal_rename_push_failure_leaves_every_mirror_retitled_and_flagged(client, db_session, monkeypatch):
    """A mid-loop crash must not leave some mirrors re-titled-but-unsynced:
    the retitle and the flag commit together (#2356)."""
    _link_google(db_session)
    goal = _make_goal(db_session, title="old title")
    mirror_a = _make_task(db_session, title="old title", goal_id=goal.id, google_event_id="gcal-a")
    mirror_b = _make_task(db_session, title="old title", goal_id=goal.id, google_event_id="gcal-b")
    _fail_push(monkeypatch)

    response = client.put(f"/goals/{goal.id}", json={"title": "new title"})

    assert response.status_code == 200
    db_session.expire_all()
    for task_id in (mirror_a.id, mirror_b.id):
        stored = db_session.get(CalendarTask, task_id)
        assert stored.title == "new title"
        assert stored.google_sync_pending is True

    calls = _stub_google_ok(monkeypatch)
    assert tgs.flush_pending(db_session) == 2
    assert {event_id for event_id, _ in calls["patch"]} == {"gcal-a", "gcal-b"}


@pytest.mark.real_commit
def test_xp_side_effect_and_mutation_commit_atomically(client, db_session, monkeypatch):
    """If the gamification write blows up, the task mutation rolls back with
    it — committed together or not at all (#2356, AC: XP atomicity).

    ``real_commit`` + a second session on the engine: only truly committed
    rows are visible to ``verify`` — flushed-but-uncommitted request state
    must not leak through.
    """
    _link_google(db_session)
    task = _make_task(db_session)

    def _boom(db, event_type, metadata=None, dedup_key=None):
        raise RuntimeError("xp engine down")

    monkeypatch.setattr("routers.calendar_tasks.process_event", _boom)

    response = client.post(f"/calendar/tasks/{task.id}/done")
    assert response.status_code == 500

    verify = sessionmaker(bind=db_session.get_bind())()
    try:
        stored = verify.get(CalendarTask, task.id)
        # Nothing half-landed: the toggle, the XP row and the sync flag are
        # all absent — the request is fully retryable.
        assert stored.done is False
        assert stored.google_sync_pending is False
        assert verify.query(XPEvent).filter(XPEvent.dedup_key == f"calendar_task:{task.id}").count() == 0
    finally:
        verify.close()
