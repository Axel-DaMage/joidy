import json
import logging
import struct
from collections.abc import AsyncIterator
from typing import Any, cast

from config import settings
from google import genai
from google.genai import types

from .base import BaseLLMClient, EmbeddingClient, ToolCall, ToolTurn
from .openai import _call_fields
from .retry import call_with_retry, is_transient_error

logger = logging.getLogger(__name__)


def to_gemini_tools(tools: list[dict[str, Any]]) -> list[types.Tool]:
    """Canonical tool specs → google-genai ``Tool`` objects (#2549)."""
    declarations = [
        # parameters_json_schema passes the schema dict through verbatim — the
        # typed ``parameters`` Schema model would drop JSON Schema keys it
        # doesn't model (e.g. additionalProperties) (#2549).
        types.FunctionDeclaration(
            name=t["name"],
            description=t.get("description", ""),
            parameters_json_schema=t.get("parameters") or {"type": "object", "properties": {}},
        )
        for t in tools
    ]
    return [types.Tool(function_declarations=declarations)]


def _gemini_tool_response_part(msg: dict[str, Any]) -> types.Part:
    """A ``role="tool"`` transcript item → function_response part.

    Gemini expects the response payload as a dict, so the stored JSON string
    is decoded back; non-JSON content wraps under ``{"result": ...}``.
    """
    content = str(msg.get("content", ""))
    try:
        response = json.loads(content)
    except json.JSONDecodeError:
        response = None
    if not isinstance(response, dict):
        response = {"result": content}
    return types.Part.from_function_response(name=str(msg.get("name", "tool")), response=response)


def to_gemini_contents(messages: list[dict[str, Any]]) -> list[types.Content]:
    """Normalized agent transcript → google-genai ``contents`` (#2549).

    ``role="tool"`` results map onto ``function_response`` parts inside a
    ``user``-role Content; assistant tool calls map onto ``function_call``
    parts inside a ``model``-role Content. Consecutive tool results merge into
    one Content so roles alternate.
    """
    contents: list[types.Content] = []
    for m in messages:
        role = m.get("role")
        if role == "tool":
            part = _gemini_tool_response_part(m)
            if contents and contents[-1].role == "user" and contents[-1].parts is not None:
                contents[-1].parts.append(part)
            else:
                contents.append(types.Content(role="user", parts=[part]))
        elif role == "assistant":
            parts: list[types.Part] = []
            text = m.get("content")
            if text:
                parts.append(types.Part.from_text(text=str(text)))
            for c in m.get("tool_calls") or []:
                _id, name, arguments = _call_fields(c)
                parts.append(types.Part.from_function_call(name=name, args=arguments))
            if parts:
                contents.append(types.Content(role="model", parts=parts))
        else:
            contents.append(types.Content(role="user", parts=[types.Part.from_text(text=str(m.get("content", "")))]))
    return contents


def parse_gemini_tool_turn(response: Any) -> ToolTurn:
    """google-genai ``GenerateContentResponse`` → normalized ToolTurn."""
    calls: list[ToolCall] = []
    for fc in getattr(response, "function_calls", None) or []:
        name = getattr(fc, "name", None)
        if not name:
            continue
        args = getattr(fc, "args", None)
        calls.append(
            ToolCall(
                id=f"fc-{len(calls)}",
                name=str(name),
                arguments=dict(args) if isinstance(args, dict) else {},
            )
        )
    try:
        text = response.text or ""
    except ValueError:
        # response.text raises when the reply contains only function calls.
        text = ""
    return ToolTurn(text=text, tool_calls=calls)


class GeminiClient(BaseLLMClient, EmbeddingClient):
    """Gemini provider backed by the ``google-genai`` SDK (#1462).

    The legacy ``google.generativeai`` package is EOL upstream. ``google.genai``
    exposes a native async API (``client.aio.models``), so calls are awaited
    directly — no executor bridge — and ``asyncio.wait_for`` cancellation in
    the shared ``call_with_retry`` now actually aborts the in-flight HTTP
    request instead of orphaning a worker thread.
    """

    def __init__(self, api_key: str, model: str):
        # HttpOptions.timeout is in milliseconds; the asyncio.wait_for in
        # call_with_retry stays as a per-call backstop with its own budget.
        # trust_env=False so ambient HTTP(S)_PROXY/ALL_PROXY vars are ignored
        # (#1330 hardening, Gemini gap #2298); PROVIDER_PROXY_URL is the only
        # sanctioned egress proxy. client_args covers the sync transport the
        # SDK would build lazily; async_client_args the aio transport.
        transport_args: dict[str, Any] = {"trust_env": False}
        if settings.provider_proxy_url:
            transport_args["proxy"] = settings.provider_proxy_url
        self._client = genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(
                timeout=int(max(settings.embed_timeout, settings.llm_timeout) * 1000),
                client_args=transport_args,
                async_client_args=transport_args,
            ),
        )
        self._model = model

    @property
    def provider_name(self) -> str:
        return "gemini"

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
        """Native Gemini function calling (#2549)."""
        # GenerateContentConfig.tools accepts a union list type; annotate as
        # list[Any] so the Tool-only list from to_gemini_tools type-checks.
        gemini_tools: list[Any] = to_gemini_tools(tools)
        config = types.GenerateContentConfig(
            temperature=temperature,
            max_output_tokens=max_tokens,
            system_instruction=system_prompt,
            tools=gemini_tools,
        )
        response = await call_with_retry(
            self._client.aio.models.generate_content,
            model=self._model,
            contents=to_gemini_contents(messages),
            config=config,
            is_retryable=_is_retryable_error,
            timeout=settings.llm_timeout,
            provider="Gemini",
        )
        return parse_gemini_tool_turn(response)

    async def embed_text(self, text: str) -> list[float]:
        return await self.embed(text)

    async def embed(self, text: str) -> list[float]:
        response = await call_with_retry(
            self._client.aio.models.embed_content,
            model=self._model,
            contents=text,
            config=types.EmbedContentConfig(task_type="RETRIEVAL_DOCUMENT"),
            is_retryable=_is_retryable_error,
            timeout=settings.embed_timeout,
            provider="Gemini",
        )
        return cast("list[float]", list(response.embeddings[0].values))

    @staticmethod
    def _generation_config(
        temperature: float,
        max_tokens: int,
        system_prompt: str | None,
    ) -> types.GenerateContentConfig:
        """Build the request config, attaching the system instruction when one
        is provided (e.g. the chat/RAG grounding prompt, #1131).

        The new SDK has no ``GenerativeModel`` object — system instructions
        ride inside ``GenerateContentConfig`` per request (#1462).
        """
        return types.GenerateContentConfig(
            temperature=temperature,
            max_output_tokens=max_tokens,
            system_instruction=system_prompt,
        )

    async def generate(
        self,
        prompt: str,
        temperature: float = 0.2,
        max_tokens: int = 256,
        system_prompt: str | None = None,
    ) -> str:
        response = await call_with_retry(
            self._client.aio.models.generate_content,
            model=self._model,
            contents=prompt,
            config=self._generation_config(temperature, max_tokens, system_prompt),
            is_retryable=_is_retryable_error,
            timeout=settings.llm_timeout,
            provider="Gemini",
        )
        return cast("str", response.text or "")

    async def generate_stream(
        self,
        prompt: str,
        temperature: float = 0.2,
        max_tokens: int = 256,
        system_prompt: str | None = None,
    ) -> AsyncIterator[str]:
        """Native async streaming via ``generate_content_stream`` (#1131/#1462).

        Stream *initiation* goes through ``call_with_retry`` so a dead or
        rate-limited provider fails fast and through the circuit breaker;
        mid-stream errors propagate to the consumer, which surfaces them as
        an SSE error frame.
        """
        stream = await call_with_retry(
            self._client.aio.models.generate_content_stream,
            model=self._model,
            contents=prompt,
            config=self._generation_config(temperature, max_tokens, system_prompt),
            is_retryable=_is_retryable_error,
            timeout=settings.llm_timeout,
            provider="Gemini",
        )
        async for chunk in stream:
            # chunk.text may raise on safety-blocked chunks.
            try:
                text = chunk.text or ""
            except ValueError:
                text = ""
            if text:
                yield text

    async def close(self) -> None:
        """Release the SDK's underlying async transport (#998/#1462)."""
        try:
            await self._client.aio.aclose()
        except Exception:  # close is best-effort — transport details vary
            logger.debug("Gemini client close failed", exc_info=True)


def _is_retryable_error(exc: Exception) -> bool:
    """Shared transient coverage plus Gemini's RESOURCE_EXHAUSTED marker (#1540)."""
    return is_transient_error(exc) or "resource exhausted" in str(exc).lower()


def embedding_to_bytes(embedding: list[float]) -> bytes:
    return struct.pack(f"{len(embedding)}f", *embedding)


def bytes_to_embedding(b: bytes) -> list[float]:
    n = len(b) // 4
    return list(struct.unpack(f"{n}f", b))
