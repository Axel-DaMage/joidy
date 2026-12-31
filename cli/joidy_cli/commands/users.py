"""``joidy users`` — account management against ``/users/*`` (multi-user epic #2554)."""

from __future__ import annotations

from typing import Annotated, Any

import typer

from .. import client as client_mod
from .. import output
from ..options import ApiUrlOpt, Flags, JQOpt, JSONOpt, NoColorOpt, OutputOpt, TokenOpt, YesOpt

# Endpoint paths — the users router lands with #2587 (multi-user phase 2).
# Kept as module constants so a backend path change stays a one-line edit.
# The collection routes are declared as "/" under the "/users" prefix, so the
# canonical path is "/users/" — the trailing slash is load-bearing: the httpx
# client does not follow Starlette's 307 slash redirect and would emit the
# redirect body as if it were the payload.
USERS_PATH = "/users/"
USER_ME_PATH = "/users/me"

# Roles assignable through the CLI, mirroring ``UserRole`` in
# ``api/models/user.py``. ``commenter`` is reserved for the comments system
# (#2575) and is intentionally not assignable yet.
USER_ROLES = ("admin", "editor", "viewer")

users_app = typer.Typer(
    help="Manage user accounts (admin) and your own profile (aliases: list, create, update, delete).",
    no_args_is_help=True,
)


def _user_path(user_id: int) -> str:
    # Member routes are "/users/{id}" (no trailing slash) — normalize against
    # the collection constant so they stay correct either way it is spelled.
    return f"{USERS_PATH.rstrip('/')}/{user_id}"


def _require_username(username: str | None) -> str:
    if username and username.strip():
        return username.strip()
    if output.is_interactive():
        return typer.prompt("Username")
    output.die(
        "--username is required in non-interactive mode",
        output.EXIT_USAGE,
        hint="Pass --username <name>.",
    )
    raise AssertionError("unreachable")


def _resolve_role(role: str | None) -> str | None:
    """Validate --role client-side so bad values fail fast with exit 2."""
    if role is None:
        return None
    normalized = role.strip().lower()
    if normalized not in USER_ROLES:
        output.die(
            f"invalid --role '{role}' (allowed: {', '.join(USER_ROLES)})",
            output.EXIT_USAGE,
            hint=f"Choose one of: {', '.join(USER_ROLES)}.",
        )
    return normalized


@users_app.command("ls")
def ls(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """List user accounts (admin only)."""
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
    flags.emit(client_mod.call(flags.client(), "GET", USERS_PATH))


@users_app.command("new")
def new(
    ctx: typer.Context,
    username: Annotated[str | None, typer.Option("--username", "-u", help="Username for the new account.")] = None,
    role: Annotated[
        str | None,
        typer.Option("--role", "-r", help=f"Workspace role ({'|'.join(USER_ROLES)}); server default when omitted."),
    ] = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Create a user account (admin only).

    The API flags the account `must_set_password` — the new user chooses
    their password on first login (`joidy auth passwd`).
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
    resolved_role = _resolve_role(role)
    body: dict[str, Any] = {"username": _require_username(username)}
    if resolved_role is not None:
        body["role"] = resolved_role
    flags.emit(client_mod.call(flags.client(), "POST", USERS_PATH, body=body))


@users_app.command("me")
def me(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Show your own profile (GET /users/me)."""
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
    flags.emit(client_mod.call(flags.client(), "GET", USER_ME_PATH))


@users_app.command("edit")
def edit(
    ctx: typer.Context,
    user_id: Annotated[int | None, typer.Argument(help="User id to update (omit when using --me).")] = None,
    me: Annotated[bool, typer.Option("--me", help="Update your own profile instead (PATCH /users/me).")] = False,
    username: Annotated[str | None, typer.Option("--username", "-u", help="New username.")] = None,
    role: Annotated[
        str | None,
        typer.Option("--role", "-r", help=f"Workspace role ({'|'.join(USER_ROLES)}) — admin only."),
    ] = None,
    active: Annotated[
        bool | None,
        typer.Option("--active/--inactive", help="Activate or deactivate the account — admin only."),
    ] = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Update a user: `joidy users edit <id>` (admin) or `joidy users edit --me` (self)."""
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
    if me and user_id is not None:
        output.die("pass either a user id or --me, not both", output.EXIT_USAGE)
    if not me and user_id is None:
        output.die(
            "missing user id — pass <id> or --me",
            output.EXIT_USAGE,
            hint="`joidy users ls` lists ids; --me targets your own account.",
        )
    if me and (role is not None or active is not None):
        output.die(
            "--role/--active are admin-only — drop --me and pass a user id",
            output.EXIT_USAGE,
        )
    if not me and username is not None:
        output.die(
            "--username is only editable on your own profile — pass --me",
            output.EXIT_USAGE,
            hint="`joidy users edit --me --username <name>`; admin edits accept --role/--active only.",
        )
    body: dict[str, Any] = {}
    if username is not None:
        if not username.strip():
            output.die("--username cannot be empty", output.EXIT_USAGE)
        body["username"] = username.strip()
    resolved_role = _resolve_role(role)
    if resolved_role is not None:
        body["role"] = resolved_role
    if active is not None:
        body["is_active"] = active
    if not body:
        editable = "--username" if me else "--role or --active/--inactive"
        output.die(
            f"nothing to update — pass {editable}",
            output.EXIT_USAGE,
        )
    path = USER_ME_PATH if me else _user_path(user_id)
    flags.emit(client_mod.call(flags.client(), "PATCH", path, body=body))


@users_app.command("rm")
def rm(
    ctx: typer.Context,
    user_id: Annotated[int, typer.Argument(help="User id to delete.")],
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Delete a user account (asks for confirmation unless --yes).

    The API refuses to delete the last remaining admin.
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
    output.confirm(f"Delete user {user_id}?", yes=flags.yes)
    result = client_mod.call(flags.client(), "DELETE", _user_path(user_id))
    flags.emit(result if result is not None else {"status": "deleted", "id": user_id})


@users_app.command("revoke-sessions")
def revoke_sessions(
    ctx: typer.Context,
    user_id: Annotated[int, typer.Argument(help="User id whose sessions are revoked.")],
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Revoke every active session of a user (admin; asks for confirmation unless --yes)."""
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
    output.confirm(f"Revoke ALL sessions of user {user_id}?", yes=flags.yes)
    result = client_mod.call(flags.client(), "DELETE", f"{_user_path(user_id)}/sessions")
    flags.emit(result if result is not None else {"status": "revoked", "id": user_id})


users_app.command("list", hidden=True)(ls)
users_app.command("create", hidden=True)(new)
users_app.command("update", hidden=True)(edit)
users_app.command("delete", hidden=True)(rm)
