"""CLI coverage for the #2308 infrastructure domains.

``joidy push`` (VAPID key, subscribe/unsubscribe/test), ``joidy metrics``
(Prometheus exposition) and ``joidy system power`` (the /system/power API —
distinct from the stack passthroughs `system sleep|wake`).
"""

from __future__ import annotations

import httpx

from tests.conftest import combined, last_body, output_json

# ─── push ────────────────────────────────────────────────────────────────────


def test_push_vapid_key(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(200, json={"publicKey": "BK…"})
    result = invoke("push", "vapid-key", "--json")
    assert result.exit_code == 0, combined(result)
    request = api.records[-1]
    assert request.method == "GET"
    assert request.url.path == "/push/vapid-public-key"
    assert output_json(result) == {"publicKey": "BK…"}


def test_push_subscribe_with_flags(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(200, json={"status": "ok"})
    result = invoke(
        "push",
        "subscribe",
        "--endpoint",
        "https://push.example.com/sub/1",
        "--p256dh",
        "p256-key",
        "--auth",
        "auth-secret",
        "--json",
    )
    assert result.exit_code == 0, combined(result)
    request = api.records[-1]
    assert request.method == "POST"
    assert request.url.path == "/push/subscribe"
    assert last_body(api) == {
        "endpoint": "https://push.example.com/sub/1",
        "keys": {"p256dh": "p256-key", "auth": "auth-secret"},
    }


def test_push_subscribe_from_file(invoke, api, tmp_path):
    sub = tmp_path / "sub.json"
    sub.write_text('{"endpoint": "https://push.example.com/e", "keys": {"p256dh": "k", "auth": "a"}}')
    api.respond["fn"] = lambda req: httpx.Response(200, json={"status": "ok"})
    result = invoke("push", "subscribe", "--file", str(sub))
    assert result.exit_code == 0, combined(result)
    assert last_body(api) == {
        "endpoint": "https://push.example.com/e",
        "keys": {"p256dh": "k", "auth": "a"},
    }


def test_push_subscribe_from_stdin(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(200, json={"status": "ok"})
    result = invoke(
        "push",
        "subscribe",
        "--file",
        "-",
        stdin='{"endpoint": "https://p.example/e", "keys": {"p256dh": "k", "auth": "a"}}',
    )
    assert result.exit_code == 0, combined(result)
    assert last_body(api)["endpoint"] == "https://p.example/e"


def test_push_subscribe_requires_input(invoke, api):
    missing = invoke("push", "subscribe", "--endpoint", "https://e.example/x")
    assert missing.exit_code == 2
    conflict = invoke("push", "subscribe", "--file", "x.json", "--auth", "a")
    assert conflict.exit_code == 2
    assert api.records == []


def test_push_subscribe_bad_json(invoke, api):
    result = invoke("push", "subscribe", "--file", "-", stdin="not json")
    assert result.exit_code == 2
    assert api.records == []


def test_push_unsubscribe_and_test(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(200, json={"status": "ok"})
    result = invoke("push", "unsubscribe", "--json")
    assert result.exit_code == 0
    request = api.records[-1]
    assert request.method == "POST"
    assert request.url.path == "/push/unsubscribe"

    result = invoke("push", "test", "--title", "Hi", "--body", "there", "--json")
    assert result.exit_code == 0
    assert api.records[-1].url.path == "/push/test"
    assert last_body(api) == {"title": "Hi", "body": "there"}


# ─── metrics ─────────────────────────────────────────────────────────────────


def test_metrics_plain_passthrough(invoke, api):
    text = "# HELP up\n# TYPE up gauge\njoidy_up 1\n"
    api.respond["fn"] = lambda req: httpx.Response(200, text=text)
    result = invoke("metrics", "--output", "plain")
    assert result.exit_code == 0, combined(result)
    request = api.records[-1]
    assert request.method == "GET"
    assert request.url.path == "/metrics"
    assert "joidy_up 1" in result.output


def test_metrics_json_wraps_text(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(200, text="joidy_up 1\n")
    result = invoke("metrics", "--json")
    assert result.exit_code == 0
    assert output_json(result) == "joidy_up 1\n"


# ─── system power ────────────────────────────────────────────────────────────


def test_system_power_status(invoke, api):
    payload = {
        "docker_available": True,
        "services": [{"name": "api", "status": "running", "healthy": True}],
        "hibernating": False,
    }
    api.respond["fn"] = lambda req: httpx.Response(200, json=payload)
    result = invoke("system", "power", "status", "--json")
    assert result.exit_code == 0, combined(result)
    request = api.records[-1]
    assert request.method == "GET"
    assert request.url.path == "/system/power/status"
    assert output_json(result) == payload


def test_system_power_sleep_and_wake(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(
        200, json={"status": "ok", "message": "Hibernated 2 service(s).", "affected": ["ai-service", "worker"]}
    )
    result = invoke("system", "power", "sleep", "--json")
    assert result.exit_code == 0
    assert api.records[-1].method == "POST"
    assert api.records[-1].url.path == "/system/power/sleep"

    api.respond["fn"] = lambda req: httpx.Response(200, json={"status": "ok", "affected": ["worker"]})
    result = invoke("system", "power", "wake", "--json")
    assert result.exit_code == 0
    assert api.records[-1].url.path == "/system/power/wake"
    assert output_json(result)["affected"] == ["worker"]


def test_system_power_shutdown_requires_yes_non_tty(invoke, api):
    refused = invoke("system", "power", "shutdown")
    assert refused.exit_code == 2
    assert api.records == []

    api.respond["fn"] = lambda req: httpx.Response(200, json={"status": "ok", "affected": ["frontend"]})
    result = invoke("system", "power", "shutdown", "--yes", "--json")
    assert result.exit_code == 0, combined(result)
    assert api.records[-1].method == "POST"
    assert api.records[-1].url.path == "/system/power/shutdown"


def test_system_power_disabled_endpoint_maps_404(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(404, json={"detail": "Not Found"})
    result = invoke("system", "power", "sleep", "--json")
    assert result.exit_code == 4


# ─── share-tunnel (#2572) ────────────────────────────────────────────────────


def test_share_tunnel_status(invoke, api):
    payload = {
        "enabled": True,
        "url": "https://frost-pine-river-42.trycloudflare.com",
        "registered_at": "2026-12-27T00:00:00+00:00",
        "public_url": "https://frost-pine-river-42.trycloudflare.com",
        "active": True,
        "runtime": "running",
    }
    api.respond["fn"] = lambda req: httpx.Response(200, json=payload)
    result = invoke("share-tunnel", "status", "--json")
    assert result.exit_code == 0, combined(result)
    request = api.records[-1]
    assert request.method == "GET"
    assert request.url.path == "/share-tunnel/status"
    assert output_json(result) == payload


def test_share_tunnel_enable(invoke, api):
    payload = {
        "enabled": True,
        "url": None,
        "registered_at": None,
        "public_url": None,
        "active": False,
        "runtime": "starting",
    }
    api.respond["fn"] = lambda req: httpx.Response(200, json=payload)
    result = invoke("share-tunnel", "enable", "--yes", "--json")
    assert result.exit_code == 0, combined(result)
    request = api.records[-1]
    assert request.method == "POST"
    assert request.url.path == "/share-tunnel/enable"
    assert output_json(result) == payload


def test_share_tunnel_disable(invoke, api):
    payload = {
        "enabled": False,
        "url": None,
        "registered_at": None,
        "public_url": None,
        "active": False,
        "runtime": "stopped",
    }
    api.respond["fn"] = lambda req: httpx.Response(200, json=payload)
    result = invoke("share-tunnel", "disable", "--yes", "--json")
    assert result.exit_code == 0, combined(result)
    request = api.records[-1]
    assert request.method == "POST"
    assert request.url.path == "/share-tunnel/disable"
    assert output_json(result) == payload


def test_share_tunnel_toggle_requires_yes_non_tty(invoke, api):
    refused = invoke("share-tunnel", "enable")
    assert refused.exit_code == 2
    refused = invoke("share-tunnel", "disable")
    assert refused.exit_code == 2
    assert api.records == []
