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

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from database import get_db
from fastapi.testclient import TestClient
from main import app
from models.agent_action import AgentAction
from models.calendar_task import CalendarTask
from models.goal import Goal, GoalState
from models.note import Note
from models.personal_streaks import PersonalStreak, StreakCheckIn
from services.auth_service import get_current_user, get_current_user_or_internal
from sqlalchemy.orm import Session


@contextmanager
def as_user(db_session: Session, user_id: int) -> Iterator[TestClient]:
    """Yield a TestClient authenticated as ``user_id`` sharing the test's
    SAVEPOINT session (mirrors test_focus.py's TestAuthIsolation)."""

    def override_db():
        yield db_session

    def override_user():
        return user_id

    original = dict(app.dependency_overrides)
    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_current_user] = override_user
    app.dependency_overrides[get_current_user_or_internal] = override_user
    try:
        with TestClient(app, client=("127.0.0.1", 50000)) as other:
            yield other
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(original)


def _post_tool(client, name: str, args: dict[str, Any], user_id: int | None = None):
    body: dict[str, Any] = {"arguments": args}
    if user_id is not None:
        # The internal caller asserts the user — model args never carry it.
        body["user_id"] = user_id
    return client.post(f"/internal/agent-tools/{name}", json=body)


def _pending(client, name: str, args: dict[str, Any], user_id: int | None = None) -> dict[str, Any]:
    """Drive a write tool to its pending-confirmation payload."""
    resp = _post_tool(client, name, args, user_id=user_id)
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


class TestUserIsolation:
    """Owner scoping on agent_actions (#2552): staged writes are per-user —
    a foreign account cannot see, confirm or reject another's actions."""

    def test_internal_user_id_defaults_to_owner(self, client, db_session):
        """No user_id in the internal body → bootstrap owner (backward compat);
        an asserted user_id lands on the row."""
        first = _pending(client, "create_note", {"title": "Default owner"})
        row = db_session.get(AgentAction, first["action_id"])
        assert row.user_id == 1

        second = _pending(client, "create_note", {"title": "Other owner"}, user_id=2)
        row2 = db_session.get(AgentAction, second["action_id"])
        assert row2.user_id == 2

    def test_actions_listing_scoped_to_owner(self, client, db_session):
        mine = _pending(client, "create_note", {"title": "Mine"})
        theirs = _pending(client, "create_note", {"title": "Theirs"}, user_id=2)

        resp = client.get("/agent-tools/actions", params={"status": "pending"})
        ids = {a["id"] for a in resp.json()["actions"]}
        assert mine["action_id"] in ids
        assert theirs["action_id"] not in ids

        with as_user(db_session, 2) as other:
            resp = other.get("/agent-tools/actions", params={"status": "pending"})
            ids = {a["id"] for a in resp.json()["actions"]}
            assert theirs["action_id"] in ids
            assert mine["action_id"] not in ids

    def test_confirm_foreign_action_reports_not_found(self, client, db_session):
        """User 1 cannot confirm a pending action staged under user 2."""
        theirs = _pending(client, "create_note", {"title": "Foreign"}, user_id=2)
        out = _confirm(client, theirs["action_id"])
        assert out["results"][0]["status"] == "error"
        assert out["results"][0]["error"] == "not_found"
        # The row stays pending and nothing was written.
        row = db_session.get(AgentAction, theirs["action_id"])
        assert row.status == AgentAction.STATUS_PENDING
        assert db_session.query(Note).filter(Note.title == "Foreign").count() == 0

        # The owner can still confirm it.
        with as_user(db_session, 2) as other:
            resp = other.post("/agent-tools/actions/confirm", json={"ids": [theirs["action_id"]]})
            assert resp.status_code == 200
            assert resp.json()["results"][0]["status"] == "executed"
        assert db_session.query(Note).filter(Note.title == "Foreign").count() == 1

    def test_reject_foreign_action_404(self, client, db_session):
        theirs = _pending(client, "create_note", {"title": "Hands off"}, user_id=2)
        resp = client.post(f"/agent-tools/actions/{theirs['action_id']}/reject")
        assert resp.status_code == 404
        row = db_session.get(AgentAction, theirs["action_id"])
        assert row.status == AgentAction.STATUS_PENDING

        with as_user(db_session, 2) as other:
            resp = other.post(f"/agent-tools/actions/{theirs['action_id']}/reject")
            assert resp.status_code == 200
            assert resp.json()["action"]["status"] == "rejected"

    def test_pending_dedupe_is_per_user(self, client, db_session):
        """Identical calls from different accounts stage separate rows."""
        mine = _pending(client, "create_note", {"title": "Dup", "content": "x"})
        theirs = _pending(client, "create_note", {"title": "Dup", "content": "x"}, user_id=2)
        assert mine["action_id"] != theirs["action_id"]
        # Same user dedupes onto the same row as before.
        again = _pending(client, "create_note", {"title": "Dup", "content": "x"})
        assert again["action_id"] == mine["action_id"]
        assert db_session.query(AgentAction).filter(AgentAction.status == "pending").count() == 2

    def test_pending_cap_is_per_user(self, client, db_session, monkeypatch):
        """A full queue on one account never evicts another's pending rows."""
        from services import agent_tools

        monkeypatch.setattr(agent_tools, "_MAX_PENDING_ACTIONS", 3)
        theirs = _pending(client, "create_note", {"title": "u2"}, user_id=2)
        ids = [_pending(client, "create_note", {"title": f"u1-{i}", "content": "x"})["action_id"] for i in range(4)]
        # User 1 capped at 3, oldest evicted; user 2's row untouched.
        mine_pending = db_session.query(AgentAction).filter(
            AgentAction.user_id == 1, AgentAction.status == AgentAction.STATUS_PENDING
        )
        assert {r.id for r in mine_pending} == set(ids[1:])
        row2 = db_session.get(AgentAction, theirs["action_id"])
        assert row2.status == AgentAction.STATUS_PENDING


class TestEndpointAuth:
    """Every user-facing agent-tools endpoint requires authentication (#2552)."""

    def test_unauthenticated_requests_401(self, client_no_auth):
        assert client_no_auth.get("/agent-tools").status_code == 401
        assert client_no_auth.get("/agent-tools/settings").status_code == 401
        assert client_no_auth.put("/agent-tools/settings", json={"enabled": {}}).status_code == 401
        assert client_no_auth.get("/agent-tools/actions").status_code == 401
        assert client_no_auth.post("/agent-tools/actions/confirm", json={"ids": [1]}).status_code == 401
        assert client_no_auth.post("/agent-tools/actions/1/reject").status_code == 401


class TestExecutorUserPropagation:
    """Integration executors act on the caller's user, never a hardcoded 1
    (#2552)."""

    def test_gmail_search_passes_caller_user(self, client, db_session, monkeypatch):
        from services import agent_tools

        captured: dict[str, Any] = {}

        async def fake_list(**kwargs):
            captured.update(kwargs)
            return {"messages": [], "count": 0}

        monkeypatch.setattr("routers.integrations.gmail.list_gmail_messages", fake_list)
        result = agent_tools.execute_tool(db_session, "gmail_search", {"query": "x"}, user_id=7)
        assert captured["user"] == 7
        assert result == {"messages": [], "count": 0}

    def test_gcal_list_events_passes_caller_user(self, client, db_session, monkeypatch):
        from services import agent_tools

        captured: dict[str, Any] = {}

        def fake_cached(db, **kwargs):
            captured.update(kwargs)
            return []

        monkeypatch.setattr("services.google_calendar_service.get_cached_events", fake_cached)
        result = agent_tools.execute_tool(db_session, "gcal_list_events", {}, user_id=7)
        assert captured["user_id"] == 7
        assert result == {"events": [], "count": 0}

    def test_gmail_send_uses_staged_action_owner(self, client, db_session, monkeypatch):
        """Confirm executes the write as the action's owner, not the
        confirming actor's id."""
        captured: dict[str, Any] = {}

        async def fake_send(*args, **kwargs):
            captured.update(kwargs)
            return {"id": "m1"}

        monkeypatch.setattr("routers.integrations.gmail.send_gmail_message", fake_send)
        theirs = _pending(client, "gmail_send", {"to": "a@b.c", "body": "hi"}, user_id=2)
        with as_user(db_session, 2) as other:
            resp = other.post("/agent-tools/actions/confirm", json={"ids": [theirs["action_id"]]})
            assert resp.status_code == 200
            assert resp.json()["results"][0]["status"] == "executed"
        assert captured["user"] == 2
