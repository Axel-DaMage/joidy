"""Endpoint tests for POST /agent and /providers tool capability (#2549).

AC coverage: a chat/agent endpoint executes a read tool end-to-end (mocked
provider + mocked api callback), tool calls are audited, and /providers
surfaces per-provider tool capability.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import cost_tracker
import main
import pytest
import tool_registry
from clients.base import ToolCall, ToolTurn
from config import settings
from fastapi.testclient import TestClient


@pytest.fixture
def agent_enabled(monkeypatch):
    """AI enabled, limiter neutralized, llm client scripted."""
    for key in (
        "gemini_api_key",
        "openai_api_key",
        "anthropic_api_key",
        "openrouter_api_key",
        "cohere_api_key",
    ):
        monkeypatch.setattr(settings, key, "")
    monkeypatch.setattr(settings, "gemini_api_key", "test-key")
    monkeypatch.setattr(settings, "internal_secret", "")
    monkeypatch.setattr(settings, "app_env", "development")
    monkeypatch.setattr(settings, "llm_model", "gemini:gemini-2.0-flash")
    monkeypatch.setattr(settings, "embedding_model", "gemini:models/text-embedding-004")

    limiter = SimpleNamespace(acquire=AsyncMock())
    monkeypatch.setattr(main, "get_limiter", lambda *a, **k: limiter)

    llm = SimpleNamespace(provider_name="fake-llm", tool_capability="native")
    monkeypatch.setattr(main, "get_llm_client", lambda: llm)
    return SimpleNamespace(llm=llm, limiter=limiter)


def _client() -> TestClient:
    return TestClient(main.app)


class TestAgentEndpoint:
    def test_disabled(self, monkeypatch):
        for key in (
            "gemini_api_key",
            "openai_api_key",
            "anthropic_api_key",
            "openrouter_api_key",
            "cohere_api_key",
        ):
            monkeypatch.setattr(settings, key, "")
        monkeypatch.setattr(settings, "ollama_base_url", "")
        monkeypatch.setattr(settings, "internal_secret", "")
        monkeypatch.setattr(settings, "app_env", "development")
        resp = _client().post("/agent", json={"messages": [{"role": "user", "content": "hi"}]})
        assert resp.status_code == 200
        assert resp.json()["status"] == "disabled"

    def test_agent_runs_read_tool_end_to_end(self, agent_enabled, monkeypatch):
        """AC: a registered read tool executes via the api callback and the
        answer + audit trail come back (#2549)."""
        agent_enabled.llm.chat_with_tools = AsyncMock(
            side_effect=[
                ToolTurn(text="", tool_calls=[ToolCall(id="c1", name="search_notes", arguments={"query": "metas"})]),
                ToolTurn(text="Tienes 1 nota sobre metas", tool_calls=[]),
            ]
        )
        executor = AsyncMock(return_value={"notes": [{"id": 3, "title": "Metas 2026"}]})
        monkeypatch.setattr(tool_registry, "execute_tool", executor)
        monkeypatch.setattr(cost_tracker, "record_usage", MagicMock())

        resp = _client().post("/agent", json={"messages": [{"role": "user", "content": "busca mis metas"}]})
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "success"
        assert body["response"] == "Tienes 1 nota sobre metas"
        assert body["terminated_by"] == "completed"
        assert body["iterations"] == 2
        assert body["tool_capability"] == "native"
        # The endpoint binds the request's user_id (default 1) so api-side
        # tool callbacks and staged actions stay owner-scoped (#2591, #2552).
        executor.assert_awaited_once_with("search_notes", {"query": "metas"}, user_id=1, client_origin=None)
        audit = body["tool_calls"]
        assert len(audit) == 1
        assert audit[0]["tool"] == "search_notes"
        assert audit[0]["status"] == "ok"
        assert "args_digest" in audit[0]
        assert "metas" not in audit[0]["args_digest"]

    def test_agent_forwards_client_origin_to_tool_callbacks(self, agent_enabled, monkeypatch):
        """#2742: the api's chat route forwards the browser origin so tools
        that build user-facing URLs (pairing QR) resolve the UI's base."""
        agent_enabled.llm.chat_with_tools = AsyncMock(
            side_effect=[
                ToolTurn(
                    text="",
                    tool_calls=[ToolCall(id="c1", name="mobile_pairing_status", arguments={})],
                ),
                ToolTurn(text="ok", tool_calls=[]),
            ]
        )
        executor = AsyncMock(return_value={"pairing_available": True, "pending": False})
        monkeypatch.setattr(tool_registry, "execute_tool", executor)
        monkeypatch.setattr(cost_tracker, "record_usage", MagicMock())

        resp = _client().post(
            "/agent",
            json={
                "messages": [{"role": "user", "content": "pair my phone"}],
                "client_origin": "http://192.168.1.10:3000",
            },
        )
        assert resp.status_code == 200
        executor.assert_awaited_once_with(
            "mobile_pairing_status", {}, user_id=1, client_origin="http://192.168.1.10:3000"
        )

    def test_agent_rejects_bad_last_role(self, agent_enabled):
        resp = _client().post("/agent", json={"messages": [{"role": "assistant", "content": "hi"}]})
        assert resp.status_code == 422

    def test_agent_degraded_on_max_iterations(self, agent_enabled, monkeypatch):
        call = ToolTurn(text="", tool_calls=[ToolCall(id="c", name="list_goals", arguments={})])
        agent_enabled.llm.chat_with_tools = AsyncMock(return_value=call)
        monkeypatch.setattr(tool_registry, "execute_tool", AsyncMock(return_value={"goals": []}))
        monkeypatch.setattr(cost_tracker, "record_usage", MagicMock())
        monkeypatch.setattr(settings, "agent_max_iterations", 2)

        resp = _client().post("/agent", json={"messages": [{"role": "user", "content": "loop"}]})
        body = resp.json()
        assert resp.status_code == 200
        assert body["terminated_by"] == "max_iterations"
        assert body["status"] == "degraded"
        assert body["iterations"] == 2

    def test_providers_surfaces_tool_capability(self, agent_enabled, monkeypatch):
        """AC: /providers reports per-provider tool capability (#2549)."""
        monkeypatch.setattr(settings, "internal_secret", "s3cr3t")
        resp = _client().get("/providers", headers={"X-Internal-Secret": "s3cr3t"})
        assert resp.status_code == 200
        tools = resp.json()["tools"]
        assert tools["capabilities"]["gemini"] == "native"
        assert tools["capabilities"]["cohere"] == "json_mode"
        assert tools["capabilities"]["ollama"] == "json_mode"
        assert tools["active_capability"] == "native"
