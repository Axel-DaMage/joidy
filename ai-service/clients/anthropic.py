import logging
from typing import Any, cast

import anthropic
import httpx2  # the anthropic SDK vendors this httpx fork; http_client requires it
from config import settings

from .base import BaseLLMClient, ToolCall, ToolTurn
from .httpx_utils import build_async_http_client
from .openai import _call_fields
from .retry import call_with_retry, is_transient_error

logger = logging.getLogger(__name__)


def to_anthropic_tool_specs(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Canonical tool specs → Anthropic ``tools=[{name, input_schema}]``."""
    return [
        {
            "name": t["name"],
            "description": t.get("description", ""),
            "input_schema": t.get("parameters", {"type": "object", "properties": {}}),
        }
        for t in tools
    ]


def to_anthropic_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Normalized agent transcript → Anthropic ``messages`` (#2549).

    ``role="tool"`` results become ``tool_result`` content blocks, which
    Anthropic requires inside a *user* message — consecutive tool results are
    merged into one user turn so roles strictly alternate.
    """
    out: list[dict[str, Any]] = []
    for m in messages:
        role = m.get("role")
        if role == "tool":
            block = {
                "type": "tool_result",
                "tool_use_id": str(m.get("tool_call_id", "")),
                "content": str(m.get("content", "")),
            }
            if out and out[-1]["role"] == "user" and isinstance(out[-1]["content"], list):
                out[-1]["content"].append(block)
            elif out and out[-1]["role"] == "user" and isinstance(out[-1]["content"], str):
                # Plain-text user turn followed directly by tool results:
                # upgrade to block form so roles still alternate (#2549).
                out[-1]["content"] = [{"type": "text", "text": out[-1]["content"]}, block]
            else:
                out.append({"role": "user", "content": [block]})
        elif role == "assistant":
            blocks: list[dict[str, Any]] = []
            text = m.get("content")
            if text:
                blocks.append({"type": "text", "text": str(text)})
            for c in m.get("tool_calls") or []:
                call_id, name, arguments = _call_fields(c)
                blocks.append({"type": "tool_use", "id": call_id, "name": name, "input": arguments})
            if blocks:
                out.append({"role": "assistant", "content": blocks})
        else:
            out.append({"role": "user", "content": str(m.get("content", ""))})
    return out


def parse_anthropic_tool_turn(content_blocks: Any) -> ToolTurn:
    """Anthropic ``response.content`` block list → normalized ToolTurn."""
    texts: list[str] = []
    calls: list[ToolCall] = []
    for block in content_blocks or []:
        block_type = getattr(block, "type", None) or (block.get("type") if isinstance(block, dict) else None)
        if block_type == "tool_use":
            name = getattr(block, "name", None) or (block.get("name") if isinstance(block, dict) else "")
            call_id = getattr(block, "id", None) or (block.get("id") if isinstance(block, dict) else "")
            args = getattr(block, "input", None)
            if args is None and isinstance(block, dict):
                args = block.get("input")
            calls.append(
                ToolCall(
                    id=str(call_id or f"call-{len(calls)}"),
                    name=str(name),
                    arguments=args if isinstance(args, dict) else {},
                )
            )
        elif block_type == "text":
            text = getattr(block, "text", None)
            if text is None and isinstance(block, dict):
                text = block.get("text")
            if text:
                texts.append(str(text))
    return ToolTurn(text="\n".join(texts).strip(), tool_calls=calls)


class AnthropicClient(BaseLLMClient):
    def __init__(self, api_key: str, model: str):
        timeout = httpx2.Timeout(settings.llm_timeout, connect=settings.connect_timeout)
        self._client = anthropic.AsyncAnthropic(
            api_key=api_key,
            timeout=timeout,
            # The SDK's own retry layer (default max_retries=2) stays off —
            # call_with_retry below is authoritative, otherwise every outer
            # attempt would multiply into up to 3 provider calls (#1620).
            max_retries=0,
            # trust_env=False so ambient HTTP(S)_PROXY vars are ignored unless
            # PROVIDER_PROXY_URL is explicitly configured (#1330). NOTE: a
            # plain httpx2.AsyncClient is used on purpose — the SDK's
            # DefaultAsyncHttpxClient reads env proxies itself and would mount
            # them even with trust_env=False.
            http_client=build_async_http_client(httpx2.AsyncClient, timeout),
        )
        self._model = model

    @property
    def provider_name(self) -> str:
        return "anthropic"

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
        """Native Anthropic ``tool_use`` blocks (#2549)."""
        response = await call_with_retry(
            self._client.messages.create,
            model=self._model,
            max_tokens=max_tokens,
            temperature=temperature,
            system=system_prompt,
            tools=to_anthropic_tool_specs(tools),
            messages=to_anthropic_messages(messages),
            is_retryable=_is_retryable_error,
            provider="Anthropic",
        )
        return parse_anthropic_tool_turn(response.content)

    async def embed_text(self, text: str) -> list[float]:
        raise NotImplementedError("Anthropic doesn't provide embeddings API")

    async def embed(self, text: str) -> list[float]:
        raise NotImplementedError("Anthropic doesn't provide embeddings API")

    async def generate(
        self,
        prompt: str,
        temperature: float = 0.2,
        max_tokens: int = 256,
        system_prompt: str | None = None,
    ) -> str:
        response = await call_with_retry(
            self._client.messages.create,
            model=self._model,
            max_tokens=max_tokens,
            temperature=temperature,
            system=system_prompt,
            messages=[{"role": "user", "content": prompt}],
            is_retryable=_is_retryable_error,
            provider="Anthropic",
        )
        return cast("str", response.content[0].text)

    async def close(self) -> None:
        """Close the SDK's underlying httpx client (#998)."""
        await self._client.close()


def _is_retryable_error(exc: Exception) -> bool:
    """Shared transient coverage plus Anthropic's "overloaded" marker (#1540)."""
    return is_transient_error(exc) or "overloaded" in str(exc).lower()
