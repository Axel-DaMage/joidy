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


def _valid_config_keys(payload: Any) -> set[str] | None:
    """Extract the set of settable config keys from a ``GET /config/keys`` payload.

    Tolerates both documented shapes — ``{"keys": [{"key": ...}, ...]}`` and a
    bare ``[{"key": ...}, ...]`` list — and returns ``None`` when the payload
    cannot be interpreted (validation is then skipped rather than guessed).
    """
    entries: Any = payload.get("keys") if isinstance(payload, dict) else payload
    if not isinstance(entries, list):
        return None
    names: set[str] = set()
    for item in entries:
        if isinstance(item, dict) and "key" in item:
            names.add(str(item["key"]))
        elif isinstance(item, str):
            names.add(item)
    return names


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
    api_client = flags.client()
    if user_setting:
        parsed: Any
        try:
            parsed = _json.loads(value)
        except ValueError:
            parsed = value
        flags.emit(client_mod.call(api_client, "PUT", f"/user-settings/{key}", body={"value": parsed}))
        return
    # Validate client-side: POST /config ignores unknown keys, so without this
    # check a typo reports {"status": "ok"} while changing nothing (#2368).
    try:
        keys_payload = api_client.request("GET", "/config/keys")
    except client_mod.ApiError as exc:
        if exc.status in (404, 501):
            keys_payload = None  # API predates /config/keys — cannot validate
        else:
            output.die(str(exc), exc.exit_code, hint=exc.hint, status=exc.status)
    valid = _valid_config_keys(keys_payload)
    if valid is not None and key not in valid:
        output.die(
            f"unknown config key '{key}'",
            output.EXIT_USAGE,
            hint="Run `joidy config keys` to list valid configuration keys.",
        )
    flags.emit(client_mod.call(api_client, "POST", "/config", body={key: value}))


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


@config_app.command("setup-status")
def setup_status(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Report whether first-boot setup is still needed (``needs_setup``)."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(client_mod.call(flags.client(), "GET", "/config/setup-status"))


@config_app.command("setup")
def setup(
    ctx: typer.Context,
    password: Annotated[
        str | None,
        typer.Option(
            "--password",
            help="Master password to set (min 4 chars). Omit to be prompted with hidden input (interactive only).",
        ),
    ] = None,
    vault_path: Annotated[
        str | None,
        typer.Option("--vault-path", help="Absolute path to the Obsidian vault (optional)."),
    ] = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Run first-boot setup (POST /config/setup): writes AUTH_PASSWORD,
    OBSIDIAN_VAULT_PATH and rotates SECRET_KEY.

    The API only accepts this from the machine hosting Joidy, and refuses
    once a password is already configured — check ``setup-status`` first.
    """
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    if password is None:
        if output.is_interactive():
            password = typer.prompt("Master password", hide_input=True, confirmation_prompt=True)
        else:
            output.die("--password is required in non-interactive mode", output.EXIT_USAGE)
    if len(password) < 4:
        output.die("--password must be at least 4 characters long", output.EXIT_USAGE)
    body: dict = {"auth_password": password}
    if vault_path is not None:
        body["obsidian_vault_path"] = vault_path
    flags.emit(client_mod.call(flags.client(), "POST", "/config/setup", body=body))


config_app.command("ls", hidden=True)(list_config)
