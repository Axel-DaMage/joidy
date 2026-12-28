"""``joidy inbox`` — unified inbox listing and triage against ``/inbox``."""

from __future__ import annotations

from typing import Annotated, Any

import typer

from .. import client as client_mod
from .. import output
from ..options import ApiUrlOpt, Flags, JQOpt, JSONOpt, NoColorOpt, OutputOpt, TokenOpt, YesOpt

inbox_app = typer.Typer(help="List and triage unified inbox items (notes, goals, vault files).", no_args_is_help=True)

KINDS = ("note", "goal", "file")
ACTIONS = ("task_today", "goal", "keep_note", "delete")


@inbox_app.command("ls")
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
    """List all merged inbox items."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(client_mod.call(flags.client(), "GET", "/inbox"))


@inbox_app.command("triage")
def triage(
    ctx: typer.Context,
    kind: Annotated[str, typer.Option("--kind", "-k", help="Item kind: note, goal, or file.")],
    action: Annotated[str, typer.Option("--action", "-a", help="Action: task_today, goal, keep_note, or delete.")],
    ref_id: Annotated[int | None, typer.Option("--ref-id", help="Note or goal ID (required for note/goal).")] = None,
    rel_path: Annotated[str | None, typer.Option("--rel-path", help="Vault-relative path (required for file).")] = None,
    target_folder: Annotated[str | None, typer.Option("--target-folder", help="Destination vault folder.")] = None,
    context: Annotated[str, typer.Option("--context", help="Goal context: ANY, MORNING, or NIGHT.")] = "ANY",
    priority: Annotated[int, typer.Option("--priority", min=0, max=99)] = 0,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Apply a triage action to one inbox item."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    k = kind.lower().strip()
    a = action.lower().strip()
    if k not in KINDS:
        output.die(f"invalid --kind '{kind}' (allowed: {', '.join(KINDS)})", output.EXIT_USAGE)
    if a not in ACTIONS:
        output.die(f"invalid --action '{action}' (allowed: {', '.join(ACTIONS)})", output.EXIT_USAGE)
    if k in ("note", "goal") and ref_id is None:
        output.die("--ref-id is required when --kind is note or goal", output.EXIT_USAGE)
    if k == "file" and not rel_path:
        output.die("--rel-path is required when --kind is file", output.EXIT_USAGE)
    if a == "delete":
        output.confirm(f"Delete inbox {k} item?", yes=flags.yes)
    body: dict[str, Any] = {
        "kind": k,
        "action": a,
        "context": context.upper(),
        "priority": priority,
    }
    if ref_id is not None:
        body["ref_id"] = ref_id
    if rel_path is not None:
        body["rel_path"] = rel_path
    if target_folder is not None:
        body["target_folder"] = target_folder
    flags.emit(client_mod.call(flags.client(), "POST", "/inbox/triage", body=body))


inbox_app.command("list", hidden=True)(ls)
