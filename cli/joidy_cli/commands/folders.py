"""``joidy folders`` — vault folder management against ``/folders``."""

from __future__ import annotations

from typing import Annotated
from urllib.parse import quote

import typer

from .. import client as client_mod
from .. import output
from ..options import ApiUrlOpt, Flags, JQOpt, JSONOpt, NoColorOpt, OutputOpt, TokenOpt, YesOpt

folders_app = typer.Typer(
    help="List, create, rename and delete vault folders (aliases: list, create, rename, delete).",
    no_args_is_help=True,
)


@folders_app.command("ls")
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
    """List vault folders."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(client_mod.call(flags.client(), "GET", "/folders/"))


@folders_app.command("new")
def new(
    ctx: typer.Context,
    path: Annotated[str, typer.Argument(help="Vault-relative folder path.")],
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Create a vault folder."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(client_mod.call(flags.client(), "POST", "/folders/", body={"path": path}))


@folders_app.command("rm")
def rm(
    ctx: typer.Context,
    path: Annotated[str, typer.Argument(help="Vault-relative folder path.")],
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Delete a vault folder (asks for confirmation unless --yes)."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    if path.startswith("/"):
        output.die("folder path must be vault-relative (cannot start with '/')", output.EXIT_USAGE)
    output.confirm(f"Delete vault folder '{path}'?", yes=flags.yes)
    encoded_path = quote(path.rstrip("/"), safe="/")
    result = client_mod.call(flags.client(), "DELETE", f"/folders/{encoded_path}")
    flags.emit(result if result is not None else {"status": "deleted", "path": path})


@folders_app.command("mv")
def mv(
    ctx: typer.Context,
    old_path: Annotated[str, typer.Argument(help="Current vault-relative folder path.")],
    new_path: Annotated[str, typer.Argument(help="New vault-relative folder path (nested moves allowed).")],
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Rename/move a vault folder on disk; managed-folder settings follow."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    for path in (old_path, new_path):
        if path.startswith("/"):
            output.die("folder paths must be vault-relative (cannot start with '/')", output.EXIT_USAGE)
    result = client_mod.call(
        flags.client(),
        "POST",
        "/folders/rename",
        body={"old_path": old_path.rstrip("/"), "new_path": new_path.rstrip("/")},
    )
    flags.emit(result if result is not None else {"status": "ok"})


folders_app.command("list", hidden=True)(ls)
folders_app.command("create", hidden=True)(new)
folders_app.command("delete", hidden=True)(rm)
folders_app.command("rename", hidden=True)(mv)
