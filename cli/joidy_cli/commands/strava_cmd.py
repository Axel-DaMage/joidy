"""``joidy integrations strava`` — Strava data plane (#2308).

Activities, activity detail + streams, athlete profile, stats, routes, and
the gamification sync endpoint. Tokens are managed server-side
(``joidy integrations connect strava``).
"""

from __future__ import annotations

from typing import Annotated, Any

import typer

from .. import client as client_mod
from ..options import ApiUrlOpt, Flags, JQOpt, JSONOpt, NoColorOpt, OutputOpt, TokenOpt, YesOpt

strava_app = typer.Typer(
    help="Strava data plane: activities, streams, athlete, stats, routes, sync.",
    no_args_is_help=True,
)


def _flags(ctx: typer.Context, **kw: Any) -> Flags:
    return Flags.make(ctx, **kw)


def _get(flags: Flags, path: str, **params: Any) -> Any:
    return client_mod.call(flags.client(), "GET", path, params={k: v for k, v in params.items() if v is not None})


@strava_app.command("activities")
def strava_activities(
    ctx: typer.Context,
    per_page: Annotated[int, typer.Option("--per-page", "-n", help="Results per page (1-200).")] = 30,
    page: Annotated[int, typer.Option("--page", "-p", help="Page number.")] = 1,
    before: Annotated[int | None, typer.Option("--before", help="Epoch seconds — only activities before.")] = None,
    after: Annotated[int | None, typer.Option("--after", help="Epoch seconds — only activities after.")] = None,
    sport: Annotated[
        str | None, typer.Option("--sport", help="Case-insensitive sport filter (run, ride, swim, …).")
    ] = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """List recent Strava activities."""
    flags = _flags(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(
        _get(
            flags,
            "/integrations/strava/activities",
            per_page=per_page,
            page=page,
            before=before,
            after=after,
            sport_type=sport,
        )
    )


@strava_app.command("activity")
def strava_activity(
    ctx: typer.Context,
    activity_id: Annotated[int, typer.Argument(help="Strava activity id.")],
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Full activity detail (map, laps/splits, elevation)."""
    flags = _flags(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(_get(flags, f"/integrations/strava/activities/{activity_id}"))


@strava_app.command("streams")
def strava_streams(
    ctx: typer.Context,
    activity_id: Annotated[int, typer.Argument(help="Strava activity id.")],
    keys: Annotated[
        str | None,
        typer.Option("--keys", help="Comma-separated stream keys (default: time, latlng, altitude, heartrate)."),
    ] = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Time-series streams for an activity (map route + elevation chart data)."""
    flags = _flags(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(_get(flags, f"/integrations/strava/activities/{activity_id}/streams", keys=keys))


@strava_app.command("athlete")
def strava_athlete(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """The authenticated athlete profile."""
    flags = _flags(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(_get(flags, "/integrations/strava/athlete"))


@strava_app.command("stats")
def strava_stats(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Athlete stats: recent totals, year-to-date and all-time."""
    flags = _flags(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(_get(flags, "/integrations/strava/stats"))


@strava_app.command("routes")
def strava_routes(
    ctx: typer.Context,
    per_page: Annotated[int, typer.Option("--per-page", "-n", help="Results per page (1-200).")] = 30,
    page: Annotated[int, typer.Option("--page", "-p", help="Page number.")] = 1,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """The athlete's saved routes."""
    flags = _flags(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(_get(flags, "/integrations/strava/routes", per_page=per_page, page=page))


@strava_app.command("sync")
def strava_sync(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Pull recent activities and award XP (idempotent — replays never double-award)."""
    flags = _flags(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(client_mod.call(flags.client(), "POST", "/integrations/strava/sync"))
