# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Router tests for the per-goal per-day check-off endpoints (#2518).

Mirrors the streak check-in contract: POST /goals/{id}/checkin is idempotent
per (goal, local day key), DELETE unchecks a day, and GET /goals/day-checks
returns all checks for a day in one call (no N+1 for the /today page).
Check-off is orthogonal to goal measurement — it never touches
progress_pct/current_value/state and awards no XP.
"""

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from models.goal import GoalDayCheck
from services.timezone_utils import get_logical_today


def _create_goal(client: TestClient, title: str = "Checkable goal") -> int:
    resp = client.post("/goals/", json={"title": title, "temporality": "DAILY"})
    assert resp.status_code == 201
    goal_id: int = resp.json()["id"]
    return goal_id


def test_checkin_creates_day_check(client: TestClient):
    goal_id = _create_goal(client)
    resp = client.post(f"/goals/{goal_id}/checkin", json={})
    assert resp.status_code == 200
    data = resp.json()
    assert data["checked_today"] is True
    assert data["already_checked"] is False
    assert data["goal"]["id"] == goal_id
    assert data["day_check"]["goal_id"] == goal_id
    assert data["day_check"]["check_date"] == get_logical_today().isoformat()
    assert data["day_check"]["source"] == "manual"
    assert data["day_check"]["checked_at"]


def test_checkin_without_body_uses_logical_today(client: TestClient):
    goal_id = _create_goal(client)
    resp = client.post(f"/goals/{goal_id}/checkin")
    assert resp.status_code == 200
    assert resp.json()["check_date"] == get_logical_today().isoformat()


def test_checkin_is_idempotent(client: TestClient, db_session):
    goal_id = _create_goal(client)
    first = client.post(f"/goals/{goal_id}/checkin", json={}).json()
    second = client.post(f"/goals/{goal_id}/checkin", json={}).json()

    assert second["checked_today"] is True
    assert second["already_checked"] is True
    assert second["day_check"]["id"] == first["day_check"]["id"]
    assert db_session.query(GoalDayCheck).filter(GoalDayCheck.goal_id == goal_id).count() == 1


def test_checkin_explicit_check_date(client: TestClient):
    goal_id = _create_goal(client)
    day = (get_logical_today() - timedelta(days=1)).isoformat()
    resp = client.post(f"/goals/{goal_id}/checkin", json={"check_date": day})
    assert resp.status_code == 200
    data = resp.json()
    assert data["check_date"] == day
    assert data["day_check"]["check_date"] == day


def test_checkin_same_day_different_goals_and_same_goal_different_days(client: TestClient, db_session):
    """Uniqueness is per (goal, day): other goals and other days are unaffected."""
    goal_a = _create_goal(client, "Goal A")
    goal_b = _create_goal(client, "Goal B")
    yesterday = (get_logical_today() - timedelta(days=1)).isoformat()

    assert client.post(f"/goals/{goal_a}/checkin", json={}).status_code == 200
    assert client.post(f"/goals/{goal_b}/checkin", json={}).status_code == 200
    assert client.post(f"/goals/{goal_a}/checkin", json={"check_date": yesterday}).status_code == 200
    assert db_session.query(GoalDayCheck).count() == 3


def test_checkin_unknown_goal_404(client: TestClient):
    resp = client.post("/goals/999999/checkin", json={})
    assert resp.status_code == 404


def test_checkin_rejects_far_future_date(client: TestClient):
    goal_id = _create_goal(client)
    future = (get_logical_today() + timedelta(days=30)).isoformat()
    resp = client.post(f"/goals/{goal_id}/checkin", json={"check_date": future})
    assert resp.status_code == 422


def test_checkin_rejects_far_past_date(client: TestClient):
    goal_id = _create_goal(client)
    past = (get_logical_today() - timedelta(days=6 * 366)).isoformat()
    resp = client.post(f"/goals/{goal_id}/checkin", json={"check_date": past})
    assert resp.status_code == 422


def test_checkin_rejects_extra_fields(client: TestClient):
    # Mass-assignment of server-computed fields is a loud 422 (#1321 style).
    goal_id = _create_goal(client)
    resp = client.post(f"/goals/{goal_id}/checkin", json={"user_id": 99})
    assert resp.status_code == 422


def test_checkin_source_whitelist(client: TestClient):
    goal_id = _create_goal(client)
    resp = client.post(f"/goals/{goal_id}/checkin", json={"source": "ritual"})
    assert resp.status_code == 200
    assert resp.json()["day_check"]["source"] == "ritual"

    resp = client.post(
        f"/goals/{goal_id}/checkin",
        json={"check_date": (get_logical_today() - timedelta(days=1)).isoformat(), "source": "bogus"},
    )
    assert resp.status_code == 422


def test_uncheck_removes_day_check(client: TestClient, db_session):
    goal_id = _create_goal(client)
    client.post(f"/goals/{goal_id}/checkin", json={})

    resp = client.delete(f"/goals/{goal_id}/checkin")
    assert resp.status_code == 200
    data = resp.json()
    assert data["removed"] is True
    assert data["checked_today"] is False
    assert data["day_check"] is None
    assert db_session.query(GoalDayCheck).filter(GoalDayCheck.goal_id == goal_id).count() == 0


def test_uncheck_is_idempotent(client: TestClient):
    goal_id = _create_goal(client)
    client.post(f"/goals/{goal_id}/checkin", json={})
    client.delete(f"/goals/{goal_id}/checkin")

    resp = client.delete(f"/goals/{goal_id}/checkin")
    assert resp.status_code == 200
    assert resp.json()["removed"] is False


def test_uncheck_explicit_date_only_removes_that_day(client: TestClient, db_session):
    goal_id = _create_goal(client)
    yesterday = (get_logical_today() - timedelta(days=1)).isoformat()
    client.post(f"/goals/{goal_id}/checkin", json={})
    client.post(f"/goals/{goal_id}/checkin", json={"check_date": yesterday})

    resp = client.delete(f"/goals/{goal_id}/checkin", params={"check_date": yesterday})
    assert resp.status_code == 200
    assert resp.json()["removed"] is True
    # Today's check survives.
    remaining = db_session.query(GoalDayCheck).filter(GoalDayCheck.goal_id == goal_id).all()
    assert len(remaining) == 1
    assert remaining[0].check_date == get_logical_today()


def test_uncheck_unknown_goal_404(client: TestClient):
    resp = client.delete("/goals/999999/checkin")
    assert resp.status_code == 404


def test_day_checks_empty(client: TestClient):
    resp = client.get("/goals/day-checks")
    assert resp.status_code == 200
    data = resp.json()
    assert data["total"] == 0
    assert data["checks"] == []
    assert data["goal_ids"] == []
    assert data["date"] == get_logical_today().isoformat()


def test_day_checks_returns_all_for_date_in_one_call(client: TestClient):
    goal_a = _create_goal(client, "Goal A")
    goal_b = _create_goal(client, "Goal B")
    client.post(f"/goals/{goal_a}/checkin", json={})
    client.post(f"/goals/{goal_b}/checkin", json={})
    yesterday = (get_logical_today() - timedelta(days=1)).isoformat()
    client.post(f"/goals/{goal_a}/checkin", json={"check_date": yesterday})

    resp = client.get("/goals/day-checks")
    assert resp.status_code == 200
    data = resp.json()
    assert data["total"] == 2
    assert sorted(data["goal_ids"]) == sorted([goal_a, goal_b])
    assert {c["goal_id"] for c in data["checks"]} == {goal_a, goal_b}
    assert all(c["check_date"] == get_logical_today().isoformat() for c in data["checks"])

    resp = client.get("/goals/day-checks", params={"check_date": yesterday})
    assert resp.status_code == 200
    data = resp.json()
    assert data["total"] == 1
    assert data["goal_ids"] == [goal_a]


def test_day_checks_not_confused_with_goal_id(client: TestClient):
    # Route-ordering guard: /goals/day-checks must not be parsed as {goal_id}.
    resp = client.get("/goals/day-checks")
    assert resp.status_code == 200
    assert "date" in resp.json()


def test_day_checks_rejects_out_of_window_date(client: TestClient):
    future = (get_logical_today() + timedelta(days=30)).isoformat()
    resp = client.get("/goals/day-checks", params={"check_date": future})
    assert resp.status_code == 422


def test_check_off_does_not_alter_progress_or_state(client: TestClient, db_session):
    """Check-off is a daily acknowledgment layer only — orthogonal to
    measurement: progress_pct, current_value, state and is_completed must be
    identical before and after checking off."""
    goal_id = _create_goal(client, "BOOLEAN goal")
    before = client.get(f"/goals/{goal_id}").json()

    resp = client.post(f"/goals/{goal_id}/checkin", json={})
    assert resp.status_code == 200
    data = resp.json()
    after = client.get(f"/goals/{goal_id}").json()

    for field in ("progress_pct", "current_value", "state", "is_completed", "completed_at"):
        assert after[field] == before[field]
        assert data["goal"][field] == before[field]


def test_checks_cascade_on_goal_delete(client: TestClient, db_session):
    goal_id = _create_goal(client)
    client.post(f"/goals/{goal_id}/checkin", json={})
    assert db_session.query(GoalDayCheck).filter(GoalDayCheck.goal_id == goal_id).count() == 1

    resp = client.delete(f"/goals/{goal_id}")
    assert resp.status_code == 204
    assert db_session.query(GoalDayCheck).filter(GoalDayCheck.goal_id == goal_id).count() == 0


@pytest.mark.parametrize("day_offset", [0, -1])
def test_data_persists_across_requests(client: TestClient, db_session, day_offset):
    """A check written by one request is visible to later reads (survives
    process restarts by construction — it is a committed DB row, not state)."""
    goal_id = _create_goal(client)
    day = (get_logical_today() + timedelta(days=day_offset)).isoformat()
    client.post(f"/goals/{goal_id}/checkin", json={"check_date": day})

    listed = client.get("/goals/day-checks", params={"check_date": day}).json()
    assert listed["total"] == 1
    assert listed["checks"][0]["check_date"] == day


def test_endpoints_require_auth(client_no_auth: TestClient):
    assert client_no_auth.get("/goals/day-checks").status_code == 401
    assert client_no_auth.post("/goals/1/checkin", json={}).status_code == 401
    assert client_no_auth.delete("/goals/1/checkin").status_code == 401
