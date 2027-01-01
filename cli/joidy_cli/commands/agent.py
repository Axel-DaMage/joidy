"""``joidy agent`` — tool-calling agent surface (#2552).

Covers ``/agent-tools``: the tool catalogue + per-tool settings, the pending
write-action audit trail with confirm/reject, and ``POST /agent-tools/chat``
— the same chat pipeline as ``joidy ai chat`` routed through the ai-service
tool loop (write tools dry-run into actions the user approves explicitly).
"""

from __future__ import annotations

from typing import Annotated, Any

import typer

from .. import client as client_mod
from .. import output
from ..options import ApiUrlOpt, Flags, JQOpt, JSONOpt, NoColorOpt, OutputOpt, TokenOpt, YesOpt
from .ai import _read_text

agent_app = typer.Typer(
    help="Tool-calling agent: chat, tool catalogue, per-tool settings and pending-action approvals.",
    no_args_is_help=True,
)

# Mirrors the whitelist in api/routers/agent_tools.py — a value outside this
# set is a guaranteed 422, so it is rejected client-side as a usage error.
_ACTION_STATUSES = ("pending", "executed", "rejected", "failed", "expired")

_MAX_CONFIRM_BATCH = 25  # mirrors _MAX_CONFIRM_BATCH in api/routers/agent_tools.py


def _check_exclusive(name: str, on: list[str] | None, off: list[str] | None, on_flag: str, off_flag: str) -> None:
    overlap = set(on or []) & set(off or [])
    if overlap:
        output.die(
            f"{name} listed in both {on_flag} and {off_flag}: {', '.join(sorted(overlap))}",
            output.EXIT_USAGE,
        )


@agent_app.command("chat")
def chat(
    ctx: typer.Context,
    prompt: Annotated[str | None, typer.Argument(help="Prompt text; '-' reads from stdin.")] = None,
    session_id: Annotated[int | None, typer.Option("--session-id", help="Continue an existing chat session.")] = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Send a chat message through the tool-calling agent loop.

    The reply may carry ``pending_actions`` — write previews awaiting
    approval. Inspect them with `joidy agent actions` and resolve them with
    `joidy agent confirm <id>...` / `joidy agent reject <id>`.
    """
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    text = _read_text(prompt, flag_name="prompt")
    client = flags.client()
    messages: list[dict[str, str]] = []
    if session_id is not None:
        # Same session store as `joidy ai chat` — prior turns must be replayed
        # explicitly because the API forwards req.messages verbatim.
        prior = client_mod.call(client, "GET", "/ai/chat/history")
        if not isinstance(prior, dict) or prior.get("session_id") != session_id:
            output.die(
                f"chat session {session_id} is not the latest session; prior turns cannot be loaded",
                output.EXIT_USAGE,
            )
        for msg in prior.get("messages") or []:
            if isinstance(msg, dict) and msg.get("role") in ("user", "assistant") and msg.get("content"):
                messages.append({"role": str(msg["role"]), "content": str(msg["content"])})
    messages.append({"role": "user", "content": text})
    body: dict[str, Any] = {"messages": messages}
    if session_id is not None:
        body["session_id"] = session_id
    with output.spinner("Thinking..."):
        data = client_mod.call(client, "POST", "/agent-tools/chat", body=body, timeout=120.0)
    flags.emit(data)


@agent_app.command("tools")
def tools(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """List registered agent tools with their enabled/auto-confirm state."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(client_mod.call(flags.client(), "GET", "/agent-tools"))


@agent_app.command("settings")
def settings(
    ctx: typer.Context,
    enable: Annotated[list[str] | None, typer.Option("--enable", help="Enable a tool (repeatable).")] = None,
    disable: Annotated[list[str] | None, typer.Option("--disable", help="Disable a tool (repeatable).")] = None,
    auto_confirm: Annotated[
        list[str] | None,
        typer.Option("--auto-confirm", help="Allow a write tool to execute without confirmation (repeatable)."),
    ] = None,
    no_auto_confirm: Annotated[
        list[str] | None,
        typer.Option("--no-auto-confirm", help="Remove a tool from the auto-confirm allowlist (repeatable)."),
    ] = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Show or update agent-tool settings: per-tool enable + auto-confirm allowlist.

    With no flags, prints the current settings. Tool names are validated by
    the API — unknown names are rejected with a usage error.
    """
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    _check_exclusive("tool", enable, disable, "--enable", "--disable")
    _check_exclusive("tool", auto_confirm, no_auto_confirm, "--auto-confirm", "--no-auto-confirm")
    client = flags.client()
    body: dict[str, Any] = {}
    enabled: dict[str, bool] = {}
    for name in enable or []:
        enabled[name] = True
    for name in disable or []:
        enabled[name] = False
    if enabled:
        body["enabled"] = enabled
    if auto_confirm or no_auto_confirm:
        # PUT replaces the whole allowlist — read-modify-write so removals
        # don't wipe the rest.
        current = client_mod.call(client, "GET", "/agent-tools/settings")
        existing = current.get("auto_confirm", []) if isinstance(current, dict) else []
        keep = [n for n in existing if n not in set(no_auto_confirm or [])]
        body["auto_confirm"] = keep + [n for n in auto_confirm or [] if n not in keep]
    if body:
        flags.emit(client_mod.call(client, "PUT", "/agent-tools/settings", body=body))
    else:
        flags.emit(client_mod.call(client, "GET", "/agent-tools/settings"))


@agent_app.command("actions")
def actions(
    ctx: typer.Context,
    status: Annotated[
        str | None,
        typer.Option("--status", "-s", help="Filter by status (pending|executed|rejected|failed|expired)."),
    ] = None,
    limit: Annotated[int, typer.Option("--limit", "-n", min=1, max=200, help="Max actions to return.")] = 50,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """List the write-action audit trail (pending confirmations + resolved writes)."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    params: dict[str, Any] = {"limit": limit}
    if status is not None:
        if status not in _ACTION_STATUSES:
            output.die(
                f"--status must be one of: {', '.join(_ACTION_STATUSES)}",
                output.EXIT_USAGE,
            )
        params["status"] = status
    flags.emit(client_mod.call(flags.client(), "GET", "/agent-tools/actions", params=params))


@agent_app.command("confirm")
def confirm(
    ctx: typer.Context,
    ids: Annotated[list[int], typer.Argument(help="Pending action id(s) to approve and execute.")],
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Approve and execute pending write actions (batch = one approval per id).

    This command IS the confirmation gesture — each id executes its staged
    write and reports independently in ``results``.
    """
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    if not ids:
        output.die("at least one action id is required", output.EXIT_USAGE)
    if len(ids) > _MAX_CONFIRM_BATCH:
        output.die(f"too many ids — the API accepts at most {_MAX_CONFIRM_BATCH} per call", output.EXIT_USAGE)
    flags.emit(client_mod.call(flags.client(), "POST", "/agent-tools/actions/confirm", body={"ids": ids}))


@agent_app.command("reject")
def reject(
    ctx: typer.Context,
    action_id: Annotated[int, typer.Argument(help="Pending action id to dismiss.")],
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Dismiss a pending write action (marks it rejected; the write never runs)."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(client_mod.call(flags.client(), "POST", f"/agent-tools/actions/{action_id}/reject"))
