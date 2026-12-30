"""joidy goals — including per-period instance completion."""

import httpx

from tests.conftest import combined, last_body, output_json

GOAL = {"id": 7, "title": "Ship it", "state": "ACTIVE", "temporality": "DAILY"}


def test_goals_new_oneoff(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(201, json=GOAL)
    result = invoke("goals", "new", "--title", "Ship it")
    assert result.exit_code == 0, combined(result)
    body = last_body(api)
    assert api.records[-1].url.path == "/goals/"
    assert body["title"] == "Ship it"
    assert body["temporality"] == "ONEOFF"
    assert body["measurement_type"] == "COUNT"


def test_goals_new_temporality_instance(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(201, json=GOAL)
    result = invoke(
        "goals",
        "new",
        "--title",
        "Read",
        "--temporality",
        "daily",
        "--target",
        "30",
        "--fail-config",
        "snowball",
        "--priority",
        "5",
    )
    assert result.exit_code == 0
    body = last_body(api)
    assert body["temporality"] == "DAILY"
    assert body["target_value"] == 30.0
    assert body["fail_config"] == "SNOWBALL"
    assert body["priority"] == 5


def test_goals_new_invalid_temporality(invoke, api):
    result = invoke("goals", "new", "--title", "x", "--temporality", "hourly")
    assert result.exit_code == 2
    assert api.records == []


def test_goals_ls_state_filter(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(200, json=[GOAL])
    result = invoke("goals", "ls", "--state", "active")
    assert result.exit_code == 0
    assert api.records[-1].url.params["state"] == "ACTIVE"


def test_goals_done(invoke, api):
    # AC: per-period instance completion — POST /goals/{id}/complete.
    payload = {"goal": {**GOAL, "state": "COMPLETED", "is_completed": True}, "gamification": {"xp_awarded": 50}}
    api.respond["fn"] = lambda req: httpx.Response(200, json=payload)
    result = invoke("goals", "done", "7")
    assert result.exit_code == 0
    assert api.records[-1].method == "POST"
    assert api.records[-1].url.path == "/goals/7/complete"
    data = output_json(result)
    assert data["goal"]["id"] == 7


def test_goals_done_already_completed(invoke, api):
    payload = {"goal": GOAL, "gamification": {}, "already_completed": True}
    api.respond["fn"] = lambda req: httpx.Response(200, json=payload)
    result = invoke("goals", "done", "7", "--jq", "already_completed")
    assert result.exit_code == 0
    assert output_json(result) is True


def test_goals_fail(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(200, json={**GOAL, "state": "FAILED"})
    result = invoke("goals", "fail", "7")
    assert result.exit_code == 0
    assert api.records[-1].url.path == "/goals/7/fail"


def test_goals_rm_requires_yes(invoke, api):
    result = invoke("goals", "rm", "7")
    assert result.exit_code == 2
    assert api.records == []


def test_goals_checkin(invoke, api):
    # AC: POST /goals/{id}/checkin with optional --date/--source (#2518).
    payload = {
        "goal": GOAL,
        "day_check": {"id": 3, "goal_id": 7, "check_date": "2026-12-29", "checked_at": None, "source": "manual"},
        "check_date": "2026-12-29",
        "checked_today": True,
        "already_checked": False,
    }
    api.respond["fn"] = lambda req: httpx.Response(200, json=payload)
    result = invoke("goals", "checkin", "7", "--json")
    assert result.exit_code == 0, combined(result)
    request = api.records[-1]
    assert request.method == "POST"
    assert request.url.path == "/goals/7/checkin"
    assert last_body(api) == {"source": "manual"}
    data = output_json(result)
    assert data["checked_today"] is True
    assert data["day_check"]["goal_id"] == 7


def test_goals_checkin_with_date_and_source(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(200, json={"checked_today": True})
    result = invoke("goals", "checkin", "7", "--date", "2026-12-28", "--source", "ritual", "--json")
    assert result.exit_code == 0, combined(result)
    assert last_body(api) == {"source": "ritual", "check_date": "2026-12-28"}


def test_goals_checkin_invalid_source(invoke, api):
    result = invoke("goals", "checkin", "7", "--source", "bogus")
    assert result.exit_code == 2
    assert api.records == []


def test_goals_uncheckin(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(200, json={"removed": True, "checked_today": False})
    result = invoke("goals", "uncheckin", "7", "--json")
    assert result.exit_code == 0, combined(result)
    request = api.records[-1]
    assert request.method == "DELETE"
    assert request.url.path == "/goals/7/checkin"
    assert "check_date" not in request.url.params
    assert output_json(result)["removed"] is True


def test_goals_uncheckin_with_date(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(200, json={"removed": True})
    result = invoke("goals", "uncheckin", "7", "--date", "2026-12-28", "--json")
    assert result.exit_code == 0, combined(result)
    assert api.records[-1].url.params["check_date"] == "2026-12-28"


def test_goals_day_checks(invoke, api):
    payload = {
        "date": "2026-12-29",
        "goal_ids": [7, 9],
        "total": 2,
        "checks": [{"goal_id": 7}, {"goal_id": 9}],
    }
    api.respond["fn"] = lambda req: httpx.Response(200, json=payload)
    result = invoke("goals", "day-checks", "--json")
    assert result.exit_code == 0, combined(result)
    request = api.records[-1]
    assert request.method == "GET"
    assert request.url.path == "/goals/day-checks"
    assert output_json(result)["total"] == 2


def test_goals_day_checks_with_date(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(200, json={"date": "2026-12-28", "total": 0})
    result = invoke("goals", "day-checks", "--date", "2026-12-28", "--json")
    assert result.exit_code == 0, combined(result)
    assert api.records[-1].url.params["check_date"] == "2026-12-28"
