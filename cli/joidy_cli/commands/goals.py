"""``joidy goals`` — goal management against ``/goals``.

Temporality goals (DAILY/WEEKLY/MONTHLY/ANNUAL) are stored as one row per
period *instance*: ``joidy goals done <id>`` completes the current period
instance, and the API spawns the next instance automatically for
ROLLOVER/SNOWBALL fail configs.
"""

from __future__ import annotations

import sys
from typing import Annotated

import typer

from .. import client as client_mod
from .. import output
from ..options import ApiUrlOpt, Flags, JQOpt, JSONOpt, NoColorOpt, OutputOpt, TokenOpt, YesOpt

goals_app = typer.Typer(
    help="Create, list, edit, complete, pause, fail and day-check goals "
    "(aliases: list, create, complete, check-in, delete).",
    no_args_is_help=True,
)

TEMPORALITIES = ["ONEOFF", "DAILY", "WEEKLY", "MONTHLY", "ANNUAL"]
CONTEXTS = ["ANY", "MORNING", "NIGHT"]
MEASUREMENTS = ["COUNT", "BOOLEAN", "PERCENT"]
FAIL_CONFIGS = ["STATIC", "ROLLOVER", "SNOWBALL"]
STATES = ["INBOX", "ACTIVE", "COMPLETED", "FAILED", "PAUSED", "CANCELLED"]


def _choice(name: str, value: str | None, allowed: list[str]) -> str | None:
    if value is None:
        return None
    v = value.upper()
    if v not in allowed:
        output.die(f"invalid --{name} '{value}' (allowed: {', '.join(allowed)})", output.EXIT_USAGE)
    return v


def _require_title(title: str | None) -> str:
    if title is not None:
        return title
    if output.is_interactive():
        return typer.prompt("Title")
    output.die("--title is required in non-interactive mode", output.EXIT_USAGE)
    raise AssertionError("unreachable")


@goals_app.command("ls")
def ls(
    ctx: typer.Context,
    state: Annotated[str | None, typer.Option("--state", help=f"Filter by state: {', '.join(STATES)}.")] = None,
    context: Annotated[str | None, typer.Option("--context", help=f"Filter by context: {', '.join(CONTEXTS)}.")] = None,
    limit: Annotated[int, typer.Option("--limit", min=1, max=1000)] = 100,
    skip: Annotated[int, typer.Option("--skip", min=0)] = 0,
    updated_since: Annotated[
        str | None,
        typer.Option(
            "--updated-since",
            help="Incremental sync cursor (ISO-8601, inclusive): only goals changed since then, oldest first.",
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
    """List goals. ACTIVE rows are the current period instances."""
    flags = Flags.make(
        ctx,
        json=json,
        output_format=output_format,
        jq=jq,
        yes=yes,
        no_color=no_color,
        api_url=api_url,
        token=token,
    )
    params: dict = {"limit": limit, "skip": skip}
    if state:
        params["state"] = _choice("state", state, STATES)
    if context:
        params["context"] = _choice("context", context, CONTEXTS)
    if updated_since:
        params["updated_since"] = updated_since
    flags.emit(client_mod.call(flags.client(), "GET", "/goals/", params=params))


@goals_app.command("new")
def new(
    ctx: typer.Context,
    title: Annotated[str | None, typer.Option("--title", "-t", help="Goal title.")] = None,
    description: Annotated[str | None, typer.Option("--description", "-d")] = None,
    temporality: Annotated[
        str, typer.Option("--temporality", help=f"Period type: {', '.join(TEMPORALITIES)}.")
    ] = "ONEOFF",
    context: Annotated[str, typer.Option("--context", help=f"Energy slot: {', '.join(CONTEXTS)}.")] = "ANY",
    measurement: Annotated[
        str, typer.Option("--measurement", help=f"Progress type: {', '.join(MEASUREMENTS)}.")
    ] = "COUNT",
    target: Annotated[float, typer.Option("--target", help="Target value for the period.")] = 1.0,
    fail_config: Annotated[
        str, typer.Option("--fail-config", help=f"On expiry: {', '.join(FAIL_CONFIGS)}.")
    ] = "STATIC",
    priority: Annotated[int, typer.Option("--priority", help="Higher floats to the top (0-99).")] = 0,
    note_id: Annotated[int | None, typer.Option("--note-id", help="Link an existing note.")] = None,
    tag_id: Annotated[
        int | None, typer.Option("--tag-id", help="Link a tag (COUNT goals measure tagged notes).")
    ] = None,
    parent_id: Annotated[int | None, typer.Option("--parent-id", help="Parent goal ID.")] = None,
    client_request_id: Annotated[
        str | None,
        typer.Option(
            "--client-request-id",
            help="Idempotency key (UUID): retrying with the same key replays the first response, no duplicate.",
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
    """Create a goal. Temporality goals create the current period instance."""
    flags = Flags.make(
        ctx,
        json=json,
        output_format=output_format,
        jq=jq,
        yes=yes,
        no_color=no_color,
        api_url=api_url,
        token=token,
    )
    body: dict = {
        "title": _require_title(title),
        "temporality": _choice("temporality", temporality, TEMPORALITIES),
        "context": _choice("context", context, CONTEXTS),
        "measurement_type": _choice("measurement", measurement, MEASUREMENTS),
        "target_value": target,
        "fail_config": _choice("fail-config", fail_config, FAIL_CONFIGS),
        "priority": priority,
    }
    if description is not None:
        body["description"] = description
    if note_id is not None:
        body["note_id"] = note_id
    if tag_id is not None:
        body["tag_id"] = tag_id
    if parent_id is not None:
        body["parent_id"] = parent_id
    if client_request_id is not None:
        body["client_request_id"] = client_request_id
    flags.emit(client_mod.call(flags.client(), "POST", "/goals/", body=body))


@goals_app.command("get")
def get(
    ctx: typer.Context,
    goal_id: Annotated[int, typer.Argument(help="Goal ID.")],
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Fetch a single goal (period instance) by ID."""
    flags = Flags.make(
        ctx,
        json=json,
        output_format=output_format,
        jq=jq,
        yes=yes,
        no_color=no_color,
        api_url=api_url,
        token=token,
    )
    flags.emit(client_mod.call(flags.client(), "GET", f"/goals/{goal_id}"))


@goals_app.command("edit")
def edit(
    ctx: typer.Context,
    goal_id: Annotated[int, typer.Argument(help="Goal ID.")],
    title: Annotated[str | None, typer.Option("--title", "-t", help="New goal title.")] = None,
    description: Annotated[str | None, typer.Option("--description", "-d", help="New description.")] = None,
    temporality: Annotated[
        str | None, typer.Option("--temporality", help=f"Period type: {', '.join(TEMPORALITIES)}.")
    ] = None,
    context: Annotated[str | None, typer.Option("--context", help=f"Energy slot: {', '.join(CONTEXTS)}.")] = None,
    measurement: Annotated[
        str | None, typer.Option("--measurement", help=f"Progress type: {', '.join(MEASUREMENTS)}.")
    ] = None,
    target: Annotated[float | None, typer.Option("--target", help="Target value.")] = None,
    fail_config: Annotated[
        str | None, typer.Option("--fail-config", help=f"On expiry: {', '.join(FAIL_CONFIGS)}.")
    ] = None,
    priority: Annotated[int | None, typer.Option("--priority", help="Priority (0-99).")] = None,
    note_id: Annotated[int | None, typer.Option("--note-id", help="Linked note ID.")] = None,
    tag_id: Annotated[int | None, typer.Option("--tag-id", help="Linked tag ID.")] = None,
    parent_id: Annotated[int | None, typer.Option("--parent-id", help="Parent goal ID.")] = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Update an existing goal."""
    flags = Flags.make(
        ctx,
        json=json,
        output_format=output_format,
        jq=jq,
        yes=yes,
        no_color=no_color,
        api_url=api_url,
        token=token,
    )
    body: dict = {}
    if title is not None:
        body["title"] = title
    if description is not None:
        body["description"] = description
    if temporality is not None:
        body["temporality"] = _choice("temporality", temporality, TEMPORALITIES)
    if context is not None:
        body["context"] = _choice("context", context, CONTEXTS)
    if measurement is not None:
        body["measurement_type"] = _choice("measurement", measurement, MEASUREMENTS)
    if target is not None:
        body["target_value"] = target
    if fail_config is not None:
        body["fail_config"] = _choice("fail-config", fail_config, FAIL_CONFIGS)
    if priority is not None:
        body["priority"] = priority
    if note_id is not None:
        body["note_id"] = note_id
    if tag_id is not None:
        body["tag_id"] = tag_id
    if parent_id is not None:
        body["parent_id"] = parent_id
    if not body:
        output.die("nothing to update — pass at least one field flag", output.EXIT_USAGE)
    flags.emit(client_mod.call(flags.client(), "PUT", f"/goals/{goal_id}", body=body))


@goals_app.command("done")
def done(
    ctx: typer.Context,
    goal_id: Annotated[int, typer.Argument(help="Goal ID (the current period instance).")],
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Mark a goal complete. For temporality goals this completes the current period instance."""
    flags = Flags.make(
        ctx,
        json=json,
        output_format=output_format,
        jq=jq,
        yes=yes,
        no_color=no_color,
        api_url=api_url,
        token=token,
    )
    flags.emit(client_mod.call(flags.client(), "POST", f"/goals/{goal_id}/complete"))


@goals_app.command("fail")
def fail(
    ctx: typer.Context,
    goal_id: Annotated[int, typer.Argument(help="Goal ID (the current period instance).")],
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Mark the current period instance as failed."""
    flags = Flags.make(
        ctx,
        json=json,
        output_format=output_format,
        jq=jq,
        yes=yes,
        no_color=no_color,
        api_url=api_url,
        token=token,
    )
    flags.emit(client_mod.call(flags.client(), "POST", f"/goals/{goal_id}/fail"))


@goals_app.command("pause")
def pause(
    ctx: typer.Context,
    goal_id: Annotated[int, typer.Argument(help="Goal ID.")],
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Pause an active goal (ACTIVE -> PAUSED)."""
    flags = Flags.make(
        ctx,
        json=json,
        output_format=output_format,
        jq=jq,
        yes=yes,
        no_color=no_color,
        api_url=api_url,
        token=token,
    )
    flags.emit(client_mod.call(flags.client(), "POST", f"/goals/{goal_id}/pause"))


@goals_app.command("resume")
def resume(
    ctx: typer.Context,
    goal_id: Annotated[int, typer.Argument(help="Goal ID.")],
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Resume a paused goal (PAUSED -> ACTIVE)."""
    flags = Flags.make(
        ctx,
        json=json,
        output_format=output_format,
        jq=jq,
        yes=yes,
        no_color=no_color,
        api_url=api_url,
        token=token,
    )
    flags.emit(client_mod.call(flags.client(), "POST", f"/goals/{goal_id}/resume"))


@goals_app.command("streak")
def streak(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Show the current goal completion streak."""
    flags = Flags.make(
        ctx,
        json=json,
        output_format=output_format,
        jq=jq,
        yes=yes,
        no_color=no_color,
        api_url=api_url,
        token=token,
    )
    flags.emit(client_mod.call(flags.client(), "GET", "/goals/streak"))


@goals_app.command("queue")
def queue(
    ctx: typer.Context,
    context: Annotated[str, typer.Option("--context", help="Execution context: auto, morning, or night.")] = "auto",
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """List active goals ordered for execution mode."""
    flags = Flags.make(
        ctx,
        json=json,
        output_format=output_format,
        jq=jq,
        yes=yes,
        no_color=no_color,
        api_url=api_url,
        token=token,
    )
    ctx_val = context.lower()
    if ctx_val not in ("auto", "morning", "night"):
        output.die(f"invalid --context '{context}' (allowed: auto, morning, night)", output.EXIT_USAGE)
    flags.emit(client_mod.call(flags.client(), "GET", "/goals/execution-queue", params={"context": ctx_val}))


DAY_CHECK_SOURCES = ["manual", "ritual", "system"]


@goals_app.command("checkin")
def checkin(
    ctx: typer.Context,
    goal_id: Annotated[int, typer.Argument(help="Goal ID.")],
    date: Annotated[str | None, typer.Option("--date", help="Local day key YYYY-MM-DD (default: today).")] = None,
    source: Annotated[str, typer.Option("--source", help=f"Check origin: {', '.join(DAY_CHECK_SOURCES)}.")] = "manual",
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Check off a goal for today (or --date). Idempotent per goal+day (#2518).

    A daily acknowledgment only — it does not change progress or goal state.
    """
    flags = Flags.make(
        ctx,
        json=json,
        output_format=output_format,
        jq=jq,
        yes=yes,
        no_color=no_color,
        api_url=api_url,
        token=token,
    )
    source = source.lower()
    if source not in DAY_CHECK_SOURCES:
        output.die(f"invalid --source '{source}' (allowed: {', '.join(DAY_CHECK_SOURCES)})", output.EXIT_USAGE)
    body: dict = {"source": source}
    if date is not None:
        body["check_date"] = date
    flags.emit(client_mod.call(flags.client(), "POST", f"/goals/{goal_id}/checkin", body=body))


@goals_app.command("uncheckin")
def uncheckin(
    ctx: typer.Context,
    goal_id: Annotated[int, typer.Argument(help="Goal ID.")],
    date: Annotated[str | None, typer.Option("--date", help="Local day key YYYY-MM-DD (default: today).")] = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Remove a goal's day check-off (mis-tap). Idempotent (#2518)."""
    flags = Flags.make(
        ctx,
        json=json,
        output_format=output_format,
        jq=jq,
        yes=yes,
        no_color=no_color,
        api_url=api_url,
        token=token,
    )
    params: dict = {}
    if date is not None:
        params["check_date"] = date
    flags.emit(client_mod.call(flags.client(), "DELETE", f"/goals/{goal_id}/checkin", params=params))


@goals_app.command("day-checks")
def day_checks(
    ctx: typer.Context,
    date: Annotated[str | None, typer.Option("--date", help="Local day key YYYY-MM-DD (default: today).")] = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """List all goal day-checks for a date in one call (no N+1, #2518)."""
    flags = Flags.make(
        ctx,
        json=json,
        output_format=output_format,
        jq=jq,
        yes=yes,
        no_color=no_color,
        api_url=api_url,
        token=token,
    )
    params: dict = {}
    if date is not None:
        params["check_date"] = date
    flags.emit(client_mod.call(flags.client(), "GET", "/goals/day-checks", params=params))


@goals_app.command("rm")
def rm(
    ctx: typer.Context,
    goal_id: Annotated[int, typer.Argument(help="Goal ID.")],
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Delete a goal (asks for confirmation unless --yes)."""
    flags = Flags.make(
        ctx,
        json=json,
        output_format=output_format,
        jq=jq,
        yes=yes,
        no_color=no_color,
        api_url=api_url,
        token=token,
    )
    output.confirm(f"Delete goal {goal_id}?", yes=flags.yes)
    client_mod.call(flags.client(), "DELETE", f"/goals/{goal_id}")
    flags.emit({"status": "deleted", "id": goal_id})


def _parse_sort_pair(pair: str) -> dict:
    """Parse one ``ID:PRIORITY`` sort item (priority range is 0-99)."""
    left, sep, right = pair.partition(":")
    if not sep:
        output.die(
            f"invalid sort item '{pair}' (expected ID:PRIORITY, e.g. '12:90')",
            output.EXIT_USAGE,
        )
    try:
        goal_id = int(left)
        priority = int(right)
    except ValueError:
        output.die(f"invalid sort item '{pair}' — ID and PRIORITY must be integers", output.EXIT_USAGE)
    if not 0 <= priority <= 99:
        output.die(f"invalid priority {priority} in '{pair}' (allowed: 0-99)", output.EXIT_USAGE)
    return {"id": goal_id, "priority": priority}


@goals_app.command("sort")
def sort(
    ctx: typer.Context,
    items: Annotated[
        list[str],
        typer.Argument(help="Goal ordering as ID:PRIORITY pairs, e.g. '12:90 7:50' (priority 0-99)."),
    ],
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Batch-update goal priorities (PATCH /goals/sort).

    Example: ``joidy goals sort 12:90 7:50 3:10 --json``
    """
    flags = Flags.make(
        ctx,
        json=json,
        output_format=output_format,
        jq=jq,
        yes=yes,
        no_color=no_color,
        api_url=api_url,
        token=token,
    )
    parsed = [_parse_sort_pair(pair) for pair in items]
    ids = [item["id"] for item in parsed]
    if len(ids) != len(set(ids)):
        output.die("duplicate goal ids in sort items", output.EXIT_USAGE)
    flags.emit(client_mod.call(flags.client(), "PATCH", "/goals/sort", body={"items": parsed}))


@goals_app.command("resolve-removal")
def resolve_removal(
    ctx: typer.Context,
    goal_id: Annotated[int, typer.Argument(help="Goal ID flagged for pending removal.")],
    action: Annotated[
        str,
        typer.Argument(
            help="Resolution: delete (remove the goal), manual (keep, flag handled), cancel (clear the flag)."
        ),
    ],
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Resolve a goal's pending_removal flag (actions: delete, manual, cancel)."""
    flags = Flags.make(
        ctx,
        json=json,
        output_format=output_format,
        jq=jq,
        yes=yes,
        no_color=no_color,
        api_url=api_url,
        token=token,
    )
    act = action.lower()
    if act not in ("delete", "manual", "cancel"):
        output.die(f"invalid action '{action}' (allowed: delete, manual, cancel)", output.EXIT_USAGE)
    if act == "delete":
        output.confirm(f"Delete goal {goal_id} to resolve its pending removal?", yes=flags.yes)
    flags.emit(client_mod.call(flags.client(), "POST", f"/goals/{goal_id}/resolve-removal", body={"action": act}))


review_app = typer.Typer(
    help="Weekly goal review workflow: status, schedule settings, decisions, completion (#1817).",
    no_args_is_help=True,
)
goals_app.add_typer(review_app, name="review")


@review_app.command("status")
def review_status(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Show review due-ness, schedule, and active-vs-cap counts."""
    flags = Flags.make(
        ctx,
        json=json,
        output_format=output_format,
        jq=jq,
        yes=yes,
        no_color=no_color,
        api_url=api_url,
        token=token,
    )
    flags.emit(client_mod.call(flags.client(), "GET", "/goals/review/status"))


@review_app.command("settings")
def review_settings(
    ctx: typer.Context,
    weekday: Annotated[
        int | None, typer.Option("--weekday", min=0, max=6, help="Review day: 0=Monday … 6=Sunday.")
    ] = None,
    active_goal_cap: Annotated[
        int | None,
        typer.Option("--active-goal-cap", min=1, max=99, help="Max active goals the ritual suggests (1-99)."),
    ] = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Update the review schedule (at least one flag required)."""
    flags = Flags.make(
        ctx,
        json=json,
        output_format=output_format,
        jq=jq,
        yes=yes,
        no_color=no_color,
        api_url=api_url,
        token=token,
    )
    body: dict = {}
    if weekday is not None:
        body["review_weekday"] = weekday
    if active_goal_cap is not None:
        body["ritual_active_goal_cap"] = active_goal_cap
    if not body:
        output.die("nothing to update — pass --weekday or --active-goal-cap", output.EXIT_USAGE)
    flags.emit(client_mod.call(flags.client(), "PUT", "/goals/review/settings", body=body))


@review_app.command("decision")
def review_decision(
    ctx: typer.Context,
    goal_id: Annotated[int, typer.Argument(help="Goal ID to mark as decided in the current review cycle.")],
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Record a review decision for a goal in the current cycle."""
    flags = Flags.make(
        ctx,
        json=json,
        output_format=output_format,
        jq=jq,
        yes=yes,
        no_color=no_color,
        api_url=api_url,
        token=token,
    )
    flags.emit(client_mod.call(flags.client(), "POST", "/goals/review/decision", body={"goal_id": goal_id}))


@review_app.command("complete")
def review_complete(
    ctx: typer.Context,
    skipped: Annotated[
        bool,
        typer.Option("--skipped", help="Skip this cycle instead of completing it (clears the due flag, no penalty)."),
    ] = False,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Mark the weekly goal review done for this cycle (or --skipped)."""
    flags = Flags.make(
        ctx,
        json=json,
        output_format=output_format,
        jq=jq,
        yes=yes,
        no_color=no_color,
        api_url=api_url,
        token=token,
    )
    flags.emit(client_mod.call(flags.client(), "POST", "/goals/review/complete", body={"skipped": skipped}))


content_app = typer.Typer(
    help="Read or save a goal's editor payload (title, content and editor metadata).",
    no_args_is_help=True,
)
goals_app.add_typer(content_app, name="content")


@content_app.command("get")
def content_get(
    ctx: typer.Context,
    goal_id: Annotated[int, typer.Argument(help="Goal ID.")],
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Fetch a goal's editor payload (GET /goals/{id}/content)."""
    flags = Flags.make(
        ctx,
        json=json,
        output_format=output_format,
        jq=jq,
        yes=yes,
        no_color=no_color,
        api_url=api_url,
        token=token,
    )
    flags.emit(client_mod.call(flags.client(), "GET", f"/goals/{goal_id}/content"))


@content_app.command("set")
def content_set(
    ctx: typer.Context,
    goal_id: Annotated[int, typer.Argument(help="Goal ID.")],
    title: Annotated[str | None, typer.Option("--title", "-t", help="New title (kept when omitted).")] = None,
    content: Annotated[
        str | None, typer.Option("--content", "-c", help="New body; '-' reads it from stdin (kept when omitted).")
    ] = None,
    temporality: Annotated[
        str | None, typer.Option("--temporality", help=f"Period type: {', '.join(TEMPORALITIES)}.")
    ] = None,
    context: Annotated[str | None, typer.Option("--context", help=f"Energy slot: {', '.join(CONTEXTS)}.")] = None,
    measurement: Annotated[
        str | None, typer.Option("--measurement", help=f"Progress type: {', '.join(MEASUREMENTS)}.")
    ] = None,
    target: Annotated[float | None, typer.Option("--target", help="Target value.")] = None,
    fail_config: Annotated[
        str | None, typer.Option("--fail-config", help=f"On expiry: {', '.join(FAIL_CONFIGS)}.")
    ] = None,
    fail_emoji: Annotated[str | None, typer.Option("--fail-emoji", help="Emoji shown on failure.")] = None,
    color: Annotated[str | None, typer.Option("--color", help="Goal accent color.")] = None,
    theme: Annotated[str | None, typer.Option("--theme", help="Card theme.")] = None,
    note_id: Annotated[int | None, typer.Option("--note-id", help="Linked note ID.")] = None,
    tag_id: Annotated[int | None, typer.Option("--tag-id", help="Linked tag ID.")] = None,
    parent_id: Annotated[int | None, typer.Option("--parent-id", help="Parent goal ID.")] = None,
    max_assignment_days: Annotated[
        int | None, typer.Option("--max-assignment-days", help="Max days the goal may be assigned.")
    ] = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Save a goal's editor payload (POST /goals/{id}/content).

    POST /content replaces the full editor payload, so the current goal and
    content are fetched first and every omitted flag keeps its stored value.
    Note: ``state`` is echoed back for schema compatibility but the API never
    applies it — use ``done``/``fail``/``pause``/``resume``/``edit`` instead.
    """
    flags = Flags.make(
        ctx,
        json=json,
        output_format=output_format,
        jq=jq,
        yes=yes,
        no_color=no_color,
        api_url=api_url,
        token=token,
    )
    api_client = flags.client()
    goal = client_mod.call(api_client, "GET", f"/goals/{goal_id}")
    current = client_mod.call(api_client, "GET", f"/goals/{goal_id}/content")
    if not isinstance(goal, dict) or not isinstance(current, dict):
        output.die("unexpected API payload while reading the current goal", output.EXIT_ERROR)
    body = {
        "title": title if title is not None else current.get("title"),
        "content": (sys.stdin.read() if content == "-" else content)
        if content is not None
        else current.get("content", ""),
        "temporality": _choice("temporality", temporality, TEMPORALITIES) or current.get("temporality"),
        "context": _choice("context", context, CONTEXTS) or goal.get("context"),
        "measurement_type": _choice("measurement", measurement, MEASUREMENTS) or current.get("measurement_type"),
        "target_value": target if target is not None else current.get("target_value"),
        "state": current.get("state"),
        "fail_config": _choice("fail-config", fail_config, FAIL_CONFIGS) or current.get("fail_config"),
        "fail_emoji": fail_emoji if fail_emoji is not None else current.get("fail_emoji"),
        "color": color if color is not None else current.get("color"),
        "theme": theme if theme is not None else current.get("theme"),
        "note_id": note_id if note_id is not None else current.get("note_id"),
        "tag_id": tag_id if tag_id is not None else current.get("tag_id"),
        "parent_id": parent_id if parent_id is not None else goal.get("parent_id"),
        "max_assignment_days": max_assignment_days
        if max_assignment_days is not None
        else current.get("max_assignment_days"),
        "description": goal.get("description") or "",
    }
    flags.emit(client_mod.call(api_client, "POST", f"/goals/{goal_id}/content", body=body))


goals_app.command("list", hidden=True)(ls)
goals_app.command("create", hidden=True)(new)
goals_app.command("complete", hidden=True)(done)
goals_app.command("check-in", hidden=True)(checkin)
goals_app.command("delete", hidden=True)(rm)
