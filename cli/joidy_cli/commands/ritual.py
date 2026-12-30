"""``joidy ritual`` — daily Startup and day-close ritual against ``/ritual``."""

from __future__ import annotations

import json as _json
from typing import Annotated, Any

import typer

from .. import client as client_mod
from .. import output
from ..options import ApiUrlOpt, Flags, JQOpt, JSONOpt, NoColorOpt, OutputOpt, TokenOpt, YesOpt

ritual_app = typer.Typer(help="Operate the daily Startup ritual and day-close workflow.", no_args_is_help=True)


@ritual_app.command("today")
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
    """Get today's ritual session state and applicable steps."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(client_mod.call(flags.client(), "GET", "/ritual/today"))


@ritual_app.command("shortlist")
def shortlist(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Get the AI/heuristic shortlist of candidate goals for today's ritual."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(client_mod.call(flags.client(), "GET", "/ritual/shortlist"))


@ritual_app.command("step")
def step(
    ctx: typer.Context,
    step_id: Annotated[str, typer.Argument(help="Step identifier (e.g. checkin, inbox, plan).")],
    data: Annotated[str | None, typer.Option("--data", help="Optional JSON object payload for the step.")] = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Record Startup ritual step progress."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    body: dict[str, Any] = {"step": step_id}
    if data is not None:
        try:
            parsed = _json.loads(data)
        except ValueError as exc:
            output.die(f"invalid --data JSON: {exc}", output.EXIT_USAGE)
        if not isinstance(parsed, dict):
            output.die("--data must be a JSON object", output.EXIT_USAGE)
        body["data"] = parsed
    flags.emit(client_mod.call(flags.client(), "POST", "/ritual/startup/step", body=body))


@ritual_app.command("complete")
def complete(
    ctx: typer.Context,
    primary_goal_id: Annotated[
        int | None, typer.Option("--primary", help="Primary goal ID for today (required in committed mode).")
    ] = None,
    plan_mode: Annotated[
        str,
        typer.Option(
            "--plan-mode",
            help="Startup plan mode: 'committed' requires --primary; 'open' completes without one "
            "(commit later via `joidy ritual plan`).",
        ),
    ] = "committed",
    secondary: Annotated[list[int] | None, typer.Option("--secondary", help="Secondary goal ID (repeatable).")] = None,
    light_task: Annotated[list[int] | None, typer.Option("--light-task", help="Light task ID (repeatable).")] = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Complete today's Startup ritual with a daily plan."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    if plan_mode not in ("committed", "open"):
        output.die(f"invalid --plan-mode {plan_mode!r}: expected 'committed' or 'open'", output.EXIT_USAGE)
    if plan_mode == "committed" and primary_goal_id is None:
        output.die("--primary is required for --plan-mode committed", output.EXIT_USAGE)
    body = {
        "plan": {
            "plan_mode": plan_mode,
            "primary_goal_id": primary_goal_id,
            "secondary_goal_ids": secondary or [],
            "light_task_ids": light_task or [],
        }
    }
    flags.emit(client_mod.call(flags.client(), "POST", "/ritual/startup/complete", body=body))


@ritual_app.command("plan")
def plan(
    ctx: typer.Context,
    primary_goal_id: Annotated[int, typer.Option("--primary", help="Primary goal ID to commit for today.")],
    secondary: Annotated[list[int] | None, typer.Option("--secondary", help="Secondary goal ID (repeatable).")] = None,
    light_task: Annotated[list[int] | None, typer.Option("--light-task", help="Light task ID (repeatable).")] = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Commit a plan on today's open-mode Startup (open → committed)."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    body = {
        "plan": {
            "primary_goal_id": primary_goal_id,
            "secondary_goal_ids": secondary or [],
            "light_task_ids": light_task or [],
        }
    }
    flags.emit(client_mod.call(flags.client(), "POST", "/ritual/startup/plan", body=body))


@ritual_app.command("skip")
def skip(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Skip today's Startup ritual."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(client_mod.call(flags.client(), "POST", "/ritual/startup/skip"))


@ritual_app.command("close")
def close(
    ctx: typer.Context,
    day: Annotated[str | None, typer.Option("--day", help="Optional past day YYYY-MM-DD (default: today).")] = None,
    retro: Annotated[str | None, typer.Option("--retro", help="Short end-of-day retrospective note.")] = None,
    carry_over: Annotated[
        list[int] | None, typer.Option("--carry-over", help="Goal ID to carry over (repeatable).")
    ] = None,
    drop: Annotated[list[int] | None, typer.Option("--drop", help="Goal ID to drop (repeatable).")] = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Close today's (or a past) ritual day."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    body: dict[str, Any] = {}
    if day is not None:
        body["day"] = day
    if retro is not None:
        body["retro_line"] = retro
    if carry_over is not None:
        body["carry_over_goal_ids"] = carry_over
    if drop is not None:
        body["dropped_goal_ids"] = drop
    flags.emit(client_mod.call(flags.client(), "POST", "/ritual/close", body=body))
