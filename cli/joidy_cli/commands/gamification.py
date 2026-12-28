"""``joidy gamification`` — XP, levels, plant stage, streaks, pomodoros and achievements."""

from __future__ import annotations

import uuid
from typing import Annotated

import typer

from .. import client as client_mod
from ..options import ApiUrlOpt, Flags, JQOpt, JSONOpt, NoColorOpt, OutputOpt, TokenOpt, YesOpt

gamification_app = typer.Typer(
    help="Inspect XP, level, plant stage, streak freezes, pomodoros, and achievements.",
    no_args_is_help=True,
)


@gamification_app.command("status")
def status(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Show total XP, level, plant stage, and global streak state."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(client_mod.call(flags.client(), "GET", "/gamification/stats"))


@gamification_app.command("xp")
def xp(
    ctx: typer.Context,
    limit: Annotated[int, typer.Option("--limit", min=1, max=500, help="Number of recent XP events.")] = 20,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """List recent XP events."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(client_mod.call(flags.client(), "GET", "/gamification/recent-events", params={"limit": limit}))


@gamification_app.command("history")
def history(
    ctx: typer.Context,
    days: Annotated[int, typer.Option("--days", min=1, max=365)] = 30,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Show daily XP / global streak history."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(client_mod.call(flags.client(), "GET", "/gamification/streak-history", params={"days": days}))


@gamification_app.command("ping")
def ping(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Record daily activity ping (awards daily XP once per day)."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(client_mod.call(flags.client(), "POST", "/gamification/ping"))


@gamification_app.command("pomodoro")
def pomodoro(
    ctx: typer.Context,
    minutes: Annotated[int, typer.Option("--minutes", "-m", min=1, max=600, help="Completed session duration.")] = 25,
    pomodoro_id: Annotated[
        str | None, typer.Option("--id", help="Idempotency key (auto-generated if omitted).")
    ] = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Record a completed pomodoro session."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    body = {"duration_minutes": minutes, "pomodoro_id": pomodoro_id or str(uuid.uuid4())}
    flags.emit(client_mod.call(flags.client(), "POST", "/gamification/pomodoro", body=body))


@gamification_app.command("freeze")
def freeze(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Spend one global streak freeze for today."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(client_mod.call(flags.client(), "POST", "/gamification/streak/freeze"))


@gamification_app.command("achievements")
def achievements(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """List unlocked achievements."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(client_mod.call(flags.client(), "GET", "/achievements/"))


@gamification_app.command("unlock")
def unlock(
    ctx: typer.Context,
    achievement_key: Annotated[str, typer.Argument(help="Achievement catalog key.")],
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Attempt to unlock an achievement key (idempotent)."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(
        client_mod.call(flags.client(), "POST", "/achievements/unlock", body={"achievement_key": achievement_key})
    )


gamification_app.command("stats", hidden=True)(status)
