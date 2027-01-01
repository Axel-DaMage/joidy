"""``joidy ai`` — AI chat, classification, clustering, daily recap and usage against ``/ai``."""

from __future__ import annotations

import sys
from typing import Annotated, Any

import typer

from .. import client as client_mod
from .. import output
from ..options import ApiUrlOpt, Flags, JQOpt, JSONOpt, NoColorOpt, OutputOpt, TokenOpt, YesOpt

ai_app = typer.Typer(
    help="Chat with Joidy AI, classify notes, cluster embeddings, and inspect AI usage.",
    no_args_is_help=True,
)


def _read_text(value: str | None, *, flag_name: str) -> str:
    if value == "-":
        return sys.stdin.read()
    if value is not None:
        return value
    if output.is_interactive():
        return typer.prompt(flag_name.lstrip("-").capitalize())
    output.die(f"{flag_name} is required in non-interactive mode", output.EXIT_USAGE)
    raise AssertionError("unreachable")


@ai_app.command("chat")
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
    """Send a chat message to the RAG-backed AI assistant."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    text = _read_text(prompt, flag_name="prompt")
    client = flags.client()
    messages: list[dict[str, str]] = []
    if session_id is not None:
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
        data = client_mod.call(client, "POST", "/ai/chat", body=body)
    flags.emit(data)


@ai_app.command("history")
def history(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Show the most recent persisted AI chat session."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(client_mod.call(flags.client(), "GET", "/ai/chat/history"))


@ai_app.command("clear-history")
def clear_history(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Clear all persisted AI chat sessions (asks for confirmation unless --yes)."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    output.confirm("Clear ALL AI chat history?", yes=flags.yes)
    result = client_mod.call(flags.client(), "DELETE", "/ai/chat/history")
    flags.emit(result if result is not None else {"status": "cleared"})


@ai_app.command("classify")
def classify(
    ctx: typer.Context,
    note_id: Annotated[int, typer.Option("--note-id", help="Target note ID.")],
    content: Annotated[str | None, typer.Option("--content", "-c", help="Note text; '-' reads from stdin.")] = None,
    tag: Annotated[list[str] | None, typer.Option("--tag", help="Existing tag (repeatable).")] = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Suggest tags for a note via the AI classifier."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    body = {
        "note_id": note_id,
        "content": _read_text(content, flag_name="--content"),
        "existing_tags": tag or [],
    }
    flags.emit(client_mod.call(flags.client(), "POST", "/ai/classify", body=body))


@ai_app.command("cluster")
def cluster(
    ctx: typer.Context,
    eps: Annotated[float, typer.Option("--eps", help="DBSCAN distance threshold (0 < eps <= 2).")] = 0.3,
    min_samples: Annotated[int, typer.Option("--min-samples", min=1, max=200)] = 3,
    max_notes: Annotated[int, typer.Option("--max-notes", min=1, max=2000)] = 500,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Cluster notes by semantic similarity."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    params = {"eps": eps, "min_samples": min_samples, "max_notes": max_notes}
    flags.emit(client_mod.call(flags.client(), "POST", "/ai/cluster", params=params))


@ai_app.command("daily-recap")
def daily_recap(
    ctx: typer.Context,
    date: Annotated[str | None, typer.Option("--date", help="Target date YYYY-MM-DD (default: today).")] = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Generate an AI daily recap from the day's activity."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    params = {"target_date": date} if date else None
    flags.emit(client_mod.call(flags.client(), "POST", "/ai/daily-recap", params=params))


@ai_app.command("usage")
def usage(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Show AI service health status and monthly token/cost usage."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(client_mod.call(flags.client(), "GET", "/ai/usage"))


ai_app.command("status", hidden=True)(usage)


# ── Agent memory (#2551) ────────────────────────────────────────────────────
# CRUD for the agent's long-term memory store via /ai/memories — list, add,
# edit, forget (single/bulk), export, per-category toggles and opt-in note
# distillation.

memory_app = typer.Typer(
    help="Inspect and manage the agent's long-term memories (view, add, edit, forget, export).",
    no_args_is_help=True,
)
ai_app.add_typer(memory_app, name="memory")

_MEMORY_KINDS = ("fact", "preference", "commitment", "person")


def _validate_kind(kind: str, flag_name: str) -> str:
    if kind not in _MEMORY_KINDS:
        output.die(
            f"{flag_name} must be one of: {', '.join(_MEMORY_KINDS)}",
            output.EXIT_USAGE,
        )
    return kind


@memory_app.command("ls")
def memory_ls(
    ctx: typer.Context,
    kind: Annotated[
        str | None, typer.Option("--kind", help="Filter by kind (fact|preference|commitment|person).")
    ] = None,
    include_expired: Annotated[bool, typer.Option("--include-expired", help="Also list expired memories.")] = False,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """List the agent's memories and memory-control settings."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    params: dict[str, Any] = {}
    if kind is not None:
        params["kind"] = _validate_kind(kind, "--kind")
    if include_expired:
        params["include_expired"] = "true"
    flags.emit(client_mod.call(flags.client(), "GET", "/ai/memories", params=params))


@memory_app.command("add")
def memory_add(
    ctx: typer.Context,
    kind: Annotated[str, typer.Option("--kind", help="Memory kind: fact|preference|commitment|person.")],
    content: Annotated[str | None, typer.Option("--content", "-c", help="Memory text; '-' reads from stdin.")] = None,
    expires_at: Annotated[
        str | None, typer.Option("--expires-at", help="Optional expiry (ISO 8601, e.g. 2026-03-01T00:00:00).")
    ] = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Store a memory manually (source 'manual'). Content is secret-redacted server-side."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    body: dict[str, Any] = {
        "kind": _validate_kind(kind, "--kind"),
        "content": _read_text(content, flag_name="--content"),
    }
    if expires_at:
        body["expires_at"] = expires_at
    flags.emit(client_mod.call(flags.client(), "POST", "/ai/memories", body=body))


@memory_app.command("edit")
def memory_edit(
    ctx: typer.Context,
    memory_id: Annotated[int, typer.Argument(help="Memory id.")],
    kind: Annotated[str | None, typer.Option("--kind", help="New kind.")] = None,
    content: Annotated[str | None, typer.Option("--content", "-c", help="New content; '-' reads from stdin.")] = None,
    expires_at: Annotated[str | None, typer.Option("--expires-at", help="New expiry (ISO 8601).")] = None,
    clear_expires: Annotated[bool, typer.Option("--clear-expires", help="Remove the expiry.")] = False,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Edit a memory's content, kind or expiry."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    body: dict[str, Any] = {}
    if kind is not None:
        body["kind"] = _validate_kind(kind, "--kind")
    if content is not None:
        body["content"] = _read_text(content, flag_name="--content")
    if expires_at is not None:
        body["expires_at"] = expires_at
    if clear_expires:
        body["clear_expires_at"] = True
    if not body:
        output.die("nothing to update — pass --kind, --content, --expires-at or --clear-expires", output.EXIT_USAGE)
    flags.emit(client_mod.call(flags.client(), "PATCH", f"/ai/memories/{memory_id}", body=body))


@memory_app.command("rm")
def memory_rm(
    ctx: typer.Context,
    memory_id: Annotated[int, typer.Argument(help="Memory id.")],
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Forget a single memory (asks for confirmation unless --yes)."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    output.confirm(f"Forget memory {memory_id}?", yes=flags.yes)
    result = client_mod.call(flags.client(), "DELETE", f"/ai/memories/{memory_id}")
    flags.emit(result if result is not None else {"status": "deleted", "id": memory_id})


@memory_app.command("clear")
def memory_clear(
    ctx: typer.Context,
    kind: Annotated[str | None, typer.Option("--kind", help="Only clear one kind.")] = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Forget ALL memories (asks for confirmation unless --yes)."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    params: dict[str, Any] = {}
    if kind is not None:
        params["kind"] = _validate_kind(kind, "--kind")
    output.confirm("Forget ALL agent memories?" if kind is None else f"Forget all '{kind}' memories?", yes=flags.yes)
    flags.emit(client_mod.call(flags.client(), "DELETE", "/ai/memories", params=params))


@memory_app.command("export")
def memory_export(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Export every memory (including expired) plus settings as JSON."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(client_mod.call(flags.client(), "GET", "/ai/memories/export"))


@memory_app.command("settings")
def memory_settings(
    ctx: typer.Context,
    enable: Annotated[bool, typer.Option("--enable", help="Turn the memory master switch ON.")] = False,
    disable: Annotated[bool, typer.Option("--disable", help="Turn the memory master switch OFF.")] = False,
    extract: Annotated[bool, typer.Option("--extract", help="Turn auto-extraction ON.")] = False,
    no_extract: Annotated[bool, typer.Option("--no-extract", help="Turn auto-extraction OFF.")] = False,
    enable_category: Annotated[
        list[str] | None, typer.Option("--enable-category", help="Enable a kind (repeatable).")
    ] = None,
    disable_category: Annotated[
        list[str] | None, typer.Option("--disable-category", help="Disable a kind (repeatable).")
    ] = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Show or update memory controls: master switch, extraction, per-kind toggles.

    With no flags, prints the current settings.
    """
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    body: dict[str, Any] = {}
    if enable and disable:
        output.die("--enable and --disable are mutually exclusive", output.EXIT_USAGE)
    if extract and no_extract:
        output.die("--extract and --no-extract are mutually exclusive", output.EXIT_USAGE)
    if enable:
        body["enabled"] = True
    elif disable:
        body["enabled"] = False
    if extract:
        body["extraction_enabled"] = True
    elif no_extract:
        body["extraction_enabled"] = False
    categories: dict[str, bool] = {}
    for k in enable_category or []:
        categories[_validate_kind(k, "--enable-category")] = True
    for k in disable_category or []:
        categories[_validate_kind(k, "--disable-category")] = False
    if categories:
        body["categories"] = categories
    if body:
        flags.emit(client_mod.call(flags.client(), "PUT", "/ai/memories/settings", body=body))
    else:
        data = client_mod.call(flags.client(), "GET", "/ai/memories")
        flags.emit({"settings": data.get("settings") if isinstance(data, dict) else data})


@memory_app.command("distill")
def memory_distill(
    ctx: typer.Context,
    note_id: Annotated[int, typer.Option("--note-id", help="Note id to distill into memories.")],
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Opt-in: distill a note's content into typed agent memories via the AI extractor."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(client_mod.call(flags.client(), "POST", "/ai/memories/distill", body={"note_id": note_id}))
