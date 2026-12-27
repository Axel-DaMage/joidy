"""``joidy calendar`` — calendar tasks and execution queue against ``/calendar``."""

from __future__ import annotations

import sys
from typing import Annotated, Any

import typer

from .. import client as client_mod
from .. import output
from ..options import ApiUrlOpt, Flags, JQOpt, JSONOpt, NoColorOpt, OutputOpt, TokenOpt, YesOpt

calendar_app = typer.Typer(
    help="List, create, edit, complete and delete calendar tasks (aliases: list, create, delete).",
    no_args_is_help=True,
)

PRIORITIES = ("LOW", "MEDIUM", "HIGH", "URGENT")


def _require_title(title: str | None) -> str:
    if title is not None:
        return title
    if sys.stdin.isatty():
        return typer.prompt("Task title")
    output.die("--title is required when stdin is not a TTY", output.EXIT_USAGE)
    raise AssertionError("unreachable")


@calendar_app.command("ls")
def ls(
    ctx: typer.Context,
    date: Annotated[str | None, typer.Option("--date", help="Exact date YYYY-MM-DD.")] = None,
    start: Annotated[str | None, typer.Option("--start", help="Range start YYYY-MM-DD.")] = None,
    end: Annotated[str | None, typer.Option("--end", help="Range end YYYY-MM-DD.")] = None,
    unscheduled: Annotated[bool, typer.Option("--unscheduled", help="Show only unscheduled tasks.")] = False,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """List calendar tasks."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    params: dict[str, Any] = {}
    if date:
        params["date"] = date
    if start:
        params["start"] = start
    if end:
        params["end"] = end
    if unscheduled:
        params["unscheduled"] = True
    flags.emit(client_mod.call(flags.client(), "GET", "/calendar/tasks", params=params or None))


@calendar_app.command("queue")
def queue(
    ctx: typer.Context,
    date: Annotated[str | None, typer.Option("--date", help="Date YYYY-MM-DD (default: today).")] = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """List open calendar tasks in execution-queue order."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    params = {"date": date} if date else None
    flags.emit(client_mod.call(flags.client(), "GET", "/calendar/tasks/execution-queue", params=params))


@calendar_app.command("new")
def new(
    ctx: typer.Context,
    title: Annotated[str | None, typer.Option("--title", "-t", help="Task title.")] = None,
    date: Annotated[
        str | None, typer.Option("--date", help="Scheduled date YYYY-MM-DD (omit for unscheduled).")
    ] = None,
    start_time: Annotated[str | None, typer.Option("--start-time", help="Start time HH:MM.")] = None,
    end_time: Annotated[str | None, typer.Option("--end-time", help="End time HH:MM.")] = None,
    priority: Annotated[str, typer.Option("--priority", help="LOW, MEDIUM, HIGH, or URGENT.")] = "MEDIUM",
    goal_id: Annotated[int | None, typer.Option("--goal-id", help="Linked goal ID.")] = None,
    description: Annotated[str | None, typer.Option("--description", "-d")] = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Create a calendar task."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    prio = priority.upper()
    if prio not in PRIORITIES:
        output.die(f"invalid --priority '{priority}' (allowed: {', '.join(PRIORITIES)})", output.EXIT_USAGE)
    body: dict[str, Any] = {"title": _require_title(title), "priority": prio}
    if date is not None:
        body["date"] = date
    if start_time is not None:
        body["start_time"] = start_time
    if end_time is not None:
        body["end_time"] = end_time
    if goal_id is not None:
        body["goal_id"] = goal_id
    if description is not None:
        body["description"] = description
    flags.emit(client_mod.call(flags.client(), "POST", "/calendar/tasks", body=body))


@calendar_app.command("edit")
def edit(
    ctx: typer.Context,
    task_id: Annotated[int, typer.Argument(help="Calendar task ID.")],
    title: Annotated[str | None, typer.Option("--title", "-t")] = None,
    date: Annotated[str | None, typer.Option("--date", help="YYYY-MM-DD.")] = None,
    start_time: Annotated[str | None, typer.Option("--start-time", help="HH:MM.")] = None,
    end_time: Annotated[str | None, typer.Option("--end-time", help="HH:MM.")] = None,
    priority: Annotated[str | None, typer.Option("--priority", help="LOW, MEDIUM, HIGH, or URGENT.")] = None,
    done: Annotated[bool | None, typer.Option("--done/--undone")] = None,
    description: Annotated[str | None, typer.Option("--description", "-d")] = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Update a calendar task."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    body: dict[str, Any] = {}
    if title is not None:
        body["title"] = title
    if date is not None:
        body["date"] = date
    if start_time is not None:
        body["start_time"] = start_time
    if end_time is not None:
        body["end_time"] = end_time
    if priority is not None:
        prio = priority.upper()
        if prio not in PRIORITIES:
            output.die(f"invalid --priority '{priority}' (allowed: {', '.join(PRIORITIES)})", output.EXIT_USAGE)
        body["priority"] = prio
    if done is not None:
        body["done"] = done
    if description is not None:
        body["description"] = description
    if not body:
        output.die("nothing to update — pass at least one field flag", output.EXIT_USAGE)
    flags.emit(client_mod.call(flags.client(), "PATCH", f"/calendar/tasks/{task_id}", body=body))


@calendar_app.command("done")
def done_cmd(
    ctx: typer.Context,
    task_id: Annotated[int, typer.Argument(help="Calendar task ID.")],
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Toggle a calendar task's done state."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(client_mod.call(flags.client(), "POST", f"/calendar/tasks/{task_id}/done"))


@calendar_app.command("rm")
def rm(
    ctx: typer.Context,
    task_id: Annotated[int, typer.Argument(help="Calendar task ID.")],
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Delete a calendar task (asks for confirmation unless --yes)."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    output.confirm(f"Delete calendar task {task_id}?", yes=flags.yes)
    client_mod.call(flags.client(), "DELETE", f"/calendar/tasks/{task_id}")
    flags.emit({"status": "deleted", "id": task_id})


@calendar_app.command("metrics")
def metrics(
    ctx: typer.Context,
    start: Annotated[str | None, typer.Option("--start", help="Range start YYYY-MM-DD.")] = None,
    end: Annotated[str | None, typer.Option("--end", help="Range end YYYY-MM-DD.")] = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Fetch per-day calendar completion metrics."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    params: dict[str, Any] = {}
    if start:
        params["start"] = start
    if end:
        params["end"] = end
    flags.emit(client_mod.call(flags.client(), "GET", "/calendar/day-metrics", params=params or None))


calendar_app.command("list", hidden=True)(ls)
calendar_app.command("create", hidden=True)(new)
calendar_app.command("delete", hidden=True)(rm)
