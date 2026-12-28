"""joidy integrations status."""

import httpx

from tests.conftest import combined, output_json


def _handler_for(paths: dict[str, httpx.Response]):
    def handler(request: httpx.Request) -> httpx.Response:
        return paths.get(request.url.path, httpx.Response(404, json={"detail": "not found"}))

    return handler


def _full_handler(request: httpx.Request) -> httpx.Response:
    bodies = {
        "/integrations/google/status": {"connected": False},
        "/integrations/google/calendar/status": {
            "connected": False,
            "calendars": 0,
            "cached_events": 0,
            "last_synced_at": None,
        },
        "/integrations/gmail/status": {
            "connected": False,
            "gmail_read": None,
            "gmail_modify": None,
            "gmail_send": None,
            "watch": {"configured": False, "state": None},
            "accounts": [],
        },
        "/integrations/contacts/status": {
            "connected": False,
            "contacts_read": None,
            "contacts_write": None,
        },
        "/integrations/github/status": {"connected": False},
        "/telegram/status": {"configured": False},
        "/integrations/strava/status": {"connected": False},
        "/integrations/spotify/status": {"connected": False},
    }
    body = bodies.get(request.url.path)
    if body is None:
        return httpx.Response(404, json={"detail": "not found"})
    return httpx.Response(200, json=body)


def test_status_aggregates_all_integrations(invoke, api):
    api.respond["fn"] = _full_handler
    result = invoke("integrations", "status")
    assert result.exit_code == 0, combined(result)

    data = output_json(result)
    assert set(data) == {"google", "calendar", "gmail", "contacts", "github", "telegram", "strava", "spotify"}
    assert data["google"]["connected"] is False
    assert data["gmail"]["accounts"] == []
    assert data["contacts"]["contacts_read"] is None

    requested = {r.url.path for r in api.records}
    assert requested == {
        "/integrations/google/status",
        "/integrations/google/calendar/status",
        "/integrations/gmail/status",
        "/integrations/contacts/status",
        "/integrations/github/status",
        "/telegram/status",
        "/integrations/strava/status",
        "/integrations/spotify/status",
    }


def test_status_single_provider(invoke, api):
    api.respond["fn"] = _full_handler
    result = invoke("integrations", "status", "strava")
    assert result.exit_code == 0, combined(result)
    assert output_json(result) == {"connected": False}
    assert [r.url.path for r in api.records] == ["/integrations/strava/status"]


def test_list_integrations(invoke, api):
    api.respond["fn"] = _full_handler
    result = invoke("integrations", "list")
    assert result.exit_code == 0, combined(result)
    rows = output_json(result)
    assert len(rows) == 8
    assert {r["name"] for r in rows} == {
        "google",
        "calendar",
        "gmail",
        "contacts",
        "github",
        "telegram",
        "strava",
        "spotify",
    }


def test_connect_and_disconnect_provider(invoke, api):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/integrations/strava/auth":
            return httpx.Response(200, json={"auth_url": "https://strava.example/oauth"})
        if request.url.path == "/integrations/strava/disconnect" and request.method == "POST":
            return httpx.Response(200, json={"disconnected": True})
        return httpx.Response(404, json={"detail": "not found"})

    api.respond["fn"] = handler
    res = invoke("integrations", "connect", "strava")
    assert res.exit_code == 0, combined(res)
    assert output_json(res)["auth_url"] == "https://strava.example/oauth"

    res_no_yes = invoke("integrations", "disconnect", "strava")
    assert res_no_yes.exit_code == 2

    res_disc = invoke("integrations", "disconnect", "strava", "--yes")
    assert res_disc.exit_code == 0, combined(res_disc)
    assert output_json(res_disc)["disconnected"] is True


def test_status_tolerates_missing_endpoint(invoke, api):
    """An older API without the contacts router still yields a report."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/integrations/contacts/status":
            return httpx.Response(404, json={"detail": "Not Found"})
        return _full_handler(request)

    api.respond["fn"] = handler
    result = invoke("integrations", "status")
    assert result.exit_code == 0, combined(result)

    data = output_json(result)
    assert data["google"]["connected"] is False
    assert data["contacts"]["status_code"] == 404
    assert "error" in data["contacts"]


def test_status_auth_failure_exits_3(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(401, json={"detail": "Not authenticated"})
    result = invoke("integrations", "status")
    assert result.exit_code == 3


def test_status_jq_filter(invoke, api):
    api.respond["fn"] = _full_handler
    result = invoke("integrations", "status", "--jq", "google.connected")
    assert result.exit_code == 0
    assert output_json(result) is False


def test_help_lists_integrations(invoke):
    result = invoke("--help")
    assert result.exit_code == 0
    assert "integrations" in result.output


def test_commands_tree_includes_integrations(invoke):
    result = invoke("commands", "--json")
    assert result.exit_code == 0
    by_cmd = {c["command"]: c for c in output_json(result)["commands"]}
    assert "integrations status" in by_cmd
    assert "integrations list" in by_cmd
    assert "integrations connect" in by_cmd
    assert "integrations plugins list" in by_cmd
    assert "integrations plugins get" in by_cmd
    assert "integrations plugins config" in by_cmd
    assert by_cmd["integrations plugins config"]["mutating"] is False
    assert "integrations plugins set-config" in by_cmd
    assert by_cmd["integrations plugins set-config"]["mutating"] is True


def test_plugins_list_get_config_and_set_config(invoke, api, tmp_path):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/integrations/obsidian/plugins":
            return httpx.Response(
                200,
                json={
                    "plugins": [{"plugin_id": "obsidian-git", "plugin_name": "Git", "version": "2.24.0"}],
                    "count": 1,
                },
            )
        if request.method == "GET" and request.url.path == "/integrations/obsidian/plugins/obsidian-git":
            return httpx.Response(
                200,
                json={"plugin_id": "obsidian-git", "plugin_name": "Git", "version": "2.24.0", "config_json": {}},
            )
        if request.method == "GET" and request.url.path == "/integrations/obsidian/plugins/obsidian-git/config":
            return httpx.Response(200, json={"autoSaveInterval": 5})
        if request.method == "PUT" and request.url.path == "/integrations/obsidian/plugins/obsidian-git/config":
            return httpx.Response(
                200, json={"plugin_id": "obsidian-git", "config": {"autoSaveInterval": 10}, "written_to_vault": True}
            )
        return httpx.Response(404, json={"detail": "not found"})

    api.respond["fn"] = handler

    r_list = invoke("integrations", "plugins", "list")
    assert r_list.exit_code == 0, combined(r_list)
    assert output_json(r_list)["count"] == 1

    r_get = invoke("integrations", "plugins", "get", "obsidian-git")
    assert r_get.exit_code == 0, combined(r_get)
    assert output_json(r_get)["plugin_id"] == "obsidian-git"

    r_cfg = invoke("integrations", "plugins", "config", "obsidian-git")
    assert r_cfg.exit_code == 0, combined(r_cfg)
    assert output_json(r_cfg) == {"autoSaveInterval": 5}

    r_set = invoke("integrations", "plugins", "set-config", "obsidian-git", "--data", '{"autoSaveInterval": 10}')
    assert r_set.exit_code == 0, combined(r_set)
    assert output_json(r_set)["written_to_vault"] is True

    cfg_file = tmp_path / "data.json"
    cfg_file.write_text('{"autoSaveInterval": 10}', encoding="utf-8")
    r_file = invoke("integrations", "plugins", "set-config", "obsidian-git", "--file", str(cfg_file))
    assert r_file.exit_code == 0, combined(r_file)

    r_bad = invoke("integrations", "plugins", "set-config", "obsidian-git", "--data", "[1, 2]")
    assert r_bad.exit_code == 2
