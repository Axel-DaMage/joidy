"""``joidy planning`` — daily goal planning assignments against ``/planning``."""

from __future__ import annotations

from typing import Annotated

import typer

from .. import client as client_mod
from ..options import ApiUrlOpt, Flags, JQOpt, JSONOpt, NoColorOpt, OutputOpt, TokenOpt, YesOpt

planning_app = typer.Typer(help="Read and set daily goal planning assignments.", no_args_is_help=True)


@planning_app.command("get")
def get_assignments(
    ctx: typer.Context,
    date: Annotated[str, typer.Option("--date", "-d", help="Date YYYY-MM-DD.")],
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Get goal assignments for a date."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(client_mod.call(flags.client(), "GET", "/planning/assignments", params={"date": date}))


@planning_app.command("set")
def set_assignments(
    ctx: typer.Context,
    date: Annotated[str, typer.Option("--date", "-d", help="Date YYYY-MM-DD.")],
    goal_id: Annotated[
        list[int] | None, typer.Option("--goal-id", "-g", help="Goal ID to assign (repeatable).")
    ] = None,
    mirror_calendar: Annotated[
        bool,
        typer.Option("--mirror-calendar/--no-mirror-calendar", help="Mirror assignments into calendar tasks."),
    ] = True,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Replace goal assignments for a date."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    body = {"date": date, "goal_ids": goal_id or [], "create_calendar_task": mirror_calendar}
    flags.emit(client_mod.call(flags.client(), "POST", "/planning/assignments", body=body))
