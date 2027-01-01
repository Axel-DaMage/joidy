import json
import logging
from collections.abc import AsyncIterator
from typing import Any, cast

import httpx2  # the openai SDK vendors this httpx fork; its transport requires it
from config import settings, validate_base_url
from openai import AsyncOpenAI, DefaultAsyncHttpx2Client

from .base import BaseLLMClient, EmbeddingClient, ToolCall, ToolTurn
from .httpx_utils import build_async_http_client
from .retry import call_with_retry, is_transient_error

logger = logging.getLogger(__name__)


def _call_fields(call: Any) -> tuple[str, str, dict[str, Any]]:
    """Normalize a transcript tool call (ToolCall or plain dict)."""
    if isinstance(call, dict):
        call_id, name, arguments = call.get("id", ""), call.get("name", ""), call.get("arguments", {})
    else:
        call_id, name, arguments = (
            getattr(call, "id", ""),
            getattr(call, "name", ""),
            getattr(call, "arguments", {}),
        )
    if not isinstance(arguments, dict):
        arguments = {}
    return str(call_id), str(name), arguments


def to_openai_tool_specs(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Canonical tool specs → OpenAI ``tools=[{"type": "function", ...}]``."""
    return [
        {
            "type": "function",
            "function": {
                "name": t["name"],
                "description": t.get("description", ""),
                "parameters": t.get("parameters", {"type": "object", "properties": {}}),
            },
        }
        for t in tools
    ]


def to_openai_messages(messages: list[dict[str, Any]], system_prompt: str | None = None) -> list[dict[str, Any]]:
    """Normalized agent transcript → OpenAI chat-completions messages.

    ``role="tool"`` results map onto ``{"role": "tool", "tool_call_id": ...}``;
    assistant turns carrying tool calls serialize ``arguments`` back to a JSON
    string, which is the wire shape the API expects.
    """
    out: list[dict[str, Any]] = []
    if system_prompt:
        out.append({"role": "system", "content": system_prompt})
    for m in messages:
        role = m.get("role")
        if role == "tool":
            out.append(
                {
                    "role": "tool",
                    "tool_call_id": str(m.get("tool_call_id", "")),
                    "content": str(m.get("content", "")),
                }
            )
        elif role == "assistant":
            msg: dict[str, Any] = {"role": "assistant", "content": m.get("content") or None}
            calls = m.get("tool_calls") or []
            if calls:
                msg["tool_calls"] = [
                    {
                        "id": _call_fields(c)[0],
                        "type": "function",
                        "function": {
                            "name": _call_fields(c)[1],
                            "arguments": json.dumps(_call_fields(c)[2], ensure_ascii=False),
                        },
                    }
                    for c in calls
                ]
            out.append(msg)
        else:
            out.append({"role": "user", "content": str(m.get("content", ""))})
    return out


def parse_openai_tool_turn(message: Any) -> ToolTurn:
    """OpenAI SDK ``message`` object → normalized ToolTurn."""
    calls: list[ToolCall] = []
    for tc in getattr(message, "tool_calls", None) or []:
        function = getattr(tc, "function", None)
        name = getattr(function, "name", None) if function is not None else None
        if not name:
            continue
        calls.append(
            ToolCall(
                id=str(getattr(tc, "id", "") or f"call-{len(calls)}"),
                name=str(name),
                arguments=_decode_tool_arguments(getattr(function, "arguments", None)),
            )
        )
    return ToolTurn(text=getattr(message, "content", None) or "", tool_calls=calls)


def _decode_tool_arguments(raw_args: Any) -> dict[str, Any]:
    """Decode the provider's ``arguments`` JSON string into a dict.

    Malformed arg JSON is a model error: empty args make the loop's schema
    validation flag the call and feed the error back (#2549).
    """
    if isinstance(raw_args, dict):
        return raw_args
    try:
        parsed = json.loads(raw_args) if raw_args else {}
    except (json.JSONDecodeError, TypeError):
        parsed = {}
    return parsed if isinstance(parsed, dict) else {}


def parse_openai_tool_turn_data(message: dict[str, Any]) -> ToolTurn:
    """OpenAI-compatible raw JSON ``message`` dict → normalized ToolTurn.

    Used by providers that speak the wire format directly (OpenRouter) instead
    of going through the OpenAI SDK objects.
    """
    calls: list[ToolCall] = []
    for tc in message.get("tool_calls") or []:
        if not isinstance(tc, dict):
            continue
        function = tc.get("function") or {}
        name = function.get("name")
        if not name:
            continue
        calls.append(
            ToolCall(
                id=str(tc.get("id") or f"call-{len(calls)}"),
                name=str(name),
                arguments=_decode_tool_arguments(function.get("arguments")),
            )
        )
    return ToolTurn(text=message.get("content") or "", tool_calls=calls)


class OpenAIClient(BaseLLMClient, EmbeddingClient):
    def __init__(self, api_key: str, model: str, is_embedding: bool = False, base_url: str = ""):
        if base_url:
            # Custom OpenAI-compatible routers must use https:// unless they
            # point at loopback — a cleartext remote base_url would send note
            # content and the api_key to an arbitrary host (#1330).
            base_url = validate_base_url(
                base_url, name="OPENAI_BASE_URL", allow_insecure=settings.allow_insecure_base_urls
            )
        timeout = httpx2.Timeout(
            settings.embed_timeout if is_embedding else settings.llm_timeout,
            connect=settings.connect_timeout,
        )
        self._client = AsyncOpenAI(
            api_key=api_key,
            base_url=base_url or None,
            timeout=timeout,
            # The SDK's own retry layer (default max_retries=2) stays off —
            # call_with_retry below is authoritative, otherwise every outer
            # attempt would multiply into up to 3 provider calls (#1620).
            max_retries=0,
            # trust_env=False so ambient HTTP(S)_PROXY vars are ignored unless
            # PROVIDER_PROXY_URL is explicitly configured (#1330).
            http_client=build_async_http_client(DefaultAsyncHttpx2Client, timeout),
        )
        self._model = model
        self._is_embedding = is_embedding

    @property
    def provider_name(self) -> str:
        return "openai"

    @property
    def tool_capability(self) -> str:
        return "native"

    async def chat_with_tools(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        *,
        temperature: float = 0.2,
        max_tokens: int = 1024,
        system_prompt: str | None = None,
    ) -> ToolTurn:
        """Native OpenAI function calling (#2549)."""
        if settings.llm_max_tokens and settings.llm_max_tokens > max_tokens:
            max_tokens = settings.llm_max_tokens
        response = await call_with_retry(
            self._client.chat.completions.create,
            model=self._model,
            messages=to_openai_messages(messages, system_prompt),
            tools=to_openai_tool_specs(tools),
            temperature=temperature,
            max_tokens=max_tokens,
            is_retryable=_is_retryable_error,
            provider="OpenAI",
        )
        return parse_openai_tool_turn(response.choices[0].message)

    async def embed_text(self, text: str) -> list[float]:
        return await self.embed(text)

    async def embed(self, text: str) -> list[float]:
        response = await call_with_retry(
            self._client.embeddings.create,
            model=self._model,
            input=text,
            is_retryable=_is_retryable_error,
            provider="OpenAI",
        )
        return cast("list[float]", response.data[0].embedding)

    async def generate(
        self,
        prompt: str,
        temperature: float = 0.2,
        max_tokens: int = 256,
        system_prompt: str | None = None,
    ) -> str:
        messages = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})

        # Reasoning routers (e.g. "standardcompute") spend max_tokens on hidden
        # reasoning before emitting visible content — raise the floor if set.
        if settings.llm_max_tokens and settings.llm_max_tokens > max_tokens:
            max_tokens = settings.llm_max_tokens

        response = await call_with_retry(
            self._client.chat.completions.create,
            model=self._model,
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
            is_retryable=_is_retryable_error,
            provider="OpenAI",
        )
        # finish_reason=length on reasoning models can leave content null.
        return response.choices[0].message.content or ""

    async def generate_stream(
        self,
        prompt: str,
        temperature: float = 0.2,
        max_tokens: int = 256,
        system_prompt: str | None = None,
    ) -> AsyncIterator[str]:
        """True streaming via ``chat.completions.create(stream=True)`` (#1131)."""
        messages = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})

        if settings.llm_max_tokens and settings.llm_max_tokens > max_tokens:
            max_tokens = settings.llm_max_tokens

        stream = await call_with_retry(
            self._client.chat.completions.create,
            model=self._model,
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
            stream=True,
            is_retryable=_is_retryable_error,
            provider="OpenAI",
        )
        async for chunk in stream:
            if not chunk.choices:
                continue
            delta = chunk.choices[0].delta.content
            if delta:
                yield delta

    async def close(self) -> None:
        """Close the SDK's underlying httpx client (#998)."""
        await self._client.close()


def _is_retryable_error(exc: Exception) -> bool:
    """Shared transient coverage (429/rate-limit, timeouts, 5xx) — #1540."""
    return is_transient_error(exc)
