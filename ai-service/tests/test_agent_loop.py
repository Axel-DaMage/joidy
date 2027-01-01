"""Tests for the bounded agent loop (#2549): termination, caps, audit, guards."""

import asyncio
import unittest
from unittest.mock import AsyncMock

import agent_loop
import tool_registry
from clients.base import ToolCall, ToolTurn
from config import settings


class FakeClient:
    """Scripted LLM client: replays ToolTurns, records the transcripts it saw."""

    def __init__(self, turns, provider="fake", capability="native"):
        self.provider_name = provider
        self.tool_capability = capability
        self._turns = list(turns)
        self.transcripts: list[list[dict]] = []

    async def chat_with_tools(self, messages, tools, **kwargs):
        self.transcripts.append([dict(m) for m in messages])
        if not self._turns:
            return ToolTurn(text="(no more turns)", tool_calls=[])
        item = self._turns.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def _loop_kwargs(**over):
    kw = {
        "executor": AsyncMock(return_value={"ok": True}),
        "record": lambda *a, **k: None,
        "max_iterations": 8,
        "timeout_seconds": 30.0,
    }
    kw.update(over)
    return kw


class TestAgentLoop(unittest.IsolatedAsyncioTestCase):
    async def test_completes_without_tool_calls(self):
        client = FakeClient([ToolTurn(text="final answer", tool_calls=[])])
        result = await agent_loop.run_agent_loop(client, [{"role": "user", "content": "hi"}], **_loop_kwargs())
        self.assertEqual(result.terminated_by, "completed")
        self.assertEqual(result.response, "final answer")
        self.assertEqual(result.iterations, 1)
        self.assertEqual(result.tool_calls, [])
        self.assertEqual(result.tool_capability, "native")

    async def test_tool_call_end_to_end(self):
        """A registered tool is dispatched, its result fed back, then the
        model answers — the read-tool round trip (#2549 AC)."""
        client = FakeClient(
            [
                ToolTurn(text="", tool_calls=[ToolCall(id="c1", name="search_notes", arguments={"query": "metas"})]),
                ToolTurn(text="found them", tool_calls=[]),
            ]
        )
        executor = AsyncMock(return_value={"notes": [{"id": 1, "title": "Metas"}]})
        result = await agent_loop.run_agent_loop(
            client, [{"role": "user", "content": "hi"}], **_loop_kwargs(executor=executor)
        )

        executor.assert_awaited_once_with("search_notes", {"query": "metas"})
        self.assertEqual(result.terminated_by, "completed")
        self.assertEqual(result.response, "found them")
        self.assertEqual(len(result.tool_calls), 1)
        entry = result.tool_calls[0]
        self.assertEqual(entry["tool"], "search_notes")
        self.assertEqual(entry["status"], "ok")
        self.assertEqual(len(entry["args_digest"]), 16)

        # The second provider turn must see the tool result in the transcript.
        second = client.transcripts[1]
        tool_msgs = [m for m in second if m["role"] == "tool"]
        self.assertEqual(len(tool_msgs), 1)
        self.assertEqual(tool_msgs[0]["tool_call_id"], "c1")
        self.assertIn("Metas", tool_msgs[0]["content"])
        # And the assistant turn carries the structured call for replay.
        assistant = [m for m in second if m["role"] == "assistant"]
        self.assertTrue(assistant[-1]["tool_calls"])

    async def test_max_iterations_hard_cap(self):
        """A model that never stops calling tools is capped."""
        calls = [ToolCall(id=f"c{i}", name="list_goals", arguments={}) for i in range(20)]
        client = FakeClient([ToolTurn(text="", tool_calls=[c]) for c in calls])
        result = await agent_loop.run_agent_loop(
            client, [{"role": "user", "content": "hi"}], **_loop_kwargs(max_iterations=3)
        )
        self.assertEqual(result.terminated_by, "max_iterations")
        self.assertEqual(result.iterations, 3)
        self.assertEqual(len(result.tool_calls), 3)

    async def test_iteration_cap_cannot_exceed_settings(self):
        """A caller-supplied cap above the configured ceiling is clamped."""
        calls = [ToolCall(id="c", name="list_goals", arguments={})]
        client = FakeClient([ToolTurn(text="", tool_calls=list(calls)) for _ in range(30)])
        result = await agent_loop.run_agent_loop(
            client, [{"role": "user", "content": "hi"}], **_loop_kwargs(max_iterations=999)
        )
        self.assertLessEqual(result.iterations, settings.agent_max_iterations)
        self.assertEqual(result.terminated_by, "max_iterations")

    async def test_timeout_terminates(self):
        class SlowClient(FakeClient):
            async def chat_with_tools(self, messages, tools, **kwargs):
                await asyncio.sleep(60)
                return ToolTurn(text="late", tool_calls=[])

        result = await agent_loop.run_agent_loop(
            SlowClient([]), [{"role": "user", "content": "hi"}], **_loop_kwargs(timeout_seconds=0.05)
        )
        self.assertEqual(result.terminated_by, "timeout")

    async def test_unknown_tool_fed_back_as_error(self):
        client = FakeClient(
            [
                ToolTurn(text="", tool_calls=[ToolCall(id="c1", name="drop_table", arguments={})]),
                ToolTurn(text="sorry", tool_calls=[]),
            ]
        )
        executor = AsyncMock()
        result = await agent_loop.run_agent_loop(
            client, [{"role": "user", "content": "hi"}], **_loop_kwargs(executor=executor)
        )
        executor.assert_not_awaited()
        self.assertEqual(result.tool_calls[0]["status"], "unknown_tool")
        tool_msgs = [m for m in client.transcripts[1] if m["role"] == "tool"]
        self.assertIn("unknown tool", tool_msgs[0]["content"])

    async def test_schema_error_rejected_before_executor(self):
        """Invalid args never reach the executor (#2549 AC: schema-validated)."""
        client = FakeClient(
            [
                ToolTurn(text="", tool_calls=[ToolCall(id="c1", name="search_notes", arguments={"limit": "many"})]),
                ToolTurn(text="fixed", tool_calls=[]),
            ]
        )
        executor = AsyncMock()
        result = await agent_loop.run_agent_loop(
            client, [{"role": "user", "content": "hi"}], **_loop_kwargs(executor=executor)
        )
        executor.assert_not_awaited()
        self.assertEqual(result.tool_calls[0]["status"], "schema_error")
        self.assertEqual(result.terminated_by, "completed")

    async def test_executor_error_fed_back(self):
        client = FakeClient(
            [
                ToolTurn(text="", tool_calls=[ToolCall(id="c1", name="get_note", arguments={"note_id": 5})]),
                ToolTurn(text="no note", tool_calls=[]),
            ]
        )
        executor = AsyncMock(side_effect=tool_registry.ToolExecutionError("api tool endpoint failed (HTTP 500)"))
        result = await agent_loop.run_agent_loop(
            client, [{"role": "user", "content": "hi"}], **_loop_kwargs(executor=executor)
        )
        self.assertEqual(result.tool_calls[0]["status"], "executor_error")
        self.assertEqual(result.terminated_by, "completed")

    async def test_per_turn_fan_out_cap(self):
        """More tool calls than the per-turn cap get refused but audited."""
        calls = [ToolCall(id=f"c{i}", name="list_goals", arguments={}) for i in range(6)]
        client = FakeClient(
            [
                ToolTurn(text="", tool_calls=calls),
                ToolTurn(text="done", tool_calls=[]),
            ]
        )
        executor = AsyncMock(return_value={"goals": []})
        result = await agent_loop.run_agent_loop(
            client, [{"role": "user", "content": "hi"}], **_loop_kwargs(executor=executor)
        )
        self.assertEqual(result.terminated_by, "completed")
        executed = executor.await_count
        self.assertEqual(executed, settings.agent_max_tool_calls_per_turn)
        statuses = [e["status"] for e in result.tool_calls]
        self.assertEqual(statuses.count("ok"), settings.agent_max_tool_calls_per_turn)
        self.assertEqual(statuses.count("skipped_cap"), len(calls) - settings.agent_max_tool_calls_per_turn)

    async def test_usage_recorded_per_provider_turn(self):
        records = []
        client = FakeClient(
            [
                ToolTurn(text="", tool_calls=[ToolCall(id="c1", name="list_goals", arguments={})]),
                ToolTurn(text="done", tool_calls=[]),
            ]
        )
        await agent_loop.run_agent_loop(
            client,
            [{"role": "user", "content": "hi"}],
            **_loop_kwargs(record=lambda *a: records.append(a)),
        )
        self.assertEqual(len(records), 2)
        for rec in records:
            self.assertEqual(rec[0], "agent")

    async def test_audit_never_contains_raw_arguments(self):
        secret_query = "my-super-private-query-12345"
        client = FakeClient(
            [
                ToolTurn(
                    text="",
                    tool_calls=[ToolCall(id="c1", name="search_notes", arguments={"query": secret_query})],
                ),
                ToolTurn(text="ok", tool_calls=[]),
            ]
        )
        result = await agent_loop.run_agent_loop(client, [{"role": "user", "content": "hi"}], **_loop_kwargs())
        audit_blob = str(result.tool_calls)
        self.assertNotIn(secret_query, audit_blob)
        self.assertIn("args_digest", audit_blob)

    async def test_tool_result_truncated(self):
        """Oversized tool results are capped before entering the transcript."""
        big = {"data": "x" * (settings.agent_tool_result_max_chars * 2)}
        client = FakeClient(
            [
                ToolTurn(text="", tool_calls=[ToolCall(id="c1", name="list_goals", arguments={})]),
                ToolTurn(text="done", tool_calls=[]),
            ]
        )
        executor = AsyncMock(return_value=big)
        await agent_loop.run_agent_loop(client, [{"role": "user", "content": "hi"}], **_loop_kwargs(executor=executor))
        tool_msgs = [m for m in client.transcripts[1] if m["role"] == "tool"]
        self.assertIn("[truncated]", tool_msgs[0]["content"])
        self.assertLess(len(tool_msgs[0]["content"]), settings.agent_tool_result_max_chars + 50)


class TestFallbackChainTools(unittest.IsolatedAsyncioTestCase):
    """FallbackLLMClient delegates chat_with_tools through the chain (#2549)."""

    async def test_fallback_serves_tool_turn(self):
        from clients.fallback import FallbackLLMClient

        down = FakeClient([RuntimeError("boom")], provider="down")
        up = FakeClient([ToolTurn(text="via fallback", tool_calls=[])], provider="up")
        wrapper = FallbackLLMClient(primary=down, fallbacks=[up])
        turn = await wrapper.chat_with_tools([{"role": "user", "content": "hi"}], [])
        self.assertEqual(turn.text, "via fallback")
        self.assertEqual(wrapper.provider_name, "up")

    async def test_tool_capability_reports_active(self):
        from clients.fallback import FallbackLLMClient

        wrapper = FallbackLLMClient(
            primary=FakeClient([], provider="p", capability="native"),
            fallbacks=[FakeClient([], provider="f", capability="json_mode")],
        )
        self.assertEqual(wrapper.tool_capability, "native")
