"""``joidy integrations spotify`` — Spotify data plane (#2308).

Playback state, listening history, top artists/tracks, playlists, and
playback control (play/pause/next/previous — Spotify Premium required
server-side). Tokens are managed by the API
(``joidy integrations connect spotify``).
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

import typer

from .. import client as client_mod
from ..options import ApiUrlOpt, Flags, JQOpt, JSONOpt, NoColorOpt, OutputOpt, TokenOpt, YesOpt

spotify_app = typer.Typer(
    help="Spotify data plane: now playing, history, top items, playlists, playback control.",
    no_args_is_help=True,
)

LimitOpt = Annotated[int, typer.Option("--limit", "-n", help="Results per page (1-50).")]
DeviceOpt = Annotated[str | None, typer.Option("--device", help="Spotify device id (default: active device).")]
TimeRangeOpt = Annotated[
    Literal["short_term", "medium_term", "long_term"],
    typer.Option("--time-range", help="Spotify window: ~4 weeks / ~6 months / all time."),
]


def _flags(ctx: typer.Context, **kw: Any) -> Flags:
    return Flags.make(ctx, **kw)


def _get(flags: Flags, path: str, **params: Any) -> Any:
    return client_mod.call(flags.client(), "GET", path, params={k: v for k, v in params.items() if v is not None})


def _control(flags: Flags, method: str, path: str, device: str | None, body: dict[str, Any] | None = None) -> None:
    params = {"device_id": device} if device is not None else None
    flags.emit(client_mod.call(flags.client(), method, path, params=params, body=body))


@spotify_app.command("now")
def spotify_now(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Current playback state — track, progress, device, shuffle/repeat."""
    flags = _flags(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(_get(flags, "/integrations/spotify/currently-playing"))


@spotify_app.command("recent")
def spotify_recent(
    ctx: typer.Context,
    limit: LimitOpt = 20,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Recently played tracks."""
    flags = _flags(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(_get(flags, "/integrations/spotify/recently-played", limit=limit))


@spotify_app.command("top-artists")
def spotify_top_artists(
    ctx: typer.Context,
    time_range: TimeRangeOpt = "medium_term",
    limit: LimitOpt = 20,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Top artists for the given time range."""
    flags = _flags(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(_get(flags, "/integrations/spotify/top-artists", time_range=time_range, limit=limit))


@spotify_app.command("top-tracks")
def spotify_top_tracks(
    ctx: typer.Context,
    time_range: TimeRangeOpt = "medium_term",
    limit: LimitOpt = 20,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Top tracks for the given time range."""
    flags = _flags(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(_get(flags, "/integrations/spotify/top-tracks", time_range=time_range, limit=limit))


@spotify_app.command("playlists")
def spotify_playlists(
    ctx: typer.Context,
    limit: LimitOpt = 20,
    offset: Annotated[int, typer.Option("--offset", help="Playlist offset for paging.")] = 0,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """The user's playlists."""
    flags = _flags(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(_get(flags, "/integrations/spotify/playlists", limit=limit, offset=offset))


@spotify_app.command("playlist")
def spotify_playlist(
    ctx: typer.Context,
    playlist_id: Annotated[str, typer.Argument(help="Spotify playlist id.")],
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Single playlist detail plus its first page of tracks."""
    flags = _flags(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(_get(flags, f"/integrations/spotify/playlists/{playlist_id}"))


@spotify_app.command("play")
def spotify_play(
    ctx: typer.Context,
    device: DeviceOpt = None,
    context_uri: Annotated[
        str | None,
        typer.Option("--context-uri", help="spotify:album|playlist|artist URI to play."),
    ] = None,
    uri: Annotated[
        list[str] | None,
        typer.Option("--uri", help="Track URI to play (repeatable — explicit track list)."),
    ] = None,
    offset_position: Annotated[
        int | None, typer.Option("--offset-position", help="Start index inside the context.")
    ] = None,
    offset_uri: Annotated[str | None, typer.Option("--offset-uri", help="Start item URI inside the context.")] = None,
    position_ms: Annotated[int | None, typer.Option("--position-ms", help="Seek position within the track.")] = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Resume/start playback — no flags plays the active device."""
    flags = _flags(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    body: dict[str, Any] = {}
    if device is not None:
        body["device_id"] = device
    if context_uri is not None:
        body["context_uri"] = context_uri
    if uri:
        body["uris"] = uri
    if offset_position is not None:
        body["offset_position"] = offset_position
    if offset_uri is not None:
        body["offset_uri"] = offset_uri
    if position_ms is not None:
        body["position_ms"] = position_ms
    flags.emit(client_mod.call(flags.client(), "PUT", "/integrations/spotify/play", body=body or None))


@spotify_app.command("pause")
def spotify_pause(
    ctx: typer.Context,
    device: DeviceOpt = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Pause playback."""
    flags = _flags(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    _control(flags, "PUT", "/integrations/spotify/pause", device)


@spotify_app.command("next")
def spotify_next(
    ctx: typer.Context,
    device: DeviceOpt = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Skip to the next track."""
    flags = _flags(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    _control(flags, "POST", "/integrations/spotify/next", device)


@spotify_app.command("previous")
def spotify_previous(
    ctx: typer.Context,
    device: DeviceOpt = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Go back to the previous track."""
    flags = _flags(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    _control(flags, "POST", "/integrations/spotify/previous", device)
