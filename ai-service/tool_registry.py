"""Agent tool registry (#2549): name → JSON schema → executor.

Every tool is a *read-only* callback into the api over the internal network —
``POST {API_BASE_URL}/internal/agent-tools/{name}`` authenticated with
``X-Internal-Secret``. The ai-service never touches the DB or the vault
directly for agent work; the api owns all data access and re-validates
arguments on its side (defense in depth).

Schemas here must stay in sync with the api-side specs in
``api/services/agent_tools.py`` — the api is the source of truth for
execution, this registry is the contract the model sees.
"""

import hashlib
import json
import logging
from dataclasses import dataclass, field
from typing import Any

import httpx
from config import settings
from logging_config import get_correlation_id
from tool_schema import validate_tool_schema

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ToolSpec:
    """One registered tool: what the model sees + where it executes."""

    name: str
    description: str
    parameters: dict[str, Any] = field(default_factory=lambda: {"type": "object", "properties": {}})

    def spec_dict(self) -> dict[str, Any]:
        """Provider-agnostic tool spec sent to the LLM adapters."""
        return {"name": self.name, "description": self.description, "parameters": self.parameters}


_MAX_QUERY_CHARS = 300
_MAX_SEARCH_LIMIT = 25
_MAX_NOTE_ID = 2**31 - 1

TOOL_REGISTRY: dict[str, ToolSpec] = {
    spec.name: spec
    for spec in (
        ToolSpec(
            name="search_notes",
            description=(
                "Search the user's notes by title/content substring. "
                "Returns matching note ids, titles, short snippets and tags."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "minLength": 1, "maxLength": _MAX_QUERY_CHARS},
                    "limit": {"type": "integer", "minimum": 1, "maximum": _MAX_SEARCH_LIMIT},
                },
                "required": ["query"],
                "additionalProperties": False,
            },
        ),
        ToolSpec(
            name="get_note",
            description="Fetch a single note by id: title, (truncated) content and tags.",
            parameters={
                "type": "object",
                "properties": {
                    "note_id": {"type": "integer", "minimum": 1, "maximum": _MAX_NOTE_ID},
                },
                "required": ["note_id"],
                "additionalProperties": False,
            },
        ),
        ToolSpec(
            name="list_goals",
            description="List the user's goals (id, title, state, progress). No arguments.",
            parameters={"type": "object", "properties": {}, "additionalProperties": False},
        ),
    )
}


def _check_registry() -> None:
    """Fail fast on a malformed registered schema — caught at import/tests."""
    for name, spec in TOOL_REGISTRY.items():
        errors = validate_tool_schema(spec.parameters)
        if errors:
            raise RuntimeError(f"Tool '{name}' has an invalid parameters schema: {errors}")


_check_registry()


def get_tool(name: str) -> ToolSpec | None:
    return TOOL_REGISTRY.get(name)


def list_tool_specs() -> list[dict[str, Any]]:
    """All registered tools in canonical {name, description, parameters} form."""
    return [spec.spec_dict() for spec in TOOL_REGISTRY.values()]


def args_digest(args: dict[str, Any]) -> str:
    """SHA-256 (truncated) of the canonical args payload (#2549).

    The audit trail must never carry raw arguments — a query may contain PII —
    so the digest identifies the call without disclosing it.
    """
    try:
        canonical = json.dumps(args, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    except (TypeError, ValueError):
        canonical = repr(args)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


class ToolExecutionError(Exception):
    """Raised when the api-side tool execution endpoint cannot be reached
    or rejects the call."""


_tool_client: httpx.AsyncClient | None = None


def _get_tool_client() -> httpx.AsyncClient:
    """Shared pooled client for api callbacks (#998 pattern)."""
    global _tool_client
    if _tool_client is None or _tool_client.is_closed:
        _tool_client = httpx.AsyncClient(
            timeout=httpx.Timeout(settings.agent_tool_timeout_seconds, connect=settings.connect_timeout),
            trust_env=False,
        )
    return _tool_client


async def aclose_tool_client() -> None:
    """Release the pooled tool-execution client on shutdown (#998)."""
    global _tool_client
    if _tool_client is not None and not _tool_client.is_closed:
        await _tool_client.aclose()
    _tool_client = None


def _internal_headers() -> dict[str, str]:
    headers = {"X-Request-ID": get_correlation_id()}
    if settings.internal_secret:
        headers["X-Internal-Secret"] = settings.internal_secret
    return headers


def _api_tools_url(name: str) -> str:
    """Internal api URL for a tool — validated like provider base URLs.

    ``api`` on the compose network is http:// and NOT loopback, so this URL
    skips the loopback policy (it is the trusted internal boundary, not an
    egress target) but still must parse to http/https.
    """
    base = settings.api_base_url or "http://api:8000"
    parsed = base.strip().lower()
    if not (parsed.startswith("http://") or parsed.startswith("https://")):
        raise ToolExecutionError("api_base_url must start with http:// or https://")
    safe_name = name if name.replace("_", "").isalnum() else ""
    if not safe_name:
        raise ToolExecutionError("invalid tool name")
    return f"{base.rstrip('/')}/internal/agent-tools/{safe_name}"


async def execute_tool(name: str, arguments: dict[str, Any], user_id: int = 1) -> dict[str, Any]:
    """Run a registered tool by POSTing its arguments to the api (#2549).

    This is the *only* data path agent tool calls take: no direct DB or vault
    access exists in this service for agent work. ``user_id`` is the
    requesting user resolved by the api caller — the api re-scopes every
    query by it (#2591).
    """
    client = _get_tool_client()
    try:
        response = await client.post(
            _api_tools_url(name),
            json={"arguments": arguments, "user_id": user_id},
            headers=_internal_headers(),
        )
    except httpx.HTTPError as exc:
        raise ToolExecutionError(f"api tool endpoint unreachable: {type(exc).__name__}") from exc
    if response.status_code == 404:
        raise ToolExecutionError(f"api does not implement tool '{name}'")
    if response.status_code == 422:
        raise ToolExecutionError("api rejected tool arguments (422)")
    if response.status_code >= 400:
        raise ToolExecutionError(f"api tool endpoint failed (HTTP {response.status_code})")
    try:
        data = response.json()
    except json.JSONDecodeError as exc:
        raise ToolExecutionError("api tool endpoint returned non-JSON") from exc
    if not isinstance(data, dict):
        raise ToolExecutionError("api tool endpoint returned a non-object payload")
    result = data.get("result")
    return result if isinstance(result, dict) else {"result": result}
