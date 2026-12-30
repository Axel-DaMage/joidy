"""Agent loop (#2549): iterate model turns until it stops calling tools.

The loop lives in ai-service so the api stays thin. Each iteration asks the
provider for a ``ToolTurn``; tool calls are schema-validated, executed through
the tool registry (which only ever calls back into the api), audited, and fed
back into the transcript as ``role="tool"`` messages.

Hard safety rails:

- ``max_iterations`` — absolute cap on provider turns, never user-overridable
  past the configured ceiling.
- ``timeout_seconds`` — wall-clock deadline covering provider calls *and*
  tool executions; provider calls are wrapped in ``asyncio.wait_for`` with
  the remaining budget so a hung provider cannot stall the request.
- ``max_tool_calls_per_turn`` — bounds per-turn fan-out.
- Every tool call is schema-validated before it can reach the api, and every
  outcome lands in the audit trail (tool name, args *digest*, status — never
  raw arguments).
"""

import asyncio
import json
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

import tool_registry
from clients.base import BaseLLMClient
from config import settings
from tool_schema import validate_value

logger = logging.getLogger(__name__)

# Callable signature matching cost_tracker.record_usage — injected so tests
# can capture usage without a database.
UsageRecorder = Callable[..., None]
ToolExecutor = Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]]


@dataclass
class AgentResult:
    """Outcome of a bounded agent run."""

    response: str
    provider: str
    tool_capability: str
    iterations: int
    terminated_by: str  # "completed" | "max_iterations" | "timeout" | "error"
    tool_calls: list[dict[str, Any]] = field(default_factory=list)


def _estimate_tokens(text: str) -> int:
    """Rough token estimate (~4 chars/token), same heuristic as main.py."""
    return max(1, len(text) // 4)


def _audit_entry(iteration: int, call_name: str, digest: str, status: str, duration_ms: int) -> dict[str, Any]:
    return {
        "iteration": iteration,
        "tool": call_name,
        "args_digest": digest,
        "status": status,
        "duration_ms": duration_ms,
    }


def _truncate_result(payload: dict[str, Any]) -> str:
    """Serialize a tool result for the transcript, capped in size.

    A tool returning an oversized payload must not blow up the model's context
    window (or the provider's bill) — cap to the configured character budget.
    """
    text = json.dumps(payload, ensure_ascii=False, default=str)
    limit = max(200, settings.agent_tool_result_max_chars)
    if len(text) > limit:
        text = text[:limit] + "…[truncated]"
    return text


async def _run_one_tool(
    name: str,
    arguments: dict[str, Any],
    executor: ToolExecutor,
) -> tuple[str, dict[str, Any]]:
    """Validate + execute a single tool call; returns (status, result_payload).

    Never raises — every failure mode becomes a result payload fed back to
    the model so it can recover (fix args, pick another tool) instead of
    crashing the loop.
    """
    spec = tool_registry.get_tool(name)
    if spec is None:
        return "unknown_tool", {"error": f"unknown tool '{name}'"}

    errors = validate_value(spec.parameters, arguments)
    if errors:
        return "schema_error", {"error": "argument validation failed", "details": errors[:5]}

    try:
        result = await asyncio.wait_for(executor(name, arguments), timeout=settings.agent_tool_timeout_seconds)
        return "ok", result
    except TimeoutError:
        return "timeout", {"error": "tool execution timed out"}
    except tool_registry.ToolExecutionError as exc:
        # Executor messages are sanitized already (status codes/classes only).
        return "executor_error", {"error": str(exc)}
    except Exception:
        # Defensive: log details server-side, feed the model a generic error —
        # arbitrary exception text could leak internals into the transcript.
        logger.exception("[agent] tool '%s' raised unexpectedly", name)
        return "executor_error", {"error": "tool execution failed"}


async def run_agent_loop(
    client: BaseLLMClient,
    messages: list[dict[str, Any]],
    *,
    system_prompt: str | None = None,
    tools: list[dict[str, Any]] | None = None,
    executor: ToolExecutor | None = None,
    record: UsageRecorder | None = None,
    max_iterations: int | None = None,
    timeout_seconds: float | None = None,
    temperature: float = 0.2,
    max_tokens: int = 1024,
) -> AgentResult:
    """Run the bounded tool-calling loop (#2549).

    ``messages`` is the normalized transcript (user/assistant/tool dicts); the
    last message should be the current user turn. ``record`` receives
    ``(operation, input_tokens, output_tokens)`` per provider turn — the
    endpoint wires it to ``cost_tracker.record_usage`` off the event loop.
    """
    if executor is None:
        executor = tool_registry.execute_tool
    if record is None:
        from cost_tracker import record_usage

        record = record_usage
    if tools is None:
        tools = tool_registry.list_tool_specs()

    iteration_cap = min(max_iterations or settings.agent_max_iterations, settings.agent_max_iterations)
    deadline = time.monotonic() + (timeout_seconds if timeout_seconds is not None else settings.agent_timeout_seconds)
    per_turn_cap = max(1, settings.agent_max_tool_calls_per_turn)

    transcript: list[dict[str, Any]] = list(messages)
    audit: list[dict[str, Any]] = []
    terminated_by = "max_iterations"
    iterations_run = 0
    final_text = ""

    for iteration in range(1, iteration_cap + 1):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            terminated_by = "timeout"
            break
        iterations_run = iteration
        try:
            turn = await asyncio.wait_for(
                client.chat_with_tools(
                    transcript,
                    tools,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    system_prompt=system_prompt,
                ),
                timeout=remaining,
            )
        except TimeoutError:
            logger.warning("[agent] provider turn timed out at iteration %d", iteration)
            terminated_by = "timeout"
            break

        # Token/cost accounting per provider turn (#2549). record_usage opens
        # a fresh psycopg2 connection — keep it off the event loop (#1533).
        transcript_json = json.dumps(transcript, ensure_ascii=False, default=str)
        await asyncio.to_thread(
            record,
            "agent",
            _estimate_tokens(transcript_json),
            _estimate_tokens(turn.text),
        )

        calls = list(turn.tool_calls)
        if not calls:
            terminated_by = "completed"
            final_text = turn.text.strip()
            break
        final_text = turn.text  # may serve as the fallback answer if the cap hits

        # Record the assistant turn before dispatching — providers require the
        # tool_use/function_call turn in the transcript before its results.
        transcript.append(
            {
                "role": "assistant",
                "content": turn.text,
                "tool_calls": [{"id": c.id, "name": c.name, "arguments": c.arguments} for c in calls],
            }
        )

        for index, call in enumerate(calls):
            digest = tool_registry.args_digest(call.arguments)
            if index >= per_turn_cap:
                # Fan-out cap: surplus calls are refused but still audited and
                # answered so the model sees a closed turn, not a silent drop.
                status, result = "skipped_cap", {"error": "too many tool calls in one turn"}
                duration_ms = 0
            else:
                started = time.monotonic()
                status, result = await _run_one_tool(call.name, call.arguments, executor)
                duration_ms = int((time.monotonic() - started) * 1000)
            audit.append(_audit_entry(iteration, call.name, digest, status, duration_ms))
            logger.info(
                "[agent] tool_call iteration=%d tool=%s args_digest=%s status=%s duration_ms=%d",
                iteration,
                call.name,
                digest,
                status,
                duration_ms,
            )
            transcript.append(
                {
                    "role": "tool",
                    "tool_call_id": call.id,
                    "name": call.name,
                    "content": _truncate_result(result),
                }
            )

    else:
        # Loop exhausted the iteration cap without the model finishing.
        terminated_by = "max_iterations"

    return AgentResult(
        response=final_text,
        provider=client.provider_name,
        tool_capability=client.tool_capability,
        iterations=iterations_run,
        terminated_by=terminated_by,
        tool_calls=audit,
    )
