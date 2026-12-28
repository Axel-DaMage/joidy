"""``joidy vault`` — vault git sync and generated-file writes against ``/vault/*``."""

from __future__ import annotations

import sys
from typing import Annotated

import typer

from .. import client as client_mod
from .. import output
from ..options import ApiUrlOpt, Flags, JQOpt, JSONOpt, NoColorOpt, OutputOpt, TokenOpt, YesOpt

vault_app = typer.Typer(
    help="Manage the vault's GitHub git link, sync triggers, and generated vault files.",
    no_args_is_help=True,
)


def _require_repo_url(repo_url: str | None) -> str:
    if repo_url is not None:
        return repo_url
    if sys.stdin.isatty():
        return typer.prompt("Repository URL")
    output.die("--repo-url is required when stdin is not a TTY", output.EXIT_USAGE)
    raise AssertionError("unreachable")


@vault_app.command("link")
def link(
    ctx: typer.Context,
    repo_url: Annotated[str | None, typer.Option("--repo-url", help="https:// URL of the GitHub repo.")] = None,
    branch: Annotated[str | None, typer.Option("--branch", help="Branch to sync (default: remote default).")] = None,
    vault_id: Annotated[str, typer.Option("--vault-id")] = "default",
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Link a GitHub repo as the vault's git remote (#768)."""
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
    body: dict = {"repo_url": _require_repo_url(repo_url), "vault_id": vault_id}
    if branch is not None:
        body["branch"] = branch
    flags.emit(client_mod.call(flags.client(), "POST", "/vault/git/link", body=body))


@vault_app.command("unlink")
def unlink(
    ctx: typer.Context,
    vault_id: Annotated[str, typer.Option("--vault-id")] = "default",
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Remove the vault's git link (asks for confirmation unless --yes)."""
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
    output.confirm(f"Remove the git link for vault '{vault_id}'?", yes=flags.yes)
    flags.emit(client_mod.call(flags.client(), "DELETE", "/vault/git/link", params={"vault_id": vault_id}))


@vault_app.command("status")
def status(
    ctx: typer.Context,
    vault_id: Annotated[str, typer.Option("--vault-id")] = "default",
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Show the vault git-sync state (branch, ahead/behind, dirty, conflict)."""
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
    flags.emit(client_mod.call(flags.client(), "GET", "/vault/git/status", params={"vault_id": vault_id}))


def _trigger(path: str, flags: Flags, body: dict | None = None) -> None:
    flags.emit(client_mod.call(flags.client(), "POST", path, body=body if body is not None else {}))


@vault_app.command("pull")
def pull(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Trigger a manual vault pull via the worker."""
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
    _trigger("/vault/git/pull", flags)


@vault_app.command("push")
def push(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Trigger a manual vault push via the worker."""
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
    _trigger("/vault/git/push", flags)


@vault_app.command("commit")
def commit(
    ctx: typer.Context,
    message: Annotated[str | None, typer.Option("--message", "-m", help="Commit message override.")] = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Trigger a manual vault commit via the worker."""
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
    _trigger("/vault/git/commit", flags, {"message": message})


@vault_app.command("write-daily")
def write_daily(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Generate/refresh today's daily note in the vault."""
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
    flags.emit(client_mod.call(flags.client(), "POST", "/vault/write-daily"))


@vault_app.command("write-objectives")
def write_objectives(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Write objectives summary files to the vault."""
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
    flags.emit(client_mod.call(flags.client(), "POST", "/vault/write-objectives"))


@vault_app.command("write-skills")
def write_skills(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Write skill-tree files to the vault."""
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
    flags.emit(client_mod.call(flags.client(), "POST", "/vault/write-skills"))


@vault_app.command("restore-goals")
def restore_goals(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Restore goals from vault objective files."""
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
    flags.emit(client_mod.call(flags.client(), "POST", "/vault/restore-goals"))
