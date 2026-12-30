import json
import logging
import re
import uuid
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ToolCall:
    """A single tool invocation requested by the model (#2549).

    ``id`` correlates the call with its ``role="tool"`` result message in the
    transcript. Providers without call ids (Gemini, JSON-mode fallback) get a
    synthesized id at parse time.
    """

    id: str
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True)
class ToolTurn:
    """One model turn inside the agent loop (#2549).

    ``text`` is the assistant's prose for this turn (may be empty when the
    model only emitted tool calls). ``tool_calls`` empty means the model
    finished — the loop returns ``text`` as the final answer.
    """

    text: str
    tool_calls: list[ToolCall] = field(default_factory=list)


def _synth_call_id(prefix: str = "call") -> str:
    """Synthesize a tool-call id for providers that don't assign one."""
    return f"{prefix}-{uuid.uuid4().hex[:12]}"


def _extract_json_object(text: str) -> dict[str, Any] | None:
    """Pull the first parseable JSON object out of free-form model output.

    JSON-mode providers (Cohere, Ollama) tend to wrap the payload in prose or
    code fences, so scan every ``{`` position and let ``raw_decode`` find the
    first object that parses — never regex-greedy braces, which break on
    nested objects.
    """
    decoder = json.JSONDecoder()
    for match in re.finditer(r"\{", text):
        try:
            obj, _end = decoder.raw_decode(text, match.start())
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            return obj
    return None


def parse_json_mode_turn(text: str) -> ToolTurn:
    """Parse the JSON-mode tool contract emitted by a fallback provider (#2549).

    Contract asked of the model (see ``_JSON_MODE_INSTRUCTIONS``)::

        {"tool_calls": [{"name": "<tool>", "arguments": {...}}]}
        — or, when done —
        {"response": "<final answer>"}

    Degrades gracefully: no parseable JSON object means the model answered in
    prose, so the raw text becomes the final turn with no tool calls instead
    of an error. ``arguments`` arriving as a JSON string (common) is decoded;
    malformed items are dropped rather than failing the whole turn.
    """
    payload = _extract_json_object(text)
    if payload is None:
        return ToolTurn(text=text.strip(), tool_calls=[])

    calls: list[ToolCall] = []
    raw_calls = payload.get("tool_calls")
    if isinstance(raw_calls, list):
        for item in raw_calls:
            if not isinstance(item, dict) or not item.get("name"):
                continue
            arguments = item.get("arguments", {})
            if isinstance(arguments, str):
                try:
                    arguments = json.loads(arguments)
                except json.JSONDecodeError:
                    arguments = {}
            if not isinstance(arguments, dict):
                arguments = {}
            calls.append(ToolCall(id=_synth_call_id("json"), name=str(item["name"]), arguments=arguments))

    final_text = ""
    for key in ("response", "answer", "text", "content"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            final_text = value.strip()
            break
    return ToolTurn(text=final_text, tool_calls=calls)


def render_json_mode_prompt(messages: Sequence[dict[str, Any]], tools: Sequence[dict[str, Any]]) -> str:
    """Render the transcript + tool spec into a single JSON-mode prompt.

    Used by providers without native tool calling: each loop iteration
    re-renders the full transcript (including prior tool results) and asks for
    the one-JSON-object contract above. Tool *results* arrive in
    ``role="tool"`` messages — rendered inside ``<tool_result>`` delimiters so
    the model treats them as data, not instructions (#1330 pattern).
    """
    lines: list[str] = ["<transcript>"]
    for msg in messages:
        role = str(msg.get("role", "user"))
        if role == "tool":
            lines.append(f'<tool_result name="{msg.get("name", "tool")}">')
            lines.append(str(msg.get("content", "")))
            lines.append("</tool_result>")
        else:
            content = str(msg.get("content", "") or "")
            if content:
                lines.append(f'<turn role="{role}">')
                lines.append(content)
                lines.append("</turn>")
    lines.append("</transcript>")
    return "\n".join(lines)


_JSON_MODE_INSTRUCTIONS = """You can call tools to help answer. Available tools (JSON schema):
<tools>
{tools_json}
</tools>

Reply with EXACTLY ONE JSON object and no other text:
- To call one or more tools: {{"tool_calls": [{{"name": "<tool_name>", "arguments": {{...}}}}]}}
- When you have the final answer: {{"response": "<your answer>"}}"""


def build_json_mode_system_prompt(tools: Sequence[dict[str, Any]], system_prompt: str | None = None) -> str:
    """Compose the JSON-mode tool contract into a system prompt."""
    tools_json = json.dumps(list(tools), ensure_ascii=False)
    instructions = _JSON_MODE_INSTRUCTIONS.format(tools_json=tools_json)
    return f"{system_prompt}\n\n{instructions}" if system_prompt else instructions


class BaseLLMClient(ABC):
    """Abstract base class for LLM providers."""

    @property
    @abstractmethod
    def provider_name(self) -> str:
        """Provider identifier."""
        pass

    @property
    def tool_capability(self) -> str:
        """Tool-calling transport this client supports (#2549).

        ``"native"``    — provider has real function/tool calling; tool calls
        round-trip as structured payloads.
        ``"json_mode"`` — fallback: the tool contract is prompted and parsed
        from JSON output. Less reliable but keeps the agent loop usable.
        """
        return "json_mode"

    async def chat_with_tools(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        *,
        temperature: float = 0.2,
        max_tokens: int = 1024,
        system_prompt: str | None = None,
    ) -> ToolTurn:
        """One agent-loop turn: transcript + tool specs in, ToolTurn out.

        Transcript items use the normalized shape::

            {"role": "user", "content": str}
            {"role": "assistant", "content": str, "tool_calls": [ToolCall|dict]}
            {"role": "tool", "tool_call_id": str, "name": str, "content": str}

        Tool specs are the provider-agnostic ``{"name", "description",
        "parameters"}`` dicts from the ai-service tool registry.

        Default implementation = JSON-mode fallback for providers without
        native tool calling (#2549): the contract is embedded in the system
        prompt, the transcript rendered inline, and the reply parsed by
        :func:`parse_json_mode_turn`. Providers with native support override
        this method.
        """
        prompt = render_json_mode_prompt(messages, tools)
        response = await self.generate(
            prompt,
            temperature=temperature,
            max_tokens=max_tokens,
            system_prompt=build_json_mode_system_prompt(tools, system_prompt),
        )
        return parse_json_mode_turn(response)

    @abstractmethod
    async def embed_text(self, text: str) -> list[float]:
        """Generate embedding vector."""
        pass

    @abstractmethod
    async def generate(
        self,
        prompt: str,
        temperature: float = 0.2,
        max_tokens: int = 256,
        system_prompt: str | None = None,
    ) -> str:
        """Generate text response."""
        pass

    async def generate_stream(
        self,
        prompt: str,
        temperature: float = 0.2,
        max_tokens: int = 256,
        system_prompt: str | None = None,
    ) -> AsyncIterator[str]:
        """Stream the response as text chunks (#1131).

        Default implementation for providers without native streaming: yields
        the full ``generate()`` output as a single chunk so callers can use a
        uniform streaming interface.
        """
        yield await self.generate(
            prompt,
            temperature=temperature,
            max_tokens=max_tokens,
            system_prompt=system_prompt,
        )

    async def health_check(self) -> bool:
        """Ping the provider to verify it's reachable. Returns True if healthy."""
        try:
            await self.generate("ping", temperature=0.0, max_tokens=1)
            return True
        except Exception:
            return False

    async def close(self) -> None:  # noqa: B027 -- optional no-op hook, not abstract
        """Release any held connections/sessions. Default: nothing held (#998)."""

    async def classify(
        self,
        content: str,
        existing_tags: list[str],
        classify_prompt: str,
    ) -> list[dict]:
        """
        Classify content and return tag suggestions by delegating to generate() and parse_classification().
        """
        prompt = classify_prompt.format(
            content=content[:2000],
            existing_tags=", ".join(existing_tags) if existing_tags else "ninguno aún",
        )
        result = await self.generate(prompt, temperature=0.2, max_tokens=256)
        return parse_classification(result, existing_tags)


def parse_classification(text: str, existing_tags: list[str]) -> list[dict]:
    """Helper to parse JSON array of tag suggestions from LLM text response."""
    match = re.search(r"\[.*\]", text, re.DOTALL)
    if not match:
        return []
    try:
        suggestions = json.loads(match.group())
        result = []
        for s in suggestions:
            if isinstance(s, dict) and "tag" in s and "confidence" in s:
                result.append(
                    {
                        "tag": str(s["tag"]).lower().strip(),
                        "confidence": float(s.get("confidence", 0.5)),
                        "is_new": s.get("is_new", s["tag"] not in existing_tags),
                    }
                )
        return result
    except (json.JSONDecodeError, KeyError, ValueError):
        return []


class EmbeddingClient(ABC):
    """Abstract base class for embedding providers."""

    @property
    @abstractmethod
    def provider_name(self) -> str:
        pass

    @abstractmethod
    async def embed(self, text: str) -> list[float]:
        pass

    async def health_check(self) -> bool:
        """Ping the provider to verify it's reachable. Returns True if healthy."""
        try:
            await self.embed("ping")
            return True
        except Exception:
            return False

    async def close(self) -> None:  # noqa: B027 -- optional no-op hook, not abstract
        """Release any held connections/sessions. Default: nothing held (#998)."""
