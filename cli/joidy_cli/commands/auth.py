"""``joidy auth`` — login/logout/status/token/refresh against ``/auth/*``."""

from __future__ import annotations

import sys
from typing import Annotated

import typer

from .. import client as client_mod
from .. import config, output
from ..options import ApiUrlOpt, Flags, JQOpt, JSONOpt, NoColorOpt, OutputOpt, TokenOpt, YesOpt

auth_app = typer.Typer(help="Authenticate against the Joidy API.", no_args_is_help=True)


def do_login(client: client_mod.ApiClient, username: str, password: str) -> str:
    """Exchange credentials for a JWT. Returns the access token."""
    data = client.request("POST", "/auth/login", body={"username": username, "password": password})
    token = (data or {}).get("access_token") if isinstance(data, dict) else None
    if not token:
        raise client_mod.ApiError("login succeeded but no access_token in response", output.EXIT_SERVER)
    return token


def _read_stdin_once() -> str:
    return sys.stdin.read().rstrip("\n")


@auth_app.command("login")
def login(
    ctx: typer.Context,
    username: Annotated[str, typer.Option("--username", "-u", help="API username.")] = "user",
    password: Annotated[
        str | None,
        typer.Option("--password", "-p", help="API password; '-' reads it from stdin."),
    ] = None,
    save_url: Annotated[
        bool,
        typer.Option("--save-url/--no-save-url", help="Persist the resolved API URL alongside the token."),
    ] = True,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Log in and store the JWT in ~/.config/joidy/config.toml."""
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

    if password == "-":  # noqa: S105
        password = _read_stdin_once()
    if password is None:
        if not sys.stdin.isatty():
            output.die(
                "--password is required when stdin is not a TTY",
                output.EXIT_USAGE,
                hint="Pass --password - and pipe the password on stdin.",
            )
        password = typer.prompt("Password", hide_input=True)

    api_client = flags.client()
    try:
        access_token = do_login(api_client, username, password)
    except client_mod.ApiError as exc:
        output.die(str(exc), exc.exit_code, hint=exc.hint, status=exc.status)
        raise  # unreachable

    path = config.store_token(access_token, api_client.base_url if save_url else None)
    flags.emit(
        {
            "status": "ok",
            "api_url": api_client.base_url,
            "username": username,
            "credentials_file": str(path),
        }
    )


@auth_app.command("logout")
def logout(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Remove the stored token (env vars are unaffected)."""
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
    path = config.clear_token()
    flags.emit({"status": "ok", "credentials_file": str(path), "token": None})


@auth_app.command("status")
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
    """Show the resolved API URL, token source, and server auth state."""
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
    resolved_token, source = config.get_token(flags.token)
    api_client = flags.client()

    reachable = True
    auth_enabled = None
    try:
        probe = api_client.request("GET", "/auth/status")
        auth_enabled = probe.get("enabled") if isinstance(probe, dict) else None
    except client_mod.ApiError:
        reachable = False

    flags.emit(
        {
            "api_url": api_client.base_url,
            "reachable": reachable,
            "auth_enabled": auth_enabled,
            "token_source": source,
            "authenticated": resolved_token is not None,
            "credentials_file": str(config.config_path()),
        }
    )


@auth_app.command("token")
def show_token(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Print the active bearer token (exits 3 if unauthenticated)."""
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
    resolved_token, source = config.get_token(flags.token)
    if not resolved_token:
        output.die(
            "no authentication token configured",
            output.EXIT_AUTH,
            hint="run `joidy auth login` or set JOIDY_TOKEN",
        )
    if flags.json or flags.jq is not None or flags.output_format == "json":
        flags.emit({"token": resolved_token, "source": source})
    else:
        typer.echo(resolved_token)


@auth_app.command("refresh")
def refresh(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Refresh the active JWT and persist the new token."""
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
    data = client_mod.call(api_client, "POST", "/auth/refresh")
    new_token = (data or {}).get("access_token") if isinstance(data, dict) else None
    if not new_token:
        output.die("refresh succeeded but no access_token in response", output.EXIT_SERVER)
    path = config.store_token(new_token, api_client.base_url)
    flags.emit({"status": "ok", "api_url": api_client.base_url, "credentials_file": str(path)})
