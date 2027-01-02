"""``joidy mood`` — daily mood tracking against ``/mood``."""

from __future__ import annotations

from typing import Annotated, Any

import typer

from .. import client as client_mod
from ..options import ApiUrlOpt, Flags, JQOpt, JSONOpt, NoColorOpt, OutputOpt, TokenOpt, YesOpt

mood_app = typer.Typer(help="Log and inspect daily mood entries.", no_args_is_help=True)


@mood_app.command("today")
def today(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Get today's mood entry (or null if not logged yet)."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(client_mod.call(flags.client(), "GET", "/mood/today"))


@mood_app.command("log")
def log(
    ctx: typer.Context,
    score: Annotated[int, typer.Argument(min=1, max=5, help="Mood score 1-5.")],
    note: Annotated[str | None, typer.Option("--note", "-n", help="Optional mood note.")] = None,
    client_request_id: Annotated[
        str | None,
        typer.Option(
            "--client-request-id",
            help="Idempotency key (UUID): retrying with the same key replays the first response.",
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
    """Create or update today's mood entry."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    body: dict[str, Any] = {"score": score}
    if note is not None:
        body["note"] = note
    if client_request_id is not None:
        body["client_request_id"] = client_request_id
    flags.emit(client_mod.call(flags.client(), "POST", "/mood/", body=body))


@mood_app.command("history")
def history(
    ctx: typer.Context,
    days: Annotated[int, typer.Option("--days", min=1, max=366)] = 30,
    updated_since: Annotated[
        str | None,
        typer.Option(
            "--updated-since",
            help="Incremental sync cursor (ISO-8601, inclusive); when set, --days is ignored server-side.",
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
    """Show mood history for the last N days (or since a sync cursor)."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    params: dict[str, Any] = {"days": days}
    if updated_since is not None:
        params["updated_since"] = updated_since
    flags.emit(client_mod.call(flags.client(), "GET", "/mood/history", params=params))


@mood_app.command("stats")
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
    """Show mood averages, streak, and note correlation."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(client_mod.call(flags.client(), "GET", "/mood/stats"))


mood_app.command("set", hidden=True)(log)
