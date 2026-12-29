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
