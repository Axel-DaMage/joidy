"""``joidy focus`` — Focus Mode v2 sessions and rules against ``/focus``."""

from __future__ import annotations

import uuid
from typing import Annotated, Any

import typer

from .. import client as client_mod
from ..options import ApiUrlOpt, Flags, JQOpt, JSONOpt, NoColorOpt, OutputOpt, TokenOpt, YesOpt

focus_app = typer.Typer(help="Manage Focus Mode sessions, stats, and distraction rules.", no_args_is_help=True)


@focus_app.command("ls")
def ls(
    ctx: typer.Context,
    limit: Annotated[int, typer.Option("--limit", min=1, max=200)] = 50,
    offset: Annotated[int, typer.Option("--offset", min=0)] = 0,
    updated_since: Annotated[
        str | None,
        typer.Option(
            "--updated-since",
            help="Incremental sync cursor (ISO-8601, inclusive): only sessions changed since then, oldest first.",
        ),
    ] = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """List focus sessions (newest first; ``--updated-since`` switches to the incremental sync pull)."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    params: dict[str, Any] = {"limit": limit, "offset": offset}
    if updated_since is not None:
        params["updated_since"] = updated_since
    flags.emit(client_mod.call(flags.client(), "GET", "/focus/sessions", params=params))


@focus_app.command("start")
def start(
    ctx: typer.Context,
    minutes: Annotated[int, typer.Option("--minutes", "-m", min=1, max=1440, help="Planned duration in minutes.")] = 25,
    note_id: Annotated[int | None, typer.Option("--note-id", help="Optional linked note ID.")] = None,
    concept_id: Annotated[
        int | None,
        typer.Option("--concept-id", help="Optional Learning Paths concept ID the session earns study evidence for."),
    ] = None,
    client_session_id: Annotated[
        str | None, typer.Option("--client-id", help="Idempotency key (auto-generated if omitted).")
    ] = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Start a focus session."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    body: dict[str, Any] = {
        "client_session_id": client_session_id or str(uuid.uuid4()),
        "planned_minutes": minutes,
    }
    if note_id is not None:
        body["note_id"] = note_id
    if concept_id is not None:
        body["concept_id"] = concept_id
    flags.emit(client_mod.call(flags.client(), "POST", "/focus/sessions", body=body))


@focus_app.command("event")
def event(
    ctx: typer.Context,
    session_id: Annotated[int, typer.Argument(help="Focus session ID.")],
    event_type: Annotated[str, typer.Option("--type", "-t", help="Event type (e.g. distraction, return, heartbeat).")],
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Record a focus session event."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(
        client_mod.call(flags.client(), "POST", f"/focus/sessions/{session_id}/events", body={"type": event_type})
    )


@focus_app.command("finish")
def finish(
    ctx: typer.Context,
    session_id: Annotated[int, typer.Argument(help="Focus session ID.")],
    elapsed_seconds: Annotated[int, typer.Option("--elapsed", "-e", min=0, help="Elapsed seconds.")],
    status: Annotated[
        str, typer.Option("--status", "-s", help="Final status (e.g. completed, aborted).")
    ] = "completed",
    pomodoros_done: Annotated[int | None, typer.Option("--pomodoros", min=0)] = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Finish a focus session."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    body: dict[str, Any] = {"status": status, "elapsed_seconds": elapsed_seconds}
    if pomodoros_done is not None:
        body["pomodoros_done"] = pomodoros_done
    flags.emit(client_mod.call(flags.client(), "POST", f"/focus/sessions/{session_id}/finish", body=body))


@focus_app.command("stats")
def stats(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Show aggregated Focus Mode statistics."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(client_mod.call(flags.client(), "GET", "/focus/stats"))


@focus_app.command("rules")
def rules(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Show the current Focus Mode distraction ruleset."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(client_mod.call(flags.client(), "GET", "/focus/rules"))


focus_app.command("list", hidden=True)(ls)
