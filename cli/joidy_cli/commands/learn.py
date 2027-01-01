"""``joidy learn`` — Learning Paths (bottom-up mastery DAG) against ``/learn``.

CLI parity for the #2713 surface (#2721): catalog reads (``paths``, ``show``,
``tree``, ``graph``, ``next``), the study loop (``open``, ``items``, ``check``,
``done``, ``reset``, ``forget``) and custom authoring
(``paths create|edit|rm``, ``concepts add|edit|rm``, ``requires add``).

The API keys catalog mutations by numeric id while the study surface reads by
slug; every ``<concept>``/``<path>`` argument here accepts either — a numeric
value goes straight to the endpoint, a slug is resolved through
``GET /learn/paths`` + the path detail payload (``--path`` scopes and speeds up
the lookup, and is required when a concept slug exists in several paths).
"""

from __future__ import annotations

import sys
from typing import Annotated, Any

import typer

from .. import client as client_mod
from .. import output
from ..options import ApiUrlOpt, Flags, JQOpt, JSONOpt, NoColorOpt, OutputOpt, TokenOpt, YesOpt

learn_app = typer.Typer(
    help="Learning paths — catalog, study frontier and mastery progress (aliases: master, paths list).",
    no_args_is_help=True,
)

PathOpt = Annotated[
    str | None,
    typer.Option("--path", help="Path slug — scopes concept-slug resolution (required on slug collisions)."),
]
ConceptArg = Annotated[str, typer.Argument(help="Concept slug or numeric id.")]
PathArg = Annotated[str, typer.Argument(help="Path slug or numeric id.")]


# ─── Slug/id resolution ──────────────────────────────────────────────────────


def _path_id(client: client_mod.ApiClient, ref: str) -> int:
    """Resolve a path ref (numeric id or slug) to its id."""
    if ref.isdigit():
        return int(ref)
    paths = client_mod.call(client, "GET", "/learn/paths")
    for path in paths or []:
        if path.get("slug") == ref:
            return path["id"]
    output.die(f"Learning path '{ref}' not found", output.EXIT_NOT_FOUND, status=404)


def _find_concept(client: client_mod.ApiClient, ref: str, path_slug: str | None) -> dict[str, Any]:
    """Resolve a concept ref to its detail payload (from the path detail).

    Accepts a slug or a numeric id. Slugs are unique per path, not globally —
    without ``--path`` every visible path is scanned so a collision is
    reported instead of silently picking one.
    """
    paths = client_mod.call(client, "GET", "/learn/paths")
    matches: list[dict[str, Any]] = []
    for path in paths or []:
        if path_slug is not None and path.get("slug") != path_slug:
            continue
        detail = client_mod.call(client, "GET", f"/learn/paths/{path['slug']}")
        for concept in detail.get("concepts") or []:
            if concept.get("slug") == ref or str(concept.get("id")) == ref:
                concept = dict(concept)
                concept["path_slug"] = path["slug"]
                matches.append(concept)
    if not matches:
        scope = f" in path '{path_slug}'" if path_slug else ""
        output.die(f"Concept '{ref}' not found{scope}", output.EXIT_NOT_FOUND, status=404)
    ids = {m["id"] for m in matches}
    if len(ids) > 1:
        where = ", ".join(sorted(m["path_slug"] for m in matches))
        output.die(
            f"Concept slug '{ref}' exists in several paths ({where})",
            output.EXIT_USAGE,
            hint="Pass --path <path-slug> to disambiguate, or use the numeric concept id.",
        )
    return matches[0]


def _concept_id(client: client_mod.ApiClient, ref: str, path_slug: str | None) -> int:
    """Numeric refs pass through untouched; slugs go through :func:`_find_concept`."""
    if ref.isdigit():
        return int(ref)
    return _find_concept(client, ref, path_slug)["id"]


def _require_title(title: str | None) -> str:
    if title is not None:
        return title
    if output.is_interactive():
        return typer.prompt("Title")
    output.die("--title is required in non-interactive mode", output.EXIT_USAGE)
    raise AssertionError("unreachable")


# ─── Prerequisite-tree rendering (human modes only; --json emits the DAG) ─────


def _tree_glyphs() -> tuple[str, str, str]:
    encoding = (getattr(sys.stdout, "encoding", None) or "").lower()
    if encoding.startswith("utf"):
        return "├── ", "└── ", "│   "
    return "|-- ", "`-- ", "|   "


def _render_tree(graph: dict[str, Any]) -> list[str]:
    """Indent the mastery DAG fundamentals-first: roots are concepts that
    require nothing, children are the dependents each node unlocks.

    Shared subtrees (a mastered node feeding several parents) are expanded
    once and marked on later sightings — the input is a DAG, not a tree.
    """
    branch, last, cont = _tree_glyphs()
    nodes = {n["id"]: n for n in graph.get("nodes") or []}
    dependents: dict[int, list[int]] = {}
    has_prerequisite: set[int] = set()
    for edge in graph.get("edges") or []:
        dependents.setdefault(edge["target"], []).append(edge["source"])
        has_prerequisite.add(edge["source"])

    def ordered(ids: list[int]) -> list[int]:
        return sorted(ids, key=lambda i: (str(nodes[i].get("title", "")).lower(), i))

    roots = ordered([i for i in nodes if i not in has_prerequisite])
    lines: list[str] = []
    expanded: set[int] = set()

    def label(node_id: int) -> str:
        node = nodes[node_id]
        return f"{node.get('title')} ({node.get('slug')}) [{node.get('state')}]"

    def walk(node_id: int, prefix: str, connector: str) -> None:
        if node_id in expanded:
            lines.append(f"{prefix}{connector}{label(node_id)} — see above")
            return
        expanded.add(node_id)
        lines.append(f"{prefix}{connector}{label(node_id)}")
        children = ordered(dependents.get(node_id, []))
        for idx, child in enumerate(children):
            tail = idx == len(children) - 1
            walk(child, prefix + ("    " if connector == last else cont), last if tail else branch)

    for idx, root in enumerate(roots):
        walk(root, "", last if idx == len(roots) - 1 else branch)
    # Unreached nodes (defensive — a stray cross-path edge or cycle) still list.
    leftovers = ordered([i for i in nodes if i not in expanded])
    for node_id in leftovers:
        lines.append(f"{last}{label(node_id)}")
    return lines


# ─── Catalog reads ───────────────────────────────────────────────────────────

paths_app = typer.Typer(
    help="List learning paths (bare `joidy learn paths`) and author custom ones.",
    invoke_without_command=True,
    no_args_is_help=False,
)
learn_app.add_typer(paths_app, name="paths")

concepts_app = typer.Typer(help="Author concepts inside a custom path.", no_args_is_help=True)
learn_app.add_typer(concepts_app, name="concepts")

requires_app = typer.Typer(help="Manage prerequisite edges inside a custom path.", no_args_is_help=True)
learn_app.add_typer(requires_app, name="requires")


def _list_paths(flags: Flags) -> None:
    flags.emit(client_mod.call(flags.client(), "GET", "/learn/paths"))


@paths_app.callback()
def paths(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Bare `joidy learn paths` lists visible paths with progress aggregates."""
    if ctx.invoked_subcommand is not None:
        return
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    _list_paths(flags)


@paths_app.command("ls")
def paths_ls(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """List visible learning paths (system catalog + own) with progress."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    _list_paths(flags)


@paths_app.command("create")
def paths_create(
    ctx: typer.Context,
    title: Annotated[str | None, typer.Option("--title", "-t", help="Path title.")] = None,
    slug: Annotated[str | None, typer.Option("--slug", help="Explicit slug (derived from title by default).")] = None,
    description: Annotated[str | None, typer.Option("--description", "-d")] = None,
    domain: Annotated[str | None, typer.Option("--domain", help="Knowledge domain (e.g. programming).")] = None,
    icon: Annotated[str | None, typer.Option("--icon")] = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Create a user-authored learning path."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    body: dict[str, Any] = {"title": _require_title(title)}
    if slug is not None:
        body["slug"] = slug
    if description is not None:
        body["description"] = description
    if domain is not None:
        body["domain"] = domain
    if icon is not None:
        body["icon"] = icon
    flags.emit(client_mod.call(flags.client(), "POST", "/learn/paths", body=body))


@paths_app.command("edit")
def paths_edit(
    ctx: typer.Context,
    path: PathArg,
    title: Annotated[str | None, typer.Option("--title", "-t")] = None,
    description: Annotated[str | None, typer.Option("--description", "-d")] = None,
    domain: Annotated[str | None, typer.Option("--domain")] = None,
    icon: Annotated[str | None, typer.Option("--icon")] = None,
    sort_order: Annotated[int | None, typer.Option("--sort-order")] = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Update mutable fields of a path you own (slug is immutable)."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    body: dict[str, Any] = {}
    if title is not None:
        body["title"] = title
    if description is not None:
        body["description"] = description
    if domain is not None:
        body["domain"] = domain
    if icon is not None:
        body["icon"] = icon
    if sort_order is not None:
        body["sort_order"] = sort_order
    if not body:
        output.die("nothing to update — pass at least one field flag", output.EXIT_USAGE)
    api_client = flags.client()
    path_id = _path_id(api_client, path)
    flags.emit(client_mod.call(api_client, "PATCH", f"/learn/paths/{path_id}", body=body))


@paths_app.command("rm")
def paths_rm(
    ctx: typer.Context,
    path: PathArg,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Delete a path you own — cascades concepts, edges and progress."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    api_client = flags.client()
    path_id = _path_id(api_client, path)
    output.confirm(f"Delete learning path '{path}' (id={path_id})?", yes=flags.yes)
    client_mod.call(api_client, "DELETE", f"/learn/paths/{path_id}")
    flags.emit({"status": "deleted", "id": path_id})


paths_app.command("list", hidden=True)(paths_ls)


@learn_app.command("show")
def show(
    ctx: typer.Context,
    path_slug: Annotated[str, typer.Argument(help="Path slug.")],
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Path detail: metadata plus each concept's state and checklist."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(client_mod.call(flags.client(), "GET", f"/learn/paths/{path_slug}"))


@learn_app.command("tree")
def tree(
    ctx: typer.Context,
    path_slug: Annotated[str, typer.Argument(help="Path slug.")],
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Prerequisite tree for a path (indented fundamentals-first view).

    ``--json`` / ``--jq`` emit the raw nodes/edges DAG payload instead.
    """
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    graph = client_mod.call(flags.client(), "GET", f"/learn/paths/{path_slug}/graph")
    mode = output.resolve_format(json_mode=flags.json or flags.jq is not None, output_format=flags.output_format)
    if mode == "json":
        flags.emit(graph)
        return
    lines = _render_tree(graph if isinstance(graph, dict) else {})
    if not lines:
        typer.echo("(no concepts)")
        return
    for line in lines:
        typer.echo(line)


@learn_app.command("graph")
def graph(
    ctx: typer.Context,
    path_slug: Annotated[str | None, typer.Argument(help="Path slug — omit for the global overview.")] = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Raw graph payload: global per-path aggregates, or nodes/edges for one path."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    endpoint = "/learn/graph" if path_slug is None else f"/learn/paths/{path_slug}/graph"
    flags.emit(client_mod.call(flags.client(), "GET", endpoint))


@learn_app.command("next")
def next_(
    ctx: typer.Context,
    limit: Annotated[int, typer.Option("--limit", min=1, max=100, help="Max concepts to return.")] = 20,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """The study frontier: concepts currently available across all paths."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(client_mod.call(flags.client(), "GET", "/learn/next", params={"limit": limit}))


# ─── Study loop ──────────────────────────────────────────────────────────────


@learn_app.command("open")
def open_(
    ctx: typer.Context,
    concept: ConceptArg,
    path: PathOpt = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Open a concept: materialize progress and its managed vault note."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    api_client = flags.client()
    concept_id = _concept_id(api_client, concept, path)
    flags.emit(client_mod.call(api_client, "POST", f"/learn/concepts/{concept_id}/open"))


@learn_app.command("items")
def items(
    ctx: typer.Context,
    concept: ConceptArg,
    path: PathOpt = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Show a concept's study checklist (items, checked indices, state)."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    flags.emit(_find_concept(flags.client(), concept, path))


@learn_app.command("check")
def check(
    ctx: typer.Context,
    concept: ConceptArg,
    index: Annotated[int, typer.Argument(help="Checklist item index (0-based) to toggle.")],
    path: PathOpt = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Toggle one study-checklist item on a concept (PUT …/items)."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    api_client = flags.client()
    detail = _find_concept(api_client, concept, path)
    total = len(detail.get("study_items") or [])
    if index < 0 or index >= total:
        output.die(
            f"item index {index} out of range — checklist has {total} item(s)",
            output.EXIT_USAGE,
            hint="Run `joidy learn items <concept>` to list indices.",
        )
    done = set(detail.get("done_items") or [])
    if index in done:
        done.remove(index)
    else:
        done.add(index)
    flags.emit(client_mod.call(api_client, "PUT", f"/learn/concepts/{detail['id']}/items", body={"done": sorted(done)}))


@learn_app.command("done")
def done(
    ctx: typer.Context,
    concept: ConceptArg,
    path: PathOpt = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Mark a concept mastered — dependents unlock automatically (alias: master)."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    api_client = flags.client()
    concept_id = _concept_id(api_client, concept, path)
    flags.emit(client_mod.call(api_client, "POST", f"/learn/concepts/{concept_id}/master"))


@learn_app.command("reset")
def reset(
    ctx: typer.Context,
    concept: ConceptArg,
    path: PathOpt = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Un-master a concept; merely-available dependents re-lock."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    api_client = flags.client()
    concept_id = _concept_id(api_client, concept, path)
    flags.emit(client_mod.call(api_client, "POST", f"/learn/concepts/{concept_id}/reset"))


@learn_app.command("forget")
def forget(
    ctx: typer.Context,
    concept: ConceptArg,
    path: PathOpt = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Drop the whole progress row for a concept (asks unless --yes)."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    api_client = flags.client()
    concept_id = _concept_id(api_client, concept, path)
    output.confirm(f"Drop all progress for concept '{concept}' (id={concept_id})?", yes=flags.yes)
    client_mod.call(api_client, "DELETE", f"/learn/concepts/{concept_id}/progress")
    flags.emit({"status": "deleted", "id": concept_id})


learn_app.command("master", hidden=True)(done)


# ─── Custom authoring ────────────────────────────────────────────────────────


@concepts_app.command("add")
def concepts_add(
    ctx: typer.Context,
    path: PathArg,
    title: Annotated[str | None, typer.Option("--title", "-t", help="Concept title.")] = None,
    slug: Annotated[str | None, typer.Option("--slug", help="Explicit slug (derived from title by default).")] = None,
    summary: Annotated[str | None, typer.Option("--summary", "-s")] = None,
    item: Annotated[list[str] | None, typer.Option("--item", help="Study checklist entry (repeatable).")] = None,
    sort_order: Annotated[int | None, typer.Option("--sort-order")] = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Add a concept to a path you own."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    api_client = flags.client()
    path_id = _path_id(api_client, path)
    body: dict[str, Any] = {"title": _require_title(title)}
    if slug is not None:
        body["slug"] = slug
    if summary is not None:
        body["summary"] = summary
    if item:
        body["study_items"] = item
    if sort_order is not None:
        body["sort_order"] = sort_order
    flags.emit(client_mod.call(api_client, "POST", f"/learn/paths/{path_id}/concepts", body=body))


@concepts_app.command("edit")
def concepts_edit(
    ctx: typer.Context,
    concept: ConceptArg,
    title: Annotated[str | None, typer.Option("--title", "-t")] = None,
    summary: Annotated[str | None, typer.Option("--summary", "-s")] = None,
    item: Annotated[list[str] | None, typer.Option("--item", help="Replace the whole checklist (repeatable).")] = None,
    sort_order: Annotated[int | None, typer.Option("--sort-order")] = None,
    path: PathOpt = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Update mutable fields of a concept inside a path you own."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    body: dict[str, Any] = {}
    if title is not None:
        body["title"] = title
    if summary is not None:
        body["summary"] = summary
    if item is not None:
        body["study_items"] = item
    if sort_order is not None:
        body["sort_order"] = sort_order
    if not body:
        output.die("nothing to update — pass at least one field flag", output.EXIT_USAGE)
    api_client = flags.client()
    concept_id = _concept_id(api_client, concept, path)
    flags.emit(client_mod.call(api_client, "PATCH", f"/learn/concepts/{concept_id}", body=body))


@concepts_app.command("rm")
def concepts_rm(
    ctx: typer.Context,
    concept: ConceptArg,
    path: PathOpt = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Delete a concept — cascades its edges and progress rows."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    api_client = flags.client()
    concept_id = _concept_id(api_client, concept, path)
    output.confirm(f"Delete concept '{concept}' (id={concept_id})?", yes=flags.yes)
    client_mod.call(api_client, "DELETE", f"/learn/concepts/{concept_id}")
    flags.emit({"status": "deleted", "id": concept_id})


@requires_app.command("add")
def requires_add(
    ctx: typer.Context,
    concept: ConceptArg,
    prerequisite: Annotated[str, typer.Argument(help="Prerequisite concept slug or numeric id.")],
    path: PathOpt = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Add a prerequisite edge; the API rejects cycles and cross-path links."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    api_client = flags.client()
    if concept.isdigit():
        concept_id = int(concept)
        concept_path = path
    else:
        found = _find_concept(api_client, concept, path)
        concept_id = found["id"]
        concept_path = found.get("path_slug")
    prerequisite_id = _concept_id(api_client, prerequisite, concept_path)
    flags.emit(
        client_mod.call(
            api_client, "POST", f"/learn/concepts/{concept_id}/requires", body={"prerequisite_id": prerequisite_id}
        )
    )
