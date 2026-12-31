# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Tests for agent write tools + confirmation lifecycle (#2552).

AC coverage: write tools dry-run into pending actions (nothing mutates),
batch confirm executes end-to-end (goal + calendar task = one approval),
reject/expiry/disable close the write path, auto_confirm executes with an
audit row, and integration tools fail closed when the account/scope is
missing. All writes are auditable via ``agent_actions`` rows.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any, cast

from models.agent_action import AgentAction
from models.calendar_task import CalendarTask
from models.goal import Goal, GoalState
from models.note import Note
from models.personal_streaks import PersonalStreak, StreakCheckIn


def _post_tool(client, name: str, args: dict[str, Any]):
    return client.post(f"/internal/agent-tools/{name}", json={"arguments": args})


def _pending(client, name: str, args: dict[str, Any]) -> dict[str, Any]:
    """Drive a write tool to its pending-confirmation payload."""
    resp = _post_tool(client, name, args)
    assert resp.status_code == 200, resp.text
    result = cast(dict[str, Any], resp.json()["result"])
    assert result["status"] == "pending_confirmation", result
    assert result["action_id"]
    return result


def _confirm(client, *ids: int) -> dict[str, Any]:
    resp = client.post("/agent-tools/actions/confirm", json={"ids": list(ids)})
    assert resp.status_code == 200, resp.text
    return cast(dict[str, Any], resp.json())


class TestDryRun:
    def test_write_returns_pending_and_mutates_nothing(self, client, db_session):
        result = _pending(client, "create_note", {"title": "Agent note", "content": "hi"})
        assert "agent note" in result["preview"]["summary"].lower() or "Agent note" in result["preview"]["summary"]
        # Nothing written — only the pending audit row exists.
        assert db_session.query(Note).filter(Note.title == "Agent note").count() == 0
        row = db_session.query(AgentAction).filter(AgentAction.id == result["action_id"]).first()
        assert row is not None
        assert row.status == AgentAction.STATUS_PENDING
        assert row.tool == "create_note"
        assert row.args_digest  # digest recorded, raw args stored for replay
        assert row.arguments["title"] == "Agent note"

    def test_duplicate_pending_is_deduped(self, client, db_session):
        first = _pending(client, "create_note", {"title": "Same", "content": "x"})
        second = _pending(client, "create_note", {"title": "Same", "content": "x"})
        assert first["action_id"] == second["action_id"]
        assert db_session.query(AgentAction).filter(AgentAction.status == "pending").count() == 1

    def test_preview_missing_target_fails_before_pending(self, client, db_session):
        resp = _post_tool(client, "update_note", {"note_id": 999999, "title": "x"})
        assert resp.status_code == 200
        result = resp.json()["result"]
        assert result["status"] == "error"
        assert db_session.query(AgentAction).count() == 0

    def test_internal_listing_advertises_kind(self, client):
        resp = client.get("/internal/agent-tools")
        kinds = {t["name"]: t.get("kind") for t in resp.json()["tools"]}
        assert kinds["search_notes"] == "read"
        assert kinds["create_goal"] == "write"


class TestConfirm:
    def test_confirm_executes_write(self, client, db_session):
        pending = _pending(client, "create_note", {"title": "Confirmed note", "content": "body"})
        out = _confirm(client, pending["action_id"])
        assert out["results"][0]["status"] == "executed"
        note = db_session.query(Note).filter(Note.title == "Confirmed note").first()
        assert note is not None
        row = db_session.get(AgentAction, pending["action_id"])
        assert row.status == AgentAction.STATUS_EXECUTED
        assert row.actor == "user:1"
        assert row.result_summary  # audit payload recorded

    def test_batch_confirm_goal_and_task_one_approval(self, client, db_session):
        """AC: 'create a goal AND schedule focus time' resolves with a single
        confirmation call."""
        g = _pending(client, "create_goal", {"title": "Learn Rust", "target_value": 5})
        t = _pending(
            client,
            "create_calendar_task",
            {"title": "Focus time", "date": "2026-01-08", "start_time": "09:00"},
        )
        out = _confirm(client, g["action_id"], t["action_id"])
        assert [r["status"] for r in out["results"]] == ["executed", "executed"]
        goal = db_session.query(Goal).filter(Goal.title == "Learn Rust").first()
        assert goal is not None
        assert goal.state == GoalState.ACTIVE
        task = db_session.query(CalendarTask).filter(CalendarTask.title == "Focus time").first()
        assert task is not None
        assert str(task.date) == "2026-01-08"

    def test_set_goal_state_complete(self, client, db_session):
        db_session.add(Goal(title="Finish book"))
        db_session.flush()
        goal = db_session.query(Goal).filter(Goal.title == "Finish book").first()
        pending = _pending(client, "set_goal_state", {"goal_id": goal.id, "action": "complete"})
        out = _confirm(client, pending["action_id"])
        assert out["results"][0]["status"] == "executed"
        db_session.refresh(goal)
        assert goal.state == GoalState.COMPLETED
        assert goal.is_completed is True

    def test_streak_checkin_end_to_end(self, client, db_session):
        streak = PersonalStreak(name="Reading", frequency="daily", freeze_count=2)
        db_session.add(streak)
        db_session.flush()
        pending = _pending(client, "checkin_streak", {"streak_id": streak.id, "note": "done"})
        out = _confirm(client, pending["action_id"])
        assert out["results"][0]["status"] == "executed"
        ci = db_session.query(StreakCheckIn).filter(StreakCheckIn.streak_id == streak.id).first()
        assert ci is not None

    def test_freeze_streak(self, client, db_session):
        streak = PersonalStreak(name="Gym", frequency="daily", freeze_count=1, freeze_used=0)
        db_session.add(streak)
        db_session.flush()
        pending = _pending(client, "freeze_streak", {"streak_id": streak.id})
        out = _confirm(client, pending["action_id"])
        assert out["results"][0]["status"] == "executed"
        db_session.refresh(streak)
        assert streak.freeze_used == 1

    def test_reject_then_confirm_is_noop(self, client, db_session):
        pending = _pending(client, "create_note", {"title": "Rejected note"})
        resp = client.post(f"/agent-tools/actions/{pending['action_id']}/reject")
        assert resp.status_code == 200
        assert resp.json()["action"]["status"] == "rejected"
        out = _confirm(client, pending["action_id"])
        assert out["results"][0]["status"] == "already_resolved"
        assert db_session.query(Note).filter(Note.title == "Rejected note").count() == 0

    def test_confirm_unknown_id_reports_not_found(self, client, db_session):
        out = _confirm(client, 999999)
        assert out["results"][0]["status"] == "error"
        assert out["results"][0]["error"] == "not_found"

    def test_pending_expires(self, client, db_session):
        pending = _pending(client, "create_note", {"title": "Stale note"})
        row = db_session.get(AgentAction, pending["action_id"])
        row.created_at = datetime.now(UTC).replace(tzinfo=None) - timedelta(hours=25)
        db_session.commit()
        out = _confirm(client, pending["action_id"])
        assert out["results"][0]["status"] == "error"
        assert out["results"][0]["error"] == "expired"
        assert db_session.query(Note).filter(Note.title == "Stale note").count() == 0


class TestSettingsGate:
    def test_disabled_tool_fails_closed(self, client, db_session):
        client.put("/agent-tools/settings", json={"enabled": {"create_note": False}})
        resp = _post_tool(client, "create_note", {"title": "Blocked"})
        result = resp.json()["result"]
        assert result["status"] == "error"
        assert "disabled" in result["error"]
        assert db_session.query(AgentAction).count() == 0
        # Disabled at confirm time too — a pending created earlier must not run.
        client.put("/agent-tools/settings", json={"enabled": {"create_note": True}})
        pending = _pending(client, "create_note", {"title": "Blocked2"})
        client.put("/agent-tools/settings", json={"enabled": {"create_note": False}})
        out = _confirm(client, pending["action_id"])
        assert out["results"][0]["status"] == "error"
        assert out["results"][0]["error"] == "tool_disabled"
        assert db_session.query(Note).filter(Note.title == "Blocked2").count() == 0

    def test_auto_confirm_executes_and_audits(self, client, db_session):
        client.put("/agent-tools/settings", json={"auto_confirm": ["create_note"]})
        resp = _post_tool(client, "create_note", {"title": "Auto note"})
        result = resp.json()["result"]
        assert result["status"] == "executed"
        assert result["auto_confirmed"] is True
        assert db_session.query(Note).filter(Note.title == "Auto note").count() == 1
        row = db_session.get(AgentAction, result["action_id"])
        assert row.status == AgentAction.STATUS_EXECUTED
        assert row.auto_confirmed is True

    def test_settings_endpoints(self, client, db_session):
        resp = client.get("/agent-tools")
        assert resp.status_code == 200
        tools = {t["name"]: t for t in resp.json()["tools"]}
        assert tools["create_note"]["kind"] == "write"
        assert tools["create_note"]["enabled"] is True

        resp = client.put("/agent-tools/settings", json={"enabled": {"nope_tool": False}})
        assert resp.status_code == 422

        resp = client.put("/agent-tools/settings", json={"enabled": {"gmail_send": False}})
        assert resp.status_code == 200
        assert resp.json()["enabled"]["gmail_send"] is False
        resp = client.get("/agent-tools")
        tools = {t["name"]: t for t in resp.json()["tools"]}
        assert tools["gmail_send"]["enabled"] is False

    def test_auto_confirm_rejects_read_tools(self, client, db_session):
        """Only write tools can be allowlisted for auto-confirm."""
        client.put("/agent-tools/settings", json={"auto_confirm": ["search_notes"]})
        resp = client.get("/agent-tools/settings")
        assert resp.json()["auto_confirm"] == []


class TestAuditTrail:
    def test_actions_listing(self, client, db_session):
        pending = _pending(client, "create_note", {"title": "Audited"})
        resp = client.get("/agent-tools/actions", params={"status": "pending"})
        assert resp.status_code == 200
        actions = resp.json()["actions"]
        assert any(a["id"] == pending["action_id"] and a["tool"] == "create_note" for a in actions)
        _confirm(client, pending["action_id"])
        resp = client.get("/agent-tools/actions", params={"status": "executed"})
        assert any(a["id"] == pending["action_id"] for a in resp.json()["actions"])

    def test_actions_status_filter_validated(self, client):
        resp = client.get("/agent-tools/actions", params={"status": "bogus"})
        assert resp.status_code == 422


class TestIntegrationFailClosed:
    def test_gmail_send_fails_closed_without_account(self, client, db_session):
        """No Gmail account → confirm resolves failed, nothing is sent."""
        pending = _pending(
            client,
            "gmail_send",
            {"to": "someone@example.com", "subject": "hi", "body": "hello"},
        )
        out = _confirm(client, pending["action_id"])
        result = out["results"][0]
        assert result["status"] == "error"
        row = db_session.get(AgentAction, pending["action_id"])
        assert row.status == AgentAction.STATUS_FAILED
        assert row.error

    def test_gmail_search_fails_closed_without_account(self, client, db_session):
        """Reads fail closed too — scope/auth missing → error payload, no 500."""
        resp = _post_tool(client, "gmail_search", {"query": "from:a@b.c"})
        assert resp.status_code == 200
        result = resp.json()["result"]
        assert result["status"] == "error"

    def test_github_create_issue_fails_closed_unconfigured(self, client, db_session):
        pending = _pending(
            client,
            "github_create_issue",
            {"repo": "owner/repo", "title": "agent issue"},
        )
        out = _confirm(client, pending["action_id"])
        assert out["results"][0]["status"] == "error"
        row = db_session.get(AgentAction, pending["action_id"])
        assert row.status == AgentAction.STATUS_FAILED


class TestAgentChatPassthrough:
    def test_disabled_when_ai_unavailable(self, client, db_session, monkeypatch):
        async def _unavailable() -> bool:
            return False

        monkeypatch.setattr("routers.agent_tools.ai_module_available", _unavailable)
        resp = client.post(
            "/agent-tools/chat",
            json={"messages": [{"role": "user", "content": "hola"}], "session_id": None},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "disabled"
        assert data["pending_actions"] == []

    def test_upstream_failure_returns_unavailable(self, client, db_session, monkeypatch):
        async def _available() -> bool:
            return True

        import httpx

        class _BrokenClient:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def post(self, *args, **kwargs):
                raise httpx.ConnectError("down")

        monkeypatch.setattr("routers.agent_tools.ai_module_available", _available)
        monkeypatch.setattr("routers.agent_tools.http_client", lambda *a, **k: _BrokenClient())
        resp = client.post(
            "/agent-tools/chat",
            json={"messages": [{"role": "user", "content": "hola"}], "session_id": None},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "unavailable"
        assert data["session_id"] is not None

    def test_chat_forwards_user_id_to_agent_endpoint(self, client, db_session, monkeypatch):
        """The caller's user id must reach ai-service /agent so agent-memory
        recall stays per-user (#2551 contract)."""
        captured: dict[str, Any] = {}

        async def _available() -> bool:
            return True

        class _Resp:
            def raise_for_status(self) -> None:
                return None

            def json(self) -> dict[str, Any]:
                return {"status": "success", "response": "ok", "tool_calls": []}

        class _CapturingClient:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def post(self, url, *, json=None, headers=None):
                captured["url"] = url
                captured["body"] = json
                captured["headers"] = headers
                return _Resp()

        monkeypatch.setattr("routers.agent_tools.ai_module_available", _available)
        monkeypatch.setattr("routers.agent_tools.http_client", lambda *a, **k: _CapturingClient())
        resp = client.post(
            "/agent-tools/chat",
            json={"messages": [{"role": "user", "content": "hola"}]},
        )
        assert resp.status_code == 200
        assert captured["url"].endswith("/agent")
        # conftest overrides get_current_user → 1; the forward must carry it.
        assert captured["body"]["user_id"] == 1
        assert captured["body"]["messages"][0]["content"] == "hola"


class TestPendingCap:
    def test_oldest_pending_expire_when_queue_full(self, client, db_session, monkeypatch):
        """The confirmation queue is bounded — once full, oldest pending rows
        expire so a runaway agent turn cannot stack unbounded writes."""
        from services import agent_tools

        monkeypatch.setattr(agent_tools, "_MAX_PENDING_ACTIONS", 5)
        ids = [_pending(client, "create_note", {"title": f"cap-{i}", "content": "x"})["action_id"] for i in range(8)]
        pending = db_session.query(AgentAction).filter(AgentAction.status == AgentAction.STATUS_PENDING).all()
        assert len(pending) == 5
        expired = db_session.query(AgentAction).filter(AgentAction.status == AgentAction.STATUS_EXPIRED).all()
        assert {r.id for r in expired} == set(ids[:3])
        assert all(r.error == "pending action cap reached" for r in expired)
        # A capped-out action can no longer be confirmed.
        out = _confirm(client, ids[0])
        assert out["results"][0]["status"] == "already_resolved"
        assert out["results"][0]["resolved_as"] == "expired"

    def test_cap_keeps_newest_pending(self, client, db_session, monkeypatch):
        from services import agent_tools

        monkeypatch.setattr(agent_tools, "_MAX_PENDING_ACTIONS", 3)
        ids = [_pending(client, "create_note", {"title": f"keep-{i}", "content": "x"})["action_id"] for i in range(4)]
        pending_ids = {
            r.id for r in db_session.query(AgentAction).filter(AgentAction.status == AgentAction.STATUS_PENDING)
        }
        assert pending_ids == set(ids[1:])
