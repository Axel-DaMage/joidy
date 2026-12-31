"""Tests for ``joidy agent`` — CLI parity for the /agent-tools surface (#2552).

Covers the tool catalogue, settings read/update (including the read-modify-
write the auto-confirm allowlist needs), the action audit trail, batch
confirm, reject, and the tool-calling chat passthrough.
"""

from __future__ import annotations

import json

import httpx

from tests.conftest import combined, last_body, output_json


def _agent_handler(req: httpx.Request) -> httpx.Response:
    p = req.url.path
    if p == "/agent-tools" and req.method == "GET":
        return httpx.Response(
            200,
            json={
                "tools": [
                    {"name": "search_notes", "kind": "read", "enabled": True, "auto_confirm": False},
                    {"name": "create_note", "kind": "write", "enabled": True, "auto_confirm": False},
                ]
            },
        )
    if p == "/agent-tools/settings" and req.method == "GET":
        return httpx.Response(
            200,
            json={"enabled": {"create_note": False}, "auto_confirm": ["create_goal", "checkin_streak"]},
        )
    if p == "/agent-tools/settings" and req.method == "PUT":
        return httpx.Response(200, json={"enabled": {"create_note": True}, "auto_confirm": []})
    if p == "/agent-tools/actions" and req.method == "GET":
        return httpx.Response(
            200,
            json={"actions": [{"id": 7, "tool": "create_note", "status": "pending"}]},
        )
    if p == "/agent-tools/actions/confirm" and req.method == "POST":
        body = json.loads(req.content)
        return httpx.Response(200, json={"results": [{"id": i, "status": "executed"} for i in body["ids"]]})
    if p == "/agent-tools/actions/9/reject" and req.method == "POST":
        return httpx.Response(200, json={"action": {"id": 9, "status": "rejected"}})
    if p == "/agent-tools/chat" and req.method == "POST":
        return httpx.Response(
            200,
            json={"status": "success", "response": "done", "pending_actions": [{"id": 7}], "session_id": 1},
        )
    if p == "/ai/chat/history" and req.method == "GET":
        return httpx.Response(
            200,
            json={
                "session_id": 1,
                "messages": [{"role": "user", "content": "hello"}, {"role": "assistant", "content": "hi"}],
            },
        )
    return httpx.Response(404)


def test_agent_tools_lists_catalogue(invoke, api):
    api.respond["fn"] = _agent_handler
    result = invoke("agent", "tools")
    assert result.exit_code == 0, combined(result)
    assert api.records[-1].url.path == "/agent-tools"
    data = output_json(result)
    assert [t["name"] for t in data["tools"]] == ["search_notes", "create_note"]


def test_agent_settings_reads_when_no_flags(invoke, api):
    api.respond["fn"] = _agent_handler
    result = invoke("agent", "settings")
    assert result.exit_code == 0, combined(result)
    assert api.records[-1].method == "GET"
    assert api.records[-1].url.path == "/agent-tools/settings"
    assert output_json(result)["auto_confirm"] == ["create_goal", "checkin_streak"]


def test_agent_settings_enable_disable_put_partial(invoke, api):
    api.respond["fn"] = _agent_handler
    result = invoke("agent", "settings", "--enable", "create_note", "--disable", "search_notes")
    assert result.exit_code == 0, combined(result)
    request = api.records[-1]
    assert request.method == "PUT"
    # `enabled` merges server-side — only the touched keys are sent.
    assert last_body(api) == {"enabled": {"create_note": True, "search_notes": False}}


def test_agent_settings_auto_confirm_read_modify_write(invoke, api):
    api.respond["fn"] = _agent_handler
    result = invoke(
        "agent",
        "settings",
        "--auto-confirm",
        "create_note",
        "--no-auto-confirm",
        "checkin_streak",
    )
    assert result.exit_code == 0, combined(result)
    # GET first (allowlist replace semantics), then the PUT.
    assert [r.method for r in api.records] == ["GET", "PUT"]
    assert api.records[0].url.path == "/agent-tools/settings"
    # checkin_streak removed, create_goal kept, create_note appended.
    assert last_body(api)["auto_confirm"] == ["create_goal", "create_note"]


def test_agent_settings_rejects_conflicting_flags(invoke, api):
    api.respond["fn"] = _agent_handler
    result = invoke("agent", "settings", "--enable", "create_note", "--disable", "create_note")
    assert result.exit_code == 2
    assert all(r.method != "PUT" for r in api.records)


def test_agent_actions_filters(invoke, api):
    api.respond["fn"] = _agent_handler
    result = invoke("agent", "actions", "--status", "pending", "--limit", "10")
    assert result.exit_code == 0, combined(result)
    request = api.records[-1]
    assert request.url.path == "/agent-tools/actions"
    assert request.url.params["status"] == "pending"
    assert request.url.params["limit"] == "10"
    assert output_json(result)["actions"][0]["status"] == "pending"


def test_agent_actions_rejects_bad_status(invoke, api):
    api.respond["fn"] = _agent_handler
    result = invoke("agent", "actions", "--status", "bogus")
    assert result.exit_code == 2
    assert api.records == []


def test_agent_confirm_batches_ids(invoke, api):
    api.respond["fn"] = _agent_handler
    result = invoke("agent", "confirm", "7", "8")
    assert result.exit_code == 0, combined(result)
    request = api.records[-1]
    assert request.method == "POST"
    assert request.url.path == "/agent-tools/actions/confirm"
    assert last_body(api) == {"ids": [7, 8]}
    assert [r["status"] for r in output_json(result)["results"]] == ["executed", "executed"]


def test_agent_confirm_requires_ids(invoke, api):
    api.respond["fn"] = _agent_handler
    result = invoke("agent", "confirm")
    assert result.exit_code == 2
    assert api.records == []


def test_agent_confirm_respects_batch_cap(invoke, api):
    api.respond["fn"] = _agent_handler
    result = invoke("agent", "confirm", *[str(i) for i in range(1, 27)])
    assert result.exit_code == 2
    assert api.records == []


def test_agent_reject(invoke, api):
    api.respond["fn"] = _agent_handler
    result = invoke("agent", "reject", "9")
    assert result.exit_code == 0, combined(result)
    assert api.records[-1].url.path == "/agent-tools/actions/9/reject"
    assert output_json(result)["action"]["status"] == "rejected"


def test_agent_reject_not_found(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(404, json={"detail": "Action not found"})
    result = invoke("agent", "reject", "12345")
    assert result.exit_code == 4


def test_agent_chat_posts_message(invoke, api):
    api.respond["fn"] = _agent_handler
    result = invoke("agent", "chat", "create a note about X")
    assert result.exit_code == 0, combined(result)
    assert api.records[-1].url.path == "/agent-tools/chat"
    assert last_body(api)["messages"] == [{"role": "user", "content": "create a note about X"}]
    assert output_json(result)["pending_actions"] == [{"id": 7}]


def test_agent_chat_replays_session_history(invoke, api):
    api.respond["fn"] = _agent_handler
    result = invoke("agent", "chat", "follow-up", "--session-id", "1")
    assert result.exit_code == 0, combined(result)
    body = last_body(api)
    assert body["session_id"] == 1
    assert [m["content"] for m in body["messages"]] == ["hello", "hi", "follow-up"]


def test_agent_chat_stale_session_id_fails(invoke, api):
    api.respond["fn"] = _agent_handler
    result = invoke("agent", "chat", "stale", "--session-id", "999")
    assert result.exit_code == 2
    assert all(r.url.path != "/agent-tools/chat" for r in api.records)


def test_agent_commands_surface_in_manifest(invoke):
    data = output_json(invoke("--commands-json"))
    paths = {entry["command"] for entry in data["commands"]}
    assert {
        "agent chat",
        "agent tools",
        "agent settings",
        "agent actions",
        "agent confirm",
        "agent reject",
    } <= paths
    mutating = {entry["command"]: entry["mutating"] for entry in data["commands"]}
    assert mutating["agent tools"] is False
    assert mutating["agent actions"] is False
    assert mutating["agent confirm"] is True
    assert mutating["agent reject"] is True
