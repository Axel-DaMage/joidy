"""``joidy sync`` — vault sync status, conflict resolution, and manual sync triggers."""

from __future__ import annotations

import sys
from typing import Annotated, Any

import typer

from .. import client as client_mod
from .. import output
from ..options import ApiUrlOpt, Flags, JQOpt, JSONOpt, NoColorOpt, OutputOpt, TokenOpt, YesOpt

sync_app = typer.Typer(help="Inspect vault sync state, resolve conflicts, and trigger sync.", no_args_is_help=True)

RESOLUTIONS = ("keep_local", "keep_remote", "merge")


@sync_app.command("status")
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
    """Show last sync time, pending conflict count, and total synced notes."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(client_mod.call(flags.client(), "GET", "/sync/status"))


@sync_app.command("tombstones")
def tombstones(
    ctx: typer.Context,
    since: Annotated[
        str | None,
        typer.Option("--since", help="Incremental cursor (ISO-8601, inclusive): only deletions since then."),
    ] = None,
    entity_type: Annotated[
        str | None,
        typer.Option("--entity-type", help="Narrow the pull to one entity kind (e.g. note, goal)."),
    ] = None,
    limit: Annotated[int, typer.Option("--limit", min=1, max=1000)] = 200,
    offset: Annotated[int, typer.Option("--offset", min=0)] = 0,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """List deletion tombstones for incremental client sync (oldest first)."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    params: dict[str, Any] = {"limit": limit, "offset": offset}
    if since is not None:
        params["since"] = since
    if entity_type is not None:
        params["entity_type"] = entity_type
    flags.emit(client_mod.call(flags.client(), "GET", "/sync/tombstones", params=params))


@sync_app.command("conflicts")
def conflicts(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """List notes with unresolved sync conflicts."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(client_mod.call(flags.client(), "GET", "/sync/conflicts"))


@sync_app.command("resolve")
def resolve(
    ctx: typer.Context,
    note_id: Annotated[int, typer.Argument(help="Note ID with a sync conflict.")],
    resolution: Annotated[str, typer.Option("--resolution", "-r", help="keep_local, keep_remote, or merge.")],
    merged_content: Annotated[
        str | None,
        typer.Option("--merged-content", help="Merged body for --resolution merge ('-' reads stdin)."),
    ] = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Resolve a sync conflict for a note."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    res = resolution.lower().strip()
    if res not in RESOLUTIONS:
        output.die(f"invalid --resolution '{resolution}' (allowed: {', '.join(RESOLUTIONS)})", output.EXIT_USAGE)
    body: dict[str, Any] = {"resolution": res}
    if merged_content is not None:
        body["merged_content"] = sys.stdin.read() if merged_content == "-" else merged_content
    if res == "merge" and not body.get("merged_content"):
        output.die("--merged-content is required when --resolution is merge", output.EXIT_USAGE)
    flags.emit(client_mod.call(flags.client(), "POST", f"/sync/resolve/{note_id}", body=body))


@sync_app.command("trigger")
def trigger(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Trigger a vault pull and skill-tree sync."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    api_client = flags.client()
    result: dict[str, Any] = {}
    try:
        result["vault_pull"] = api_client.request("POST", "/vault/git/pull", body={})
    except client_mod.ApiError as exc:
        # Only degrade when the endpoint is absent on this API (not configured /
        # not implemented). Everything else — unreachable API, 5xx, auth, other
        # 4xx — is a real failure and must exit non-zero (#2368).
        if exc.status not in (404, 501):
            output.die(str(exc), exc.exit_code, hint=exc.hint, status=exc.status)
        result["vault_pull"] = {"skipped": True, "reason": str(exc)}
    result["skills_sync"] = client_mod.call(api_client, "POST", "/skills/sync")
    flags.emit(result)
