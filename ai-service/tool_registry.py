"""Agent tool registry (#2549): name → JSON schema → executor.

Every tool is a callback into the api over the internal network —
``POST {API_BASE_URL}/internal/agent-tools/{name}`` authenticated with
``X-Internal-Secret``. The ai-service never touches the DB or the vault
directly for agent work; the api owns all data access and re-validates
arguments on its side (defense in depth). ``read`` tools return data
immediately; ``write`` tools (#2552) only produce a pending confirmation —
the api-side confirm gate executes the mutation after user approval.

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
_MAX_LIST_LIMIT = 50
_MAX_BODY = 20_000
_MAX_NOTE_ID = 2**31 - 1

# Shared property fragments (#2552).
_ID_PROP = {"type": "integer", "minimum": 1, "maximum": _MAX_NOTE_ID}
_REPO_PROP = {"type": "string", "minLength": 3, "maxLength": 200, "pattern": "^[\\w.-]+/[\\w.-]+$"}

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
        # ── #2552: domain reads ──
        ToolSpec(
            name="semantic_search_notes",
            description=(
                "Semantic search over the user's notes (embeddings, pgvector). "
                "Use for conceptual queries where keyword search fails."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "minLength": 1, "maxLength": 500},
                    "limit": {"type": "integer", "minimum": 1, "maximum": _MAX_SEARCH_LIMIT},
                },
                "required": ["query"],
                "additionalProperties": False,
            },
        ),
        ToolSpec(
            name="get_goal_content",
            description="Read a goal's linked note/content document by goal id.",
            parameters={
                "type": "object",
                "properties": {"goal_id": _ID_PROP},
                "required": ["goal_id"],
                "additionalProperties": False,
            },
        ),
        ToolSpec(
            name="list_streaks",
            description="List personal streaks with current/best counts and freeze balance.",
            parameters={"type": "object", "properties": {}, "additionalProperties": False},
        ),
        ToolSpec(
            name="list_calendar_tasks",
            description="List calendar/planner tasks, optionally for one date (YYYY-MM-DD).",
            parameters={
                "type": "object",
                "properties": {
                    "date": {"type": "string", "format": "date"},
                    "include_done": {"type": "boolean"},
                    "limit": {"type": "integer", "minimum": 1, "maximum": _MAX_LIST_LIMIT},
                },
                "additionalProperties": False,
            },
        ),
        # ── #2552: integration reads ──
        ToolSpec(
            name="github_list_repos",
            description="List the user's GitHub repositories (full_name for other github_* tools).",
            parameters={
                "type": "object",
                "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": 50}},
                "additionalProperties": False,
            },
        ),
        ToolSpec(
            name="github_list_issues",
            description="List issues of a GitHub repo (owner/name).",
            parameters={
                "type": "object",
                "properties": {
                    "repo": _REPO_PROP,
                    "state": {"type": "string", "enum": ["open", "closed", "all"]},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 50},
                },
                "required": ["repo"],
                "additionalProperties": False,
            },
        ),
        ToolSpec(
            name="github_activity",
            description="Summarize the user's recent GitHub activity (weekly contributions).",
            parameters={"type": "object", "properties": {}, "additionalProperties": False},
        ),
        ToolSpec(
            name="gmail_search",
            description="Search Gmail messages (Gmail query syntax). Returns ids, subjects, snippets.",
            parameters={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "minLength": 1, "maxLength": 2048},
                    "max_results": {"type": "integer", "minimum": 1, "maximum": 50},
                    "account_id": _ID_PROP,
                },
                "required": ["query"],
                "additionalProperties": False,
            },
        ),
        ToolSpec(
            name="gcal_list_events",
            description="List Google Calendar events in a window (ISO-8601 start/end).",
            parameters={
                "type": "object",
                "properties": {
                    "start": {"type": "string"},
                    "end": {"type": "string"},
                    "calendar_id": {"type": "string", "maxLength": 255},
                    "limit": {"type": "integer", "minimum": 1, "maximum": _MAX_LIST_LIMIT},
                },
                "additionalProperties": False,
            },
        ),
        ToolSpec(
            name="contacts_list",
            description="List or search Google Contacts.",
            parameters={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "maxLength": 256},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 50},
                },
                "additionalProperties": False,
            },
        ),
        # ── #2552: domain writes — the api dry-runs them into pending
        # confirmations; the model must tell the user approval is needed. ──
        ToolSpec(
            name="create_note",
            description=(
                "Create a note in the user's vault. Requires user confirmation "
                "before anything is written — the call returns a pending action."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "title": {"type": "string", "minLength": 1, "maxLength": 500},
                    "content": {"type": "string", "maxLength": _MAX_BODY},
                    "tags": {"type": "array", "items": {"type": "string"}, "maxItems": 20},
                },
                "required": ["title"],
                "additionalProperties": False,
            },
        ),
        ToolSpec(
            name="update_note",
            description="Update a note's title, content and/or tags. Requires user confirmation.",
            parameters={
                "type": "object",
                "properties": {
                    "note_id": _ID_PROP,
                    "title": {"type": "string", "minLength": 1, "maxLength": 500},
                    "content": {"type": "string", "maxLength": _MAX_BODY},
                    "tags": {"type": "array", "items": {"type": "string"}, "maxItems": 20},
                },
                "required": ["note_id"],
                "additionalProperties": False,
            },
        ),
        ToolSpec(
            name="create_goal",
            description=("Create a goal/objective (with its linked note). Requires user confirmation."),
            parameters={
                "type": "object",
                "properties": {
                    "title": {"type": "string", "minLength": 1, "maxLength": 500},
                    "description": {"type": "string", "maxLength": _MAX_BODY},
                    "target_value": {"type": "number", "exclusiveMinimum": 0},
                    "temporality": {
                        "type": "string",
                        "enum": ["DAILY", "WEEKLY", "MONTHLY", "ANNUAL", "ONEOFF"],
                    },
                },
                "required": ["title"],
                "additionalProperties": False,
            },
        ),
        ToolSpec(
            name="update_goal",
            description=("Update a goal's fields or rewrite its content document. Requires user confirmation."),
            parameters={
                "type": "object",
                "properties": {
                    "goal_id": _ID_PROP,
                    "title": {"type": "string", "minLength": 1, "maxLength": 500},
                    "description": {"type": "string", "maxLength": _MAX_BODY},
                    "target_value": {"type": "number", "exclusiveMinimum": 0},
                    "content": {"type": "string", "maxLength": _MAX_BODY},
                },
                "required": ["goal_id"],
                "additionalProperties": False,
            },
        ),
        ToolSpec(
            name="set_goal_state",
            description=("Transition a goal: complete | pause | resume | cancel. Requires user confirmation."),
            parameters={
                "type": "object",
                "properties": {
                    "goal_id": _ID_PROP,
                    "action": {"type": "string", "enum": ["complete", "pause", "resume", "cancel"]},
                },
                "required": ["goal_id", "action"],
                "additionalProperties": False,
            },
        ),
        ToolSpec(
            name="checkin_streak",
            description="Record today's check-in for a personal streak. Requires user confirmation.",
            parameters={
                "type": "object",
                "properties": {
                    "streak_id": _ID_PROP,
                    "note": {"type": "string", "maxLength": 500},
                },
                "required": ["streak_id"],
                "additionalProperties": False,
            },
        ),
        ToolSpec(
            name="freeze_streak",
            description="Consume a streak freeze to protect today. Requires user confirmation.",
            parameters={
                "type": "object",
                "properties": {"streak_id": _ID_PROP},
                "required": ["streak_id"],
                "additionalProperties": False,
            },
        ),
        ToolSpec(
            name="create_calendar_task",
            description=("Create a calendar/planner task (schedule focus time). Requires user confirmation."),
            parameters={
                "type": "object",
                "properties": {
                    "title": {"type": "string", "minLength": 1, "maxLength": 500},
                    "date": {"type": "string", "format": "date"},
                    "start_time": {"type": "string", "description": "HH:MM local time"},
                    "end_time": {"type": "string", "description": "HH:MM local time"},
                    "priority": {"type": "string", "enum": ["LOW", "MEDIUM", "HIGH", "URGENT"]},
                    "goal_id": _ID_PROP,
                    "description": {"type": "string", "maxLength": 5000},
                },
                "required": ["title"],
                "additionalProperties": False,
            },
        ),
        ToolSpec(
            name="complete_calendar_task",
            description="Mark a calendar task done. Requires user confirmation.",
            parameters={
                "type": "object",
                "properties": {"task_id": _ID_PROP},
                "required": ["task_id"],
                "additionalProperties": False,
            },
        ),
        # ── #2552: integration writes — scope-gated at the api; missing
        # OAuth scope fails closed with reconsent_required. ──
        ToolSpec(
            name="github_create_issue",
            description="Create a GitHub issue in owner/name. Requires user confirmation.",
            parameters={
                "type": "object",
                "properties": {
                    "repo": _REPO_PROP,
                    "title": {"type": "string", "minLength": 1, "maxLength": 500},
                    "body": {"type": "string", "maxLength": _MAX_BODY},
                    "labels": {"type": "array", "items": {"type": "string"}, "maxItems": 20},
                },
                "required": ["repo", "title"],
                "additionalProperties": False,
            },
        ),
        ToolSpec(
            name="github_comment_issue",
            description="Comment on a GitHub issue. Requires user confirmation.",
            parameters={
                "type": "object",
                "properties": {
                    "repo": _REPO_PROP,
                    "issue_number": _ID_PROP,
                    "body": {"type": "string", "minLength": 1, "maxLength": _MAX_BODY},
                },
                "required": ["repo", "issue_number", "body"],
                "additionalProperties": False,
            },
        ),
        ToolSpec(
            name="github_close_issue",
            description="Close a GitHub issue. Requires user confirmation.",
            parameters={
                "type": "object",
                "properties": {
                    "repo": _REPO_PROP,
                    "issue_number": _ID_PROP,
                },
                "required": ["repo", "issue_number"],
                "additionalProperties": False,
            },
        ),
        ToolSpec(
            name="gmail_send",
            description=(
                "Send an email via Gmail. Requires user confirmation; fails "
                "closed when the send scope is missing (reconsent required)."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "to": {"type": "string", "minLength": 3, "maxLength": 4000},
                    "subject": {"type": "string", "maxLength": 500},
                    "body": {"type": "string", "minLength": 1, "maxLength": _MAX_BODY},
                    "cc": {"type": "string", "maxLength": 4000},
                    "account_id": _ID_PROP,
                },
                "required": ["to", "body"],
                "additionalProperties": False,
            },
        ),
        ToolSpec(
            name="gmail_archive",
            description="Archive a Gmail message (remove INBOX). Requires user confirmation.",
            parameters={
                "type": "object",
                "properties": {
                    "message_id": {"type": "string", "minLength": 1, "maxLength": 128},
                    "account_id": _ID_PROP,
                },
                "required": ["message_id"],
                "additionalProperties": False,
            },
        ),
        ToolSpec(
            name="gcal_create_event",
            description=(
                "Create a Google Calendar event. start/end are ISO-8601 "
                "datetimes (or YYYY-MM-DD for all-day). Requires user confirmation."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "summary": {"type": "string", "minLength": 1, "maxLength": 500},
                    "start": {"type": "string", "minLength": 8, "maxLength": 64},
                    "end": {"type": "string", "minLength": 8, "maxLength": 64},
                    "description": {"type": "string", "maxLength": 5000},
                    "location": {"type": "string", "maxLength": 500},
                    "calendar_id": {"type": "string", "maxLength": 255},
                },
                "required": ["summary", "start", "end"],
                "additionalProperties": False,
            },
        ),
        ToolSpec(
            name="gcal_update_event",
            description="Patch a Google Calendar event. Requires user confirmation.",
            parameters={
                "type": "object",
                "properties": {
                    "google_event_id": {"type": "string", "minLength": 1, "maxLength": 255},
                    "calendar_id": {"type": "string", "maxLength": 255},
                    "summary": {"type": "string", "minLength": 1, "maxLength": 500},
                    "start": {"type": "string", "minLength": 8, "maxLength": 64},
                    "end": {"type": "string", "minLength": 8, "maxLength": 64},
                    "description": {"type": "string", "maxLength": 5000},
                    "location": {"type": "string", "maxLength": 500},
                },
                "required": ["google_event_id"],
                "additionalProperties": False,
            },
        ),
        ToolSpec(
            name="gcal_delete_event",
            description="Delete a Google Calendar event. Requires user confirmation.",
            parameters={
                "type": "object",
                "properties": {
                    "google_event_id": {"type": "string", "minLength": 1, "maxLength": 255},
                    "calendar_id": {"type": "string", "maxLength": 255},
                },
                "required": ["google_event_id"],
                "additionalProperties": False,
            },
        ),
        ToolSpec(
            name="contacts_create",
            description="Create a Google contact. Requires user confirmation.",
            parameters={
                "type": "object",
                "properties": {
                    "given_name": {"type": "string", "maxLength": 256},
                    "family_name": {"type": "string", "maxLength": 256},
                    "unstructured_name": {"type": "string", "maxLength": 512},
                    "email": {"type": "string", "maxLength": 320},
                    "phone": {"type": "string", "maxLength": 64},
                },
                "additionalProperties": False,
            },
        ),
        ToolSpec(
            name="contacts_update",
            description=(
                "Update a Google contact (resource_name like 'people/c123'). "
                "Provided fields fully replace stored ones. Requires user confirmation."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "resource_name": {"type": "string", "minLength": 1, "maxLength": 512},
                    "given_name": {"type": "string", "maxLength": 256},
                    "family_name": {"type": "string", "maxLength": 256},
                    "unstructured_name": {"type": "string", "maxLength": 512},
                    "email": {"type": "string", "maxLength": 320},
                    "phone": {"type": "string", "maxLength": 64},
                    "etag": {"type": "string", "maxLength": 256},
                },
                "required": ["resource_name"],
                "additionalProperties": False,
            },
        ),
        ToolSpec(
            name="contacts_delete",
            description="Delete a Google contact. Requires user confirmation.",
            parameters={
                "type": "object",
                "properties": {
                    "resource_name": {"type": "string", "minLength": 1, "maxLength": 512},
                },
                "required": ["resource_name"],
                "additionalProperties": False,
            },
        ),
        # ── #2742: mobile device pairing (epic #2733) ──
        ToolSpec(
            name="mobile_pairing_status",
            description=(
                "Report device-pairing state for mobile-app onboarding: whether "
                "pairing is available, the pending code and its expiry, the "
                "effective base URL the app could reach (public_url or the "
                "request-derived origin) and remote-access signals (share tunnel)."
            ),
            parameters={"type": "object", "properties": {}, "additionalProperties": False},
        ),
        ToolSpec(
            name="mobile_create_pairing_code",
            description=(
                "Mint a single-use mobile pairing code (10-minute TTL) for the "
                "companion app and return it with the joidy-pair://v1 pair_url "
                "for QR rendering. Credential-adjacent — requires user confirmation."
            ),
            parameters={"type": "object", "properties": {}, "additionalProperties": False},
        ),
        ToolSpec(
            name="system_connectivity_hints",
            description=(
                "Best-effort remote-access signals for connectivity guidance: "
                "configured public_url, share-tunnel state and the effective base "
                "URL. Read-only hints — never mutates settings."
            ),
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


async def execute_tool(
    name: str,
    arguments: dict[str, Any],
    user_id: int = 1,
    *,
    client_origin: str | None = None,
) -> dict[str, Any]:
    """Run a registered tool by POSTing its arguments to the api (#2549).

    This is the *only* data path agent tool calls take: no direct DB or vault
    access exists in this service for agent work. ``user_id`` is the
    requesting user resolved by the api caller — the api re-scopes every
    query by it (#2591) and scopes pending actions and owner-aware
    executors by it (#2552).

    ``client_origin`` is the browser origin the user-facing api caller
    observed (#2742), forwarded out-of-band like ``user_id`` — tools that
    build user-facing URLs (the joidy-pair:// QR payload) resolve the same
    base the UI would.
    """
    client = _get_tool_client()
    # Sent only when present — the field postdates the internal contract, so
    # absent means "unknown origin" to api builds that predate #2742.
    body: dict[str, Any] = {"arguments": arguments, "user_id": user_id}
    if client_origin:
        body["client_origin"] = client_origin
    try:
        response = await client.post(
            _api_tools_url(name),
            json=body,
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
