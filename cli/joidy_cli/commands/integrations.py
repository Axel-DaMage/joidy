"""``joidy integrations`` — inspect and manage external integrations."""

from __future__ import annotations

import json as json_mod
from pathlib import Path
from typing import Annotated

import typer

from .. import client as client_mod
from .. import output
from ..options import ApiUrlOpt, Flags, JQOpt, JSONOpt, NoColorOpt, OutputOpt, TokenOpt, YesOpt

integrations_app = typer.Typer(
    help=(
        "List, inspect, connect, and disconnect external integrations "
        "(GitHub, Telegram, Google, Gmail, Strava, Spotify, Obsidian plugins)."
    ),
    no_args_is_help=True,
)

plugins_app = typer.Typer(
    help="Inspect and update discovered Obsidian plugins (/integrations/obsidian/plugins).",
    no_args_is_help=True,
)
integrations_app.add_typer(plugins_app, name="plugins")

# Stable key -> status endpoint mapping.
STATUS_ENDPOINTS: dict[str, str] = {
    "google": "/integrations/google/status",
    "calendar": "/integrations/google/calendar/status",
    "gmail": "/integrations/gmail/status",
    "contacts": "/integrations/contacts/status",
    "github": "/integrations/github/status",
    "telegram": "/telegram/status",
    "strava": "/integrations/strava/status",
    "spotify": "/integrations/spotify/status",
}

_CONNECT_ENDPOINTS: dict[str, tuple[str, str]] = {
    "google": ("GET", "/integrations/google/auth"),
    "gmail": ("GET", "/integrations/gmail/accounts/auth"),
    "github": ("GET", "/integrations/github/oauth/device/start"),
    "strava": ("GET", "/integrations/strava/auth"),
    "spotify": ("GET", "/integrations/spotify/auth"),
    "telegram": ("PUT", "/telegram/webhook"),
}

_DISCONNECT_ENDPOINTS: dict[str, tuple[str, str]] = {
    "google": ("POST", "/integrations/google/disconnect"),
    "github": ("POST", "/integrations/github/oauth/revoke"),
    "strava": ("POST", "/integrations/strava/disconnect"),
    "spotify": ("POST", "/integrations/spotify/disconnect"),
    "telegram": ("DELETE", "/telegram/webhook"),
}


@integrations_app.command("list")
def list_integrations(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """List supported integrations and their capabilities."""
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
    rows = [
        {
            "name": name,
            "status_endpoint": path,
            "connect": name in _CONNECT_ENDPOINTS,
            "disconnect": name in _DISCONNECT_ENDPOINTS,
        }
        for name, path in STATUS_ENDPOINTS.items()
    ]
    flags.emit(rows)


@integrations_app.command("status")
def status(
    ctx: typer.Context,
    provider: Annotated[
        str | None,
        typer.Argument(
            help="Optional provider name (google, calendar, gmail, contacts, github, telegram, strava, spotify)."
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
    """Connection state for one or all external integrations."""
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

    if provider is not None:
        key = provider.lower()
        path = STATUS_ENDPOINTS.get(key)
        if not path:
            output.die(
                f"unknown integration '{provider}' (allowed: {', '.join(STATUS_ENDPOINTS)})",
                output.EXIT_USAGE,
            )
        flags.emit(client_mod.call(api_client, "GET", path))
        return

    payload: dict[str, object] = {}
    for name, path in STATUS_ENDPOINTS.items():
        try:
            payload[name] = api_client.request("GET", path)
        except client_mod.ApiError as exc:
            if exc.status in (401, 403):
                output.die(str(exc), exc.exit_code, hint=exc.hint, status=exc.status)
            payload[name] = {"error": str(exc), "status_code": exc.status}
    flags.emit(payload)


@plugins_app.command("list")
def plugins_list(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """List installed Obsidian plugins discovered from the vault."""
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
    flags.emit(client_mod.call(flags.client(), "GET", "/integrations/obsidian/plugins"))


@plugins_app.command("get")
def plugins_get(
    ctx: typer.Context,
    plugin_id: Annotated[str, typer.Argument(help="Obsidian plugin ID (e.g. obsidian-git).")],
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Show metadata and stored config for a single Obsidian plugin."""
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
    flags.emit(client_mod.call(flags.client(), "GET", f"/integrations/obsidian/plugins/{plugin_id}"))


@plugins_app.command("config")
def plugins_config(
    ctx: typer.Context,
    plugin_id: Annotated[str, typer.Argument(help="Obsidian plugin ID (e.g. obsidian-git).")],
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Show the raw data.json configuration for a discovered Obsidian plugin."""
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
    flags.emit(client_mod.call(flags.client(), "GET", f"/integrations/obsidian/plugins/{plugin_id}/config"))


@plugins_app.command("set-config")
def plugins_set_config(
    ctx: typer.Context,
    plugin_id: Annotated[str, typer.Argument(help="Obsidian plugin ID (e.g. obsidian-git).")],
    data: Annotated[str | None, typer.Option("--data", help="JSON object string for data.json.")] = None,
    file: Annotated[Path | None, typer.Option("--file", help="Path to a JSON file containing the config.")] = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Write a new JSON configuration object for an Obsidian plugin."""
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
    if (data is None) == (file is None):
        output.die("Provide exactly one of --data or --file", output.EXIT_USAGE)
    raw = data if data is not None else file.read_text(encoding="utf-8")  # type: ignore[union-attr]
    try:
        parsed = json_mod.loads(raw)
    except json_mod.JSONDecodeError as exc:
        output.die(f"Invalid JSON: {exc}", output.EXIT_USAGE)
    if not isinstance(parsed, dict):
        output.die("Plugin config must be a JSON object", output.EXIT_USAGE)
    flags.emit(
        client_mod.call(
            flags.client(),
            "PUT",
            f"/integrations/obsidian/plugins/{plugin_id}/config",
            body=parsed,
        )
    )


@integrations_app.command("connect")
def connect(
    ctx: typer.Context,
    provider: Annotated[
        str,
        typer.Argument(help="Provider to connect: google, gmail, github, strava, spotify, telegram."),
    ],
    url: Annotated[str | None, typer.Option("--url", help="HTTPS webhook URL (required for telegram).")] = None,
    code: Annotated[str | None, typer.Option("--code", help="OAuth authorization code (google callback).")] = None,
    web: Annotated[bool, typer.Option("--web", help="Use web OAuth flow instead of device flow (github).")] = False,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Start OAuth / connection flow for an integration."""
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
    key = provider.lower()
    if key not in _CONNECT_ENDPOINTS:
        output.die(
            f"unsupported provider '{provider}' (allowed: {', '.join(_CONNECT_ENDPOINTS)})",
            output.EXIT_USAGE,
        )
    api_client = flags.client()
    if key == "telegram":
        if not url:
            output.die("--url is required when connecting telegram", output.EXIT_USAGE)
        flags.emit(client_mod.call(api_client, "PUT", "/telegram/webhook", body={"url": url}))
        return
    if key == "google" and code:
        flags.emit(client_mod.call(api_client, "POST", "/integrations/google/connect", body={"code": code}))
        return
    if key == "github" and web:
        flags.emit(client_mod.call(api_client, "GET", "/integrations/github/oauth/web/start"))
        return
    method, path = _CONNECT_ENDPOINTS[key]
    flags.emit(client_mod.call(api_client, method, path))


@integrations_app.command("disconnect")
def disconnect(
    ctx: typer.Context,
    provider: Annotated[
        str,
        typer.Argument(help="Provider to disconnect: google, github, strava, spotify, telegram."),
    ],
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Disconnect an external integration (asks for confirmation unless --yes)."""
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
    key = provider.lower()
    if key not in _DISCONNECT_ENDPOINTS:
        output.die(
            f"unsupported provider '{provider}' (allowed: {', '.join(_DISCONNECT_ENDPOINTS)})",
            output.EXIT_USAGE,
        )
    output.confirm(f"Disconnect {key} integration?", yes=flags.yes)
    method, path = _DISCONNECT_ENDPOINTS[key]
    result = client_mod.call(flags.client(), method, path)
    flags.emit(result if result is not None else {"status": "disconnected", "provider": key})


integrations_app.command("ls", hidden=True)(list_integrations)
