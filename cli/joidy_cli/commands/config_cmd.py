"""``joidy config`` — read and update server configuration and user settings."""

from __future__ import annotations

import json as _json
from typing import Annotated, Any

import typer

from .. import client as client_mod
from .. import output
from ..options import ApiUrlOpt, Flags, JQOpt, JSONOpt, NoColorOpt, OutputOpt, TokenOpt, YesOpt

config_app = typer.Typer(
    help="Inspect and update Joidy configuration (/config) and user settings (/user-settings).",
    no_args_is_help=True,
)


@config_app.command("list")
def list_config(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Show the current server configuration (secrets are masked)."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(client_mod.call(flags.client(), "GET", "/config"))


@config_app.command("get")
def get_config(
    ctx: typer.Context,
    key: Annotated[str, typer.Argument(help="Configuration key name.")],
    user_setting: Annotated[
        bool, typer.Option("--user", help="Read from /user-settings/{key} instead of /config.")
    ] = False,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Get a single configuration value (or user setting with --user)."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    if user_setting:
        flags.emit(client_mod.call(flags.client(), "GET", f"/user-settings/{key}"))
        return
    cfg = client_mod.call(flags.client(), "GET", "/config")
    if not isinstance(cfg, dict) or key not in cfg:
        output.die(
            f"unknown config key '{key}'",
            output.EXIT_NOT_FOUND,
            hint="Run `joidy config keys` to list valid configuration keys.",
        )
    flags.emit({"key": key, "value": cfg[key]})


@config_app.command("set")
def set_config(
    ctx: typer.Context,
    key: Annotated[str, typer.Argument(help="Configuration key name.")],
    value: Annotated[str, typer.Argument(help="New value (parsed as JSON when --user is set).")],
    user_setting: Annotated[
        bool, typer.Option("--user", help="Write to /user-settings/{key} instead of /config.")
    ] = False,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Set a configuration key (or user setting with --user)."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    if user_setting:
        parsed: Any
        try:
            parsed = _json.loads(value)
        except ValueError:
            parsed = value
        flags.emit(client_mod.call(flags.client(), "PUT", f"/user-settings/{key}", body={"value": parsed}))
        return
    flags.emit(client_mod.call(flags.client(), "POST", "/config", body={key: value}))


@config_app.command("keys")
def keys(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """List available configuration keys and descriptions."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(client_mod.call(flags.client(), "GET", "/config/keys"))


@config_app.command("gamification")
def gamification_config(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Show the XP table, plant stages, and streak milestones."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(client_mod.call(flags.client(), "GET", "/config/gamification"))


config_app.command("ls", hidden=True)(list_config)
