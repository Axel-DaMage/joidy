"""``joidy tags`` — tag management and knowledge graph against ``/tags``."""

from __future__ import annotations

import sys
from typing import Annotated, Any

import typer

from .. import client as client_mod
from .. import output
from ..options import ApiUrlOpt, Flags, JQOpt, JSONOpt, NoColorOpt, OutputOpt, TokenOpt, YesOpt

tags_app = typer.Typer(help="List, create, organize and inspect tags (aliases: list, create).", no_args_is_help=True)


def _require_name(name: str | None) -> str:
    if name is not None:
        return name
    if sys.stdin.isatty():
        return typer.prompt("Tag name")
    output.die("--name is required when stdin is not a TTY", output.EXIT_USAGE)
    raise AssertionError("unreachable")


def _build_tree(tags: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_id: dict[int, dict[str, Any]] = {}
    for t in tags:
        node = {**t, "children": []}
        by_id[int(t["id"])] = node
    roots: list[dict[str, Any]] = []
    for node in by_id.values():
        pid = node.get("parent_id")
        if pid is not None and int(pid) in by_id:
            by_id[int(pid)]["children"].append(node)
        else:
            roots.append(node)
    return roots


@tags_app.command("ls")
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
    """List all tags with note counts."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(client_mod.call(flags.client(), "GET", "/tags/"))


@tags_app.command("new")
def new(
    ctx: typer.Context,
    name: Annotated[str | None, typer.Option("--name", "-n", help="Tag name.")] = None,
    parent_id: Annotated[int | None, typer.Option("--parent-id", help="Optional parent tag ID.")] = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Create a tag."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    body: dict[str, Any] = {"name": _require_name(name)}
    if parent_id is not None:
        body["parent_id"] = parent_id
    flags.emit(client_mod.call(flags.client(), "POST", "/tags/", body=body))


@tags_app.command("set-parent")
def set_parent(
    ctx: typer.Context,
    tag_id: Annotated[int, typer.Argument(help="Tag ID.")],
    parent_id: Annotated[int | None, typer.Option("--parent-id", help="Parent tag ID (omit to clear parent).")] = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Set or clear a tag's parent in the hierarchy."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    params: dict[str, Any] = {}
    if parent_id is not None:
        params["parent_id"] = parent_id
    flags.emit(client_mod.call(flags.client(), "PUT", f"/tags/{tag_id}/parent", params=params))


@tags_app.command("tree")
def tree(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Show the tag hierarchy as a tree."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    tags = client_mod.call(flags.client(), "GET", "/tags/") or []
    flags.emit(_build_tree(tags))


@tags_app.command("graph")
def graph(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Fetch the full knowledge graph (tag + note nodes and edges)."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(client_mod.call(flags.client(), "GET", "/tags/graph"))


tags_app.command("list", hidden=True)(ls)
tags_app.command("create", hidden=True)(new)
