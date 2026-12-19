"""Weekly goal review + active-goal cap coverage (#1817).

Pins the /goals/review/* endpoints (due computation, scheduling settings,
per-decision resumability) and the dedicated /pause|/resume transitions
that keep PAUSED goals out of the execution queue and the active pool.
"""

import json

import pytest
from models.goal import Goal, GoalContext, GoalState
from repositories import ConfigRepository
from services.goal_service import GOAL_REVIEW_SETTINGS_KEY, _scheduled_review_date
from services.timezone_utils import get_local_today


def _goal(db, **kwargs) -> Goal:
    goal = Goal(title=kwargs.pop("title", "goal"), **kwargs)
    db.add(goal)
    db.flush()
    return goal


def _seed_review_state(db_session, **over):
    state = {
        "last_weekly_review_at": None,
        "review_weekday": 0,
        "ritual_active_goal_cap": 7,
        "review_cycle": None,
        "decided_ids": [],
    }
    state.update(over)
    ConfigRepository(db_session).set(GOAL_REVIEW_SETTINGS_KEY, json.dumps(state))


# ─── pause / resume transitions ─────────────────────────────────────────────


def test_pause_active_goal(client, db_session):
    goal = _goal(db_session, state=GoalState.ACTIVE)
    resp = client.post(f"/goals/{goal.id}/pause")
    assert resp.status_code == 200
    assert resp.json()["state"] == "PAUSED"
    assert db_session.get(Goal, goal.id).state == GoalState.PAUSED


def test_pause_is_idempotent(client, db_session):
    goal = _goal(db_session, state=GoalState.PAUSED)
    resp = client.post(f"/goals/{goal.id}/pause")
    assert resp.status_code == 200
    assert resp.json()["state"] == "PAUSED"


def test_resume_paused_goal(client, db_session):
    goal = _goal(db_session, state=GoalState.PAUSED)
    resp = client.post(f"/goals/{goal.id}/resume")
    assert resp.status_code == 200
    assert resp.json()["state"] == "ACTIVE"
    assert db_session.get(Goal, goal.id).state == GoalState.ACTIVE


@pytest.mark.parametrize("state", ["COMPLETED", "FAILED", "CANCELLED", "INBOX"])
def test_pause_rejects_non_active_states(client, db_session, state):
    goal = _goal(db_session, state=GoalState[state])
    resp = client.post(f"/goals/{goal.id}/pause")
    assert resp.status_code == 409


@pytest.mark.parametrize("state", ["COMPLETED", "FAILED", "CANCELLED", "INBOX"])
def test_resume_rejects_non_paused_states(client, db_session, state):
    goal = _goal(db_session, state=GoalState[state])
    resp = client.post(f"/goals/{goal.id}/resume")
    assert resp.status_code == 409


def test_pause_missing_goal_404s(client):
    assert client.post("/goals/99999/pause").status_code == 404
    assert client.post("/goals/99999/resume").status_code == 404


def test_paused_goals_leave_execution_queue(client, db_session):
    active = _goal(db_session, title="keep", state=GoalState.ACTIVE, context=GoalContext.ANY)
    _goal(db_session, title="paused", state=GoalState.PAUSED, context=GoalContext.ANY)

    resp = client.get("/goals/execution-queue")
    assert resp.status_code == 200
    ids = [item["id"] for item in resp.json()["items"]]
    assert active.id in ids
    assert all(item["state"] == "ACTIVE" for item in resp.json()["items"])


def test_paused_goal_removed_from_queue_after_pause(client, db_session):
    goal = _goal(db_session, state=GoalState.ACTIVE, context=GoalContext.ANY)
    assert goal.id in [i["id"] for i in client.get("/goals/execution-queue").json()["items"]]

    client.post(f"/goals/{goal.id}/pause")
    ids = [i["id"] for i in client.get("/goals/execution-queue").json()["items"]]
    assert goal.id not in ids


# ─── review status & scheduling ──────────────────────────────────────────────


def test_review_status_defaults(client):
    resp = client.get("/goals/review/status")
    assert resp.status_code == 200
    data = resp.json()
    assert data["review_weekday"] == 0
    assert data["ritual_active_goal_cap"] == 7
    assert data["last_weekly_review_at"] is None
    # Never reviewed → due as soon as the configured weekday has arrived.
    assert data["due"] is True
    assert data["active_count"] == 0
    assert data["over_cap"] is False
    assert data["decided_ids"] == []


def test_review_status_counts_active_vs_cap(client, db_session):
    _seed_review_state(db_session, ritual_active_goal_cap=2)
    _goal(db_session, state=GoalState.ACTIVE)
    _goal(db_session, state=GoalState.ACTIVE)
    _goal(db_session, state=GoalState.ACTIVE)
    _goal(db_session, state=GoalState.PAUSED)
    _goal(db_session, state=GoalState.ACTIVE, is_completed=True)  # reads as completed

    data = client.get("/goals/review/status").json()
    assert data["active_count"] == 3
    assert data["paused_count"] == 1
    assert data["over_cap"] is True


def test_review_status_soft_cap_boundary(client, db_session):
    _seed_review_state(db_session, ritual_active_goal_cap=2)
    _goal(db_session, state=GoalState.ACTIVE)
    _goal(db_session, state=GoalState.ACTIVE)
    data = client.get("/goals/review/status").json()
    assert data["over_cap"] is False  # At the cap, not above — soft cap warns only.


def test_review_complete_clears_due(client):
    resp = client.post("/goals/review/complete", json={"skipped": False})
    assert resp.status_code == 200
    assert resp.json()["due"] is False
    assert resp.json()["last_weekly_review_at"] is not None


def test_review_skip_also_clears_due_without_penalty(client):
    resp = client.post("/goals/review/complete", json={"skipped": True})
    assert resp.status_code == 200
    assert resp.json()["due"] is False
    assert resp.json()["skipped"] is True
    # And stays cleared on subsequent reads — skipping does not re-arm early.
    assert client.get("/goals/review/status").json()["due"] is False


def test_review_on_scheduled_date_not_due(client, db_session):
    today = get_local_today()
    scheduled = _scheduled_review_date(0, today)
    # Review stamped ON this cycle's scheduled date → not due.
    _seed_review_state(db_session, last_weekly_review_at=f"{scheduled.isoformat()}T00:00:00")
    assert client.get("/goals/review/status").json()["due"] is False


def test_review_before_scheduled_date_is_due(client, db_session):
    today = get_local_today()
    scheduled = _scheduled_review_date(0, today)
    # Last review stamped before this cycle's scheduled date → due again.
    from datetime import timedelta

    stale = scheduled - timedelta(days=1)
    _seed_review_state(db_session, last_weekly_review_at=f"{stale.isoformat()}T23:59:00")
    assert client.get("/goals/review/status").json()["due"] is True


def test_review_settings_update(client):
    resp = client.put("/goals/review/settings", json={"review_weekday": 4, "ritual_active_goal_cap": 3})
    assert resp.status_code == 200
    data = resp.json()
    assert data["review_weekday"] == 4
    assert data["ritual_active_goal_cap"] == 3
    # Partial update keeps the other field.
    resp = client.put("/goals/review/settings", json={"ritual_active_goal_cap": 10})
    assert resp.json()["review_weekday"] == 4
    assert resp.json()["ritual_active_goal_cap"] == 10


@pytest.mark.parametrize(
    "payload",
    [{"review_weekday": -1}, {"review_weekday": 7}, {"ritual_active_goal_cap": 0}, {"ritual_active_goal_cap": 100}],
)
def test_review_settings_validation(client, payload):
    assert client.put("/goals/review/settings", json=payload).status_code == 422


# ─── per-decision resumability ───────────────────────────────────────────────


def test_review_decision_records_progress(client, db_session):
    g1 = _goal(db_session, state=GoalState.ACTIVE)
    g2 = _goal(db_session, state=GoalState.ACTIVE)

    resp = client.post("/goals/review/decision", json={"goal_id": g1.id})
    assert resp.status_code == 200
    assert resp.json()["decided_ids"] == [g1.id]

    resp = client.post("/goals/review/decision", json={"goal_id": g2.id})
    assert resp.json()["decided_ids"] == [g1.id, g2.id]

    # Duplicate decisions do not double-count.
    resp = client.post("/goals/review/decision", json={"goal_id": g1.id})
    assert resp.json()["decided_ids"] == [g1.id, g2.id]


def test_review_decision_unknown_goal_404s(client):
    assert client.post("/goals/review/decision", json={"goal_id": 99999}).status_code == 404


def test_review_decisions_reset_on_new_cycle(client, db_session):
    goal = _goal(db_session, state=GoalState.ACTIVE)
    today = get_local_today()
    current = _scheduled_review_date(0, today)
    stale_cycle = (current.replace(year=current.year - 1)).isoformat()
    _seed_review_state(db_session, review_cycle=stale_cycle, decided_ids=[goal.id])

    data = client.get("/goals/review/status").json()
    assert data["decided_ids"] == []


def test_review_complete_resets_decisions(client, db_session):
    goal = _goal(db_session, state=GoalState.ACTIVE)
    client.post("/goals/review/decision", json={"goal_id": goal.id})
    resp = client.post("/goals/review/complete", json={"skipped": False})
    assert resp.json()["decided_ids"] == []
