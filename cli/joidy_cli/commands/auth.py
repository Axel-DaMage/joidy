"""``joidy auth`` — login/logout/status/token/refresh against ``/auth/*``."""

from __future__ import annotations

import contextlib
import sys
from typing import Annotated, Any
from urllib.parse import quote

import typer

from .. import client as client_mod
from .. import config, output
from ..options import ApiUrlOpt, Flags, JQOpt, JSONOpt, NoColorOpt, OutputOpt, TokenOpt, YesOpt

# Endpoint paths — the users/sessions endpoints land with the multi-user epic
# (#2587/#2588). Kept as module constants so a backend path change stays a
# one-line edit.
USERS_ME_PASSWORD_PATH = "/users/me/password"  # noqa: S105 — endpoint path, not a password
AUTH_SESSIONS_PATH = "/auth/sessions"

# Request-body field names for POST /users/me/password.
PASSWORD_CURRENT_FIELD = "current_password"  # noqa: S105 — field name, not a password
PASSWORD_NEW_FIELD = "new_password"  # noqa: S105 — field name, not a password

auth_app = typer.Typer(help="Authenticate against the Joidy API.", no_args_is_help=True)


def do_login(client: client_mod.ApiClient, username: str, password: str) -> dict[str, Any]:
    """Exchange credentials for a token pair. Returns the token response payload."""
    data = client.request("POST", "/auth/login", body={"username": username, "password": password})
    token = (data or {}).get("access_token") if isinstance(data, dict) else None
    if not token:
        raise client_mod.ApiError("login succeeded but no access_token in response", output.EXIT_SERVER)
    return data


def _read_stdin_once() -> str:
    return sys.stdin.read().rstrip("\n")


def _read_stdin_line() -> str:
    """Read one line from stdin — used when a ``-`` password flag is piped."""
    return sys.stdin.readline().rstrip("\n")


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
    """Log in and store the token pair in ~/.config/joidy/config.toml."""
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
        if not output.is_interactive():
            output.die(
                "--password is required in non-interactive mode",
                output.EXIT_USAGE,
                hint="Pass --password - and pipe the password on stdin.",
            )
        password = typer.prompt("Password", hide_input=True)

    api_client = flags.client()
    try:
        data = do_login(api_client, username, password)
    except client_mod.ApiError as exc:
        output.die(str(exc), exc.exit_code, hint=exc.hint, status=exc.status)
        raise  # unreachable

    refresh_token = data.get("refresh_token")
    path = config.store_token(
        data["access_token"], api_client.base_url if save_url else None, refresh_token=refresh_token
    )
    flags.emit(
        {
            "status": "ok",
            "api_url": api_client.base_url,
            "username": username,
            "role": data.get("role"),
            "must_set_password": data.get("must_set_password"),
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
    """Revoke the server-side session and remove the stored tokens."""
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
    # Best-effort revocation: the stored refresh token names the token family
    # POST /auth/logout kills. An unreachable API must not block local logout.
    stored_refresh = config.get_refresh_token()
    if stored_refresh:
        api_client = flags.client()
        with contextlib.suppress(client_mod.ApiError):
            api_client.request("POST", "/auth/logout", body={"refresh_token": stored_refresh})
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
    mode = output.resolve_format(json_mode=flags.json or flags.jq is not None, output_format=flags.output_format)
    if mode == "json":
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
    """Exchange the stored refresh token for a new pair and persist it."""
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
    stored_refresh = config.get_refresh_token()
    if not stored_refresh:
        output.die(
            "no refresh token stored — cannot renew the session",
            output.EXIT_AUTH,
            hint="run `joidy auth login`",
        )
    api_client = flags.client()
    data = client_mod.call(api_client, "POST", "/auth/refresh", body={"refresh_token": stored_refresh})
    new_token = (data or {}).get("access_token") if isinstance(data, dict) else None
    if not new_token:
        output.die("refresh succeeded but no access_token in response", output.EXIT_SERVER)
    new_refresh = data.get("refresh_token") if isinstance(data, dict) else None
    path = config.store_token(new_token, api_client.base_url, refresh_token=new_refresh)
    flags.emit({"status": "ok", "api_url": api_client.base_url, "credentials_file": str(path)})


@auth_app.command("passwd")
def passwd(
    ctx: typer.Context,
    current_password: Annotated[
        str | None,
        typer.Option("--current-password", help="Current password; '-' reads one line from stdin."),
    ] = None,
    new_password: Annotated[
        str | None,
        typer.Option("--new-password", help="New password; '-' reads one line from stdin."),
    ] = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Change your own password (POST /users/me/password).

    Non-interactive: pass both flags; use '-' for either to read it from
    stdin (pipe two lines when both are '-': current first, new second).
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
    if current_password == "-":  # noqa: S105
        current_password = _read_stdin_line()
    if new_password == "-":  # noqa: S105
        new_password = _read_stdin_line()
    if current_password is None:
        if not output.is_interactive():
            output.die(
                "--current-password is required in non-interactive mode",
                output.EXIT_USAGE,
                hint="Pass --current-password - and pipe the password on stdin.",
            )
        current_password = typer.prompt("Current password", hide_input=True)
    if new_password is None:
        if not output.is_interactive():
            output.die(
                "--new-password is required in non-interactive mode",
                output.EXIT_USAGE,
                hint="Pass --new-password - and pipe the password on stdin.",
            )
        new_password = typer.prompt("New password", hide_input=True, confirmation_prompt=True)
    data = client_mod.call(
        flags.client(),
        "POST",
        USERS_ME_PASSWORD_PATH,
        body={PASSWORD_CURRENT_FIELD: current_password, PASSWORD_NEW_FIELD: new_password},
    )
    flags.emit(data if data is not None else {"status": "ok"})


def _list_sessions(flags: Flags) -> None:
    flags.emit(client_mod.call(flags.client(), "GET", AUTH_SESSIONS_PATH))


sessions_app = typer.Typer(
    help="List and revoke your login sessions (refresh-token families).",
    invoke_without_command=True,
    no_args_is_help=False,
)


@sessions_app.callback()
def sessions(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Bare `joidy auth sessions` lists your active login sessions."""
    if ctx.invoked_subcommand is not None:
        return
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
    _list_sessions(flags)


@sessions_app.command("ls")
def sessions_ls(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """List your active login sessions (same as bare `joidy auth sessions`)."""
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
    _list_sessions(flags)


@sessions_app.command("revoke")
def sessions_revoke(
    ctx: typer.Context,
    family_id: Annotated[str, typer.Argument(help="Session (refresh-token family) id to revoke.")],
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Revoke one of your login sessions (asks for confirmation unless --yes).

    Revoking a family kills every rotated descendant token with it.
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
    output.confirm(f"Revoke session '{family_id}'?", yes=flags.yes)
    result = client_mod.call(flags.client(), "DELETE", f"{AUTH_SESSIONS_PATH}/{quote(family_id, safe='')}")
    flags.emit(result if result is not None else {"status": "revoked", "family_id": family_id})


auth_app.add_typer(sessions_app, name="sessions")
