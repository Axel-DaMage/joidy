"""Agent-native CLI contract tests: output modes, structured errors, introspection, aliases, and new subcommands."""

from __future__ import annotations

import json

import httpx
from joidy_cli import config

from tests.conftest import combined, last_body, output_json


def test_commands_json_eager_flag(invoke):
    result = invoke("--commands-json")
    assert result.exit_code == 0, combined(result)
    data = output_json(result)
    assert data["name"] == "joidy"
    assert data["schema_version"] == 2
    commands = {c["command"] for c in data["commands"]}
    for expected in (
        "notes ls",
        "notes search",
        "goals ls",
        "goals pause",
        "streaks ls",
        "streaks get",
        "tags ls",
        "tags tree",
        "skills ls",
        "skills tree",
        "ai chat",
        "ai classify",
        "config list",
        "config get",
        "config set",
        "sync status",
        "sync trigger",
        "gamification status",
        "gamification xp",
        "integrations list",
        "integrations connect",
        "vault status",
        "inbox ls",
        "ritual today",
        "focus ls",
        "calendar ls",
        "planning get",
        "mood today",
        "folders ls",
        "analytics dashboard",
        "export notes",
        "auth token",
        "auth refresh",
        "auth passwd",
        "auth sessions ls",
        "auth sessions revoke",
        "users ls",
        "users new",
        "users me",
        "users edit",
        "users rm",
        "users revoke-sessions",
        "push vapid-key",
        "push subscribe",
        "metrics",
        "system power status",
        "system power shutdown",
        "integrations gmail ls",
        "integrations gmail send",
        "integrations github issue-new",
        "integrations github repos",
        "integrations contacts ls",
        "integrations strava activities",
        "integrations spotify play",
        "backup",
        "restore",
        "idle",
        "doctor",
    ):
        assert expected in commands, f"missing {expected} from --commands-json"


def test_output_modes_json_table_plain(invoke, api):
    rows = [
        {"id": 1, "title": "First", "status": "ACTIVE"},
        {"id": 2, "title": "Second", "status": "DONE"},
    ]
    api.respond["fn"] = lambda req: httpx.Response(200, json=rows)

    res_json = invoke("goals", "ls", "--output", "json")
    assert res_json.exit_code == 0
    assert output_json(res_json) == rows

    res_table = invoke("goals", "ls", "--output", "table", "--no-color")
    assert res_table.exit_code == 0
    assert "id" in res_table.output
    assert "First" in res_table.output
    assert "\x1b[" not in res_table.output

    res_plain = invoke("goals", "ls", "-o", "plain")
    assert res_plain.exit_code == 0
    lines = res_plain.output.strip().splitlines()
    assert lines[0] == "id\ttitle\tstatus"
    assert lines[1] == "1\tFirst\tACTIVE"
    assert lines[2] == "2\tSecond\tDONE"


def test_invalid_output_mode_exits_2(invoke, api):
    called: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        called.append(f"{req.method} {req.url.path}")
        return httpx.Response(200, json=[])

    api.respond["fn"] = handler
    result = invoke("notes", "rm", "1", "--yes", "--output", "xml")
    assert result.exit_code == 2
    assert called == []


def test_structured_json_error_on_stderr(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(404, json={"detail": "Goal not found"})
    result = invoke("goals", "get", "999", "--json")
    assert result.exit_code == 4
    err_stream = getattr(result, "stderr", "") or result.output
    payload = json.loads(err_stream.strip().splitlines()[-1])
    assert payload["error"]["code"] == "not_found"
    assert payload["error"]["exit_code"] == 4
    assert "Goal not found" in payload["error"]["message"]
    assert payload["error"]["status"] == 404
    assert "hint" in payload["error"]


def test_no_color_env_disables_ansi(invoke, api, monkeypatch):
    monkeypatch.setenv("NO_COLOR", "1")
    api.respond["fn"] = lambda req: httpx.Response(200, json=[{"id": 1, "title": "A"}])
    res = invoke("notes", "ls", "--output", "table")
    assert res.exit_code == 0
    assert "\x1b[" not in res.output


def test_hidden_aliases_work(invoke, api):
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/notes/":
            return httpx.Response(200, json=[{"id": 1, "title": "N"}])
        if req.url.path == "/goals/1/complete":
            return httpx.Response(200, json={"id": 1, "status": "COMPLETED"})
        if req.url.path == "/personal-streaks/1/checkin":
            return httpx.Response(200, json={"id": 1, "current_streak": 2})
        return httpx.Response(404)

    api.respond["fn"] = handler
    assert invoke("notes", "list").exit_code == 0
    assert invoke("goals", "complete", "1").exit_code == 0
    assert invoke("streaks", "check-in", "1").exit_code == 0


def test_auth_token_and_refresh(invoke, api):
    assert invoke("auth", "token", "--json").exit_code == 3

    res_tok = invoke("auth", "token", "--token", "test-token", "--json")
    assert res_tok.exit_code == 0
    assert output_json(res_tok)["token"] == "test-token"

    config.store_token("old-jwt", refresh_token="rt-1")
    api.respond["fn"] = lambda req: httpx.Response(
        200, json={"access_token": "new-jwt", "refresh_token": "rt-2", "token_type": "bearer"}
    )
    res_ref = invoke("auth", "refresh", "--token", "test-token", "--json")
    assert res_ref.exit_code == 0, combined(res_ref)
    assert output_json(res_ref)["status"] == "ok"
    assert last_body(api) == {"refresh_token": "rt-1"}
    assert config.get_refresh_token() == "rt-2"


def test_notes_search_backlinks_similar(invoke, api):
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/notes/search/semantic":
            return httpx.Response(200, json=[{"id": 7, "title": "Match", "score": 0.91}])
        if req.url.path == "/notes/7/backlinks":
            return httpx.Response(200, json=[{"id": 2, "title": "Linker"}])
        if req.url.path == "/notes/7/similar":
            return httpx.Response(200, json=[{"id": 3, "title": "Related"}])
        return httpx.Response(404)

    api.respond["fn"] = handler
    r1 = invoke("notes", "search", "deep work", "--limit", "5")
    assert r1.exit_code == 0
    assert output_json(r1)[0]["id"] == 7

    r2 = invoke("notes", "backlinks", "7")
    assert r2.exit_code == 0
    assert output_json(r2)[0]["id"] == 2

    r3 = invoke("notes", "similar", "7")
    assert r3.exit_code == 0
    assert output_json(r3)[0]["id"] == 3


def test_goals_edit_pause_resume_streak_queue(invoke, api):
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/goals/5" and req.method == "PUT":
            return httpx.Response(200, json={"id": 5, "title": "Updated"})
        if req.url.path == "/goals/5/pause":
            return httpx.Response(200, json={"id": 5, "status": "PAUSED"})
        if req.url.path == "/goals/5/resume":
            return httpx.Response(200, json={"id": 5, "status": "ACTIVE"})
        if req.url.path == "/goals/streak":
            return httpx.Response(200, json={"current_streak": 4})
        if req.url.path == "/goals/execution-queue":
            return httpx.Response(200, json=[{"id": 5}])
        return httpx.Response(404)

    api.respond["fn"] = handler
    assert output_json(invoke("goals", "edit", "5", "--title", "Updated"))["title"] == "Updated"
    assert output_json(invoke("goals", "pause", "5"))["status"] == "PAUSED"
    assert output_json(invoke("goals", "resume", "5"))["status"] == "ACTIVE"
    assert output_json(invoke("goals", "streak"))["current_streak"] == 4
    assert output_json(invoke("goals", "queue")) == [{"id": 5}]


def test_streaks_get_edit_stats_categories(invoke, api):
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/personal-streaks/" and req.method == "GET":
            return httpx.Response(200, json=[{"id": 10, "name": "Read"}])
        if req.url.path == "/personal-streaks/10" and req.method == "PUT":
            return httpx.Response(200, json={"id": 10, "name": "Read 30m"})
        if req.url.path == "/personal-streaks/stats":
            return httpx.Response(200, json={"total": 1})
        if req.url.path == "/personal-streaks/categories":
            return httpx.Response(200, json=["health", "study"])
        return httpx.Response(404)

    api.respond["fn"] = handler
    assert output_json(invoke("streaks", "get", "10"))["name"] == "Read"
    assert invoke("streaks", "get", "999").exit_code == 4
    assert output_json(invoke("streaks", "edit", "10", "--name", "Read 30m"))["name"] == "Read 30m"
    assert output_json(invoke("streaks", "stats"))["total"] == 1
    assert output_json(invoke("streaks", "categories")) == ["health", "study"]
