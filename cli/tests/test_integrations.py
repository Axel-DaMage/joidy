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


def test_status_unreachable_api_exits_5(invoke, api):
    """An unreachable API must not masquerade as a healthy report (#2368)."""

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    api.respond["fn"] = handler
    result = invoke("integrations", "status")
    assert result.exit_code == 5


def test_status_all_probes_failed_exits_nonzero(invoke, api):
    """When every provider probe fails, the command must signal failure (#2368)."""
    api.respond["fn"] = lambda req: httpx.Response(404, json={"detail": "not found"})
    result = invoke("integrations", "status")
    assert result.exit_code != 0


def test_connect_google_code_rejected(invoke, api):
    """There is no POST /integrations/google/connect — --code is a usage error (#2368)."""
    api.respond["fn"] = _full_handler
    result = invoke("integrations", "connect", "google", "--code", "oauth-code")
    assert result.exit_code == 2
    assert api.records == []


def test_status_jq_filter(invoke, api):
    api.respond["fn"] = _full_handler
    result = invoke("integrations", "status", "--jq", "google.connected")
    assert result.exit_code == 0
    assert output_json(result) is False


def test_help_lists_integrations(invoke):
    result = invoke("--help")
    assert result.exit_code == 0
    assert "integrations" in result.output


def test_health_returns_snapshot(invoke, api):
    api.respond["fn"] = _handler_for(
        {
            "/integrations/health": httpx.Response(
                200,
                json={
                    "checked_at": "2026-02-09T12:00:00+00:00",
                    "integrations": {
                        "github": {
                            "state": "needs_reauth",
                            "since": "2026-02-09T11:00:00+00:00",
                            "strikes": 1,
                            "notified": True,
                        }
                    },
                },
            )
        }
    )
    result = invoke("integrations", "health")
    assert result.exit_code == 0, combined(result)
    data = output_json(result)
    assert data["integrations"]["github"]["state"] == "needs_reauth"
    assert [r.url.path for r in api.records] == ["/integrations/health"]
    assert api.records[0].method == "GET"


def test_health_check_runs_fresh_sweep(invoke, api):
    api.respond["fn"] = _handler_for(
        {"/integrations/health/check": httpx.Response(200, json={"checked_at": "t", "integrations": {}})}
    )
    result = invoke("integrations", "health", "--check")
    assert result.exit_code == 0, combined(result)
    request = api.records[-1]
    assert request.method == "POST"
    assert request.url.path == "/integrations/health/check"


def test_commands_tree_includes_integrations(invoke):
    result = invoke("commands", "--json")
    assert result.exit_code == 0
    commands = [c["command"] for c in output_json(result)["commands"]]
    assert "integrations status" in commands
    assert "integrations list" in commands
    assert "integrations connect" in commands
    assert "integrations health" in commands
