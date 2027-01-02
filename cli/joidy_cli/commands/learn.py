"""``joidy learn`` — Learning Paths (bottom-up mastery DAG) against ``/learn``.

CLI parity for the #2713 surface (#2721): catalog reads (``paths``, ``show``,
``tree``, ``graph``, ``next``), the study loop (``open``, ``items``, ``check``,
``done``, ``reset``, ``forget``) and custom authoring
(``paths create|edit|rm|export``, ``concepts add|edit|rm``, ``requires add|rm``).

The API keys catalog mutations by numeric id while the study surface reads by
slug; every ``<concept>``/``<path>`` argument here accepts either — a numeric
value goes straight to the endpoint, a slug is resolved through
``GET /learn/paths`` + the path detail payload (``--path`` scopes and speeds up
the lookup, and is required when a concept slug exists in several paths).

Whole curricula are declared in one TOML document — the same schema the
bundled seeds use (``api/seed_data/learning_paths/*.toml``): ``paths export``
dumps a visible path (system catalog included) into that format and
``paths create --file`` applies it back over the existing endpoints.
"""

from __future__ import annotations

import re
import sys
import tomllib
from pathlib import Path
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


def _find_path_record(client: client_mod.ApiClient, ref: str) -> dict[str, Any] | None:
    """The ``/learn/paths`` row matching a slug or numeric id, or None."""
    for path in client_mod.call(client, "GET", "/learn/paths") or []:
        if path.get("slug") == ref or str(path.get("id")) == ref:
            return path
    return None


# ─── Curriculum TOML (seed schema) — parse/validate + render ─────────────────
#
# Same file shape ``services/learn_seed_service`` validates for the bundled
# catalog, minus the filename-stem rule and the non-empty ``study_items``
# requirement (the API allows user concepts with an empty checklist).
# ``source_url``/``license`` are accepted as provenance metadata but never
# persisted — the Concept model has no columns for them.

_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
MAX_PATH_SLUG_LENGTH = 100
MAX_CONCEPT_SLUG_LENGTH = 150
_PATH_TOML_KEYS = frozenset({"slug", "title", "domain", "description", "icon", "sort_order", "concepts"})
_CONCEPT_TOML_KEYS = frozenset({"slug", "title", "summary", "source_url", "license", "study_items", "requires"})
_CONCEPT_TOML_REQUIRED = frozenset({"slug", "title"})


def _str_list(value: Any) -> list[str] | None:
    """``value`` as a list of strings, or None when malformed (empty is ok)."""
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        return None
    return list(value)


def _load_curriculum(file: Path) -> dict[str, Any]:
    """Parse and validate a curriculum TOML for ``paths create --file``.

    Collects every structural problem (unknown/missing keys, bad or duplicate
    slugs, dangling ``requires``, self-edges, cycles via topological
    reduction) and dies once listing them all — fast feedback before a single
    API call is made.
    """
    try:
        with file.open("rb") as fh:
            raw = tomllib.load(fh)
    except OSError as exc:
        output.die(f"cannot read '{file}': {exc}", output.EXIT_ERROR)
    except tomllib.TOMLDecodeError as exc:
        output.die(f"'{file}': malformed TOML — {exc}", output.EXIT_USAGE)
    if not isinstance(raw, dict):
        output.die(f"'{file}': expected a TOML table at top level", output.EXIT_USAGE)

    problems: list[str] = []
    unknown = sorted(set(raw) - _PATH_TOML_KEYS)
    if unknown:
        problems.append(f"unknown path-level key(s) {unknown}")

    slug = raw.get("slug")
    if not isinstance(slug, str) or not _SLUG_RE.match(slug) or len(slug) > MAX_PATH_SLUG_LENGTH:
        problems.append(f"invalid path slug {slug!r} (expected lowercase kebab-case, ≤{MAX_PATH_SLUG_LENGTH} chars)")
        slug = None
    title = raw.get("title")
    if not isinstance(title, str) or not title.strip():
        problems.append("'title' must be a non-empty string")
    for key in ("domain", "description", "icon"):
        if raw.get(key) is not None and not isinstance(raw[key], str):
            problems.append(f"'{key}' must be a string")
    sort_order = raw.get("sort_order")
    if sort_order is not None and (not isinstance(sort_order, int) or isinstance(sort_order, bool)):
        problems.append("'sort_order' must be an integer")

    raw_concepts = raw.get("concepts", [])
    if not isinstance(raw_concepts, list):
        problems.append("'concepts' must be an array of tables ([[concepts]])")
        raw_concepts = []

    concepts: list[dict[str, Any]] = []
    seen: set[str] = set()
    requires_map: dict[str, list[str]] = {}
    for index, entry in enumerate(raw_concepts):
        where = f"concept #{index + 1}"
        if not isinstance(entry, dict):
            problems.append(f"{where}: expected a TOML table, got {type(entry).__name__}")
            continue
        cslug = entry.get("slug")
        if not isinstance(cslug, str) or not _SLUG_RE.match(cslug) or len(cslug) > MAX_CONCEPT_SLUG_LENGTH:
            problems.append(
                f"{where}: invalid slug {cslug!r} (expected lowercase kebab-case, ≤{MAX_CONCEPT_SLUG_LENGTH} chars)"
            )
            continue
        where = f"concept {cslug!r}"
        if cslug in seen:
            problems.append(f"{where}: duplicate slug in file")
        seen.add(cslug)
        unknown = sorted(set(entry) - _CONCEPT_TOML_KEYS)
        if unknown:
            problems.append(f"{where}: unknown key(s) {unknown}")
        missing = sorted(_CONCEPT_TOML_REQUIRED - set(entry))
        if missing:
            problems.append(f"{where}: missing required key(s) {missing}")
        ctitle = entry.get("title")
        if not isinstance(ctitle, str) or not ctitle.strip():
            problems.append(f"{where}: 'title' must be a non-empty string")
        if entry.get("summary") is not None and not isinstance(entry["summary"], str):
            problems.append(f"{where}: 'summary' must be a string")
        study_items = _str_list(entry.get("study_items", []))
        if study_items is None:
            problems.append(f"{where}: 'study_items' must be a list of strings")
            study_items = []
        requires = _str_list(entry.get("requires", []))
        if requires is None:
            problems.append(f"{where}: 'requires' must be a list of slug strings")
            requires = []
        if cslug in requires:
            problems.append(f"{where}: cannot require itself")
        requires_map[cslug] = requires
        concepts.append(
            {
                "slug": cslug,
                "title": ctitle.strip() if isinstance(ctitle, str) else "",
                "summary": entry.get("summary"),
                "study_items": study_items,
                "requires": requires,
            }
        )

    for cslug, requires in requires_map.items():
        for req in requires:
            if req not in requires_map:
                problems.append(f"concept {cslug!r}: dangling requires {req!r} (unknown slug)")

    # Cycle check via topological reduction — leftover nodes sit on or
    # downstream of a cycle.
    resolved: set[str] = set()
    remaining = set(requires_map)
    while remaining:
        ready = {s for s in remaining if all(r in resolved for r in requires_map[s])}
        if not ready:
            problems.append(f"prerequisite graph is cyclic — unresolvable concepts: {sorted(remaining)}")
            break
        resolved |= ready
        remaining -= ready

    if problems:
        listing = "; ".join(problems[:8])
        if len(problems) > 8:
            listing += f" (+{len(problems) - 8} more)"
        output.die(f"'{file}': {len(problems)} validation problem(s): {listing}", output.EXIT_USAGE)

    return {
        "slug": slug,
        "title": title.strip() if isinstance(title, str) else "",
        "domain": raw.get("domain"),
        "description": raw.get("description"),
        "icon": raw.get("icon"),
        "sort_order": sort_order,
        "concepts": concepts,
    }


def _toml_str(value: str) -> str:
    escaped = (
        value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\r", "\\r").replace("\t", "\\t")
    )
    return f'"{escaped}"'


def _toml_str_list(values: list[str]) -> str:
    return "[" + ", ".join(_toml_str(v) for v in values) + "]"


def _render_path_toml(detail: dict[str, Any]) -> str:
    """Render a ``GET /learn/paths/{slug}`` payload as seed-schema TOML.

    ``prerequisite_ids`` resolve back to slugs through the same payload so the
    document round-trips through ``paths create --file`` unchanged.
    """
    concepts = sorted(detail.get("concepts") or [], key=lambda c: (c.get("sort_order", 0), c.get("id", 0)))
    slug_by_id = {c["id"]: c["slug"] for c in concepts}
    lines = [
        "# joidy learn export — learning-path curriculum (seed TOML format).",
        "# Re-apply with: joidy learn paths create --file <file>.toml",
        f"slug = {_toml_str(str(detail['slug']))}",
        f"title = {_toml_str(str(detail['title']))}",
    ]
    for key in ("domain", "description", "icon"):
        if detail.get(key) is not None:
            lines.append(f"{key} = {_toml_str(str(detail[key]))}")
    lines.append(f"sort_order = {int(detail.get('sort_order') or 0)}")
    for concept in concepts:
        lines.extend(
            (
                "",
                "[[concepts]]",
                f"slug = {_toml_str(str(concept['slug']))}",
                f"title = {_toml_str(str(concept['title']))}",
            )
        )
        if concept.get("summary") is not None:
            lines.append(f"summary = {_toml_str(str(concept['summary']))}")
        lines.append(f"study_items = {_toml_str_list([str(i) for i in concept.get('study_items') or []])}")
        requires = sorted(slug_by_id[pid] for pid in concept.get("prerequisite_ids") or [] if pid in slug_by_id)
        lines.append(f"requires = {_toml_str_list(requires)}")
    return "\n".join(lines) + "\n"


def _path_concept_ids(client: client_mod.ApiClient, path_slug: str) -> dict[str, int]:
    """Slug-or-id → id map for every concept in one path."""
    detail = client_mod.call(client, "GET", f"/learn/paths/{path_slug}")
    refs: dict[str, int] = {}
    for concept in detail.get("concepts") or []:
        refs[str(concept["slug"])] = concept["id"]
        refs[str(concept["id"])] = concept["id"]
    return refs


def _apply_curriculum(flags: Flags, file: Path, *, update: bool, dry_run: bool) -> None:
    """Orchestrate ``paths create --file`` over the existing /learn endpoints."""
    defn = _load_curriculum(file)
    api_client = flags.client()
    record = _find_path_record(api_client, defn["slug"])
    if record is not None and not record.get("is_custom"):
        output.die(
            f"learning path slug '{defn['slug']}' is used by the system catalog",
            output.EXIT_ERROR,
            hint="Pick a different 'slug' in the file.",
        )

    existing_by_slug: dict[str, dict[str, Any]] = {}
    existing_edges: set[tuple[int, int]] = set()
    if record is not None:
        detail = client_mod.call(api_client, "GET", f"/learn/paths/{record['slug']}")
        for concept in detail.get("concepts") or []:
            existing_by_slug[concept["slug"]] = concept
            for pid in concept.get("prerequisite_ids") or []:
                existing_edges.add((concept["id"], pid))

    to_create = [c for c in defn["concepts"] if c["slug"] not in existing_by_slug]
    kept = [c for c in defn["concepts"] if c["slug"] in existing_by_slug]
    id_by_slug = {cslug: c["id"] for cslug, c in existing_by_slug.items()}
    edges_existing = sum(
        1
        for cdef in kept
        for req in cdef["requires"]
        if req in id_by_slug and (existing_by_slug[cdef["slug"]]["id"], id_by_slug[req]) in existing_edges
    )
    edges_total = sum(len(c["requires"]) for c in defn["concepts"])

    if dry_run:
        flags.emit(
            {
                "dry_run": True,
                "file": str(file),
                "path_slug": defn["slug"],
                "path_action": "reuse" if record is not None else "create",
                "concepts_create": [c["slug"] for c in to_create],
                "concepts_update" if update else "concepts_skip": [c["slug"] for c in kept],
                "edges_add": edges_total - edges_existing,
                "edges_skip": edges_existing,
            }
        )
        return

    if record is None:
        body: dict[str, Any] = {"slug": defn["slug"], "title": defn["title"]}
        for key in ("domain", "description", "icon"):
            if defn.get(key) is not None:
                body[key] = defn[key]
        created_path = client_mod.call(api_client, "POST", "/learn/paths", body=body)
        path_id = created_path["id"]
        if defn.get("sort_order") is not None:
            client_mod.call(api_client, "PATCH", f"/learn/paths/{path_id}", body={"sort_order": defn["sort_order"]})
    else:
        path_id = record["id"]
        if update:
            patch = {
                key: defn[key]
                for key in ("title", "description", "domain", "icon", "sort_order")
                if defn.get(key) is not None
            }
            if patch:
                client_mod.call(api_client, "PATCH", f"/learn/paths/{path_id}", body=patch)

    created_n = skipped_n = updated_n = 0
    for index, cdef in enumerate(defn["concepts"]):
        existing = existing_by_slug.get(cdef["slug"])
        if existing is None:
            body = {"slug": cdef["slug"], "title": cdef["title"], "sort_order": index}
            if cdef.get("summary") is not None:
                body["summary"] = cdef["summary"]
            if cdef["study_items"]:
                body["study_items"] = cdef["study_items"]
            created = client_mod.call(api_client, "POST", f"/learn/paths/{path_id}/concepts", body=body)
            id_by_slug[cdef["slug"]] = created["id"]
            created_n += 1
        elif update:
            patch = {"title": cdef["title"], "sort_order": index}
            if cdef.get("summary") is not None:
                patch["summary"] = cdef["summary"]
            if cdef["study_items"]:
                patch["study_items"] = cdef["study_items"]
            client_mod.call(api_client, "PATCH", f"/learn/concepts/{existing['id']}", body=patch)
            updated_n += 1
        else:
            skipped_n += 1

    edges_added = edges_skipped = 0
    for cdef in defn["concepts"]:
        concept_id = id_by_slug[cdef["slug"]]
        for req in cdef["requires"]:
            prerequisite_id = id_by_slug[req]
            if (concept_id, prerequisite_id) in existing_edges:
                edges_skipped += 1
                continue
            client_mod.call(
                api_client,
                "POST",
                f"/learn/concepts/{concept_id}/requires",
                body={"prerequisite_id": prerequisite_id},
            )
            edges_added += 1

    flags.emit(
        {
            "path_id": path_id,
            "path_slug": defn["slug"],
            "path_action": "reuse" if record is not None else "create",
            "concepts_created": created_n,
            "concepts_skipped": skipped_n,
            "concepts_updated": updated_n,
            "edges_added": edges_added,
            "edges_skipped": edges_skipped,
        }
    )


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
    file: Annotated[
        Path | None,
        typer.Option("--file", "-f", help="Author the whole path from a curriculum TOML file (seed schema)."),
    ] = None,
    update: Annotated[
        bool,
        typer.Option(
            "--update",
            help="With --file: also patch mutable fields of the existing path/concepts to match the file.",
        ),
    ] = False,
    dry_run: Annotated[
        bool,
        typer.Option("--dry-run", help="With --file: emit the create/skip/edge plan without mutating anything."),
    ] = False,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Create a user-authored learning path.

    With ``--file`` the whole curriculum is declared in one TOML document in
    the seed schema (``api/seed_data/learning_paths/*.toml``):

        slug = "rust-basics"
        title = "Rust basics"
        domain = "programming"      # optional; description/icon/sort_order too

        \\[\\[concepts]]
        slug = "variables"          # kebab-case, unique within the file
        title = "Variables y tipos"
        summary = "..."             # optional
        study_items = ["Read the chapter", "Write a let binding"]
        requires = []               # slugs defined in this file (DAG)

    The apply is additive and idempotent: when the slug already names a path
    you own, existing concepts and edges are skipped (never removed or
    duplicated — a safe re-run converges without side effects); pass
    ``--update`` to also patch mutable fields of existing rows to match the
    file. ``--dry-run`` emits the plan with zero writes.
    """
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    if file is not None:
        if any(v is not None for v in (title, slug, description, domain, icon)):
            output.die(
                "--file carries the path metadata — drop --title/--slug/--description/--domain/--icon",
                output.EXIT_USAGE,
            )
        _apply_curriculum(flags, file, update=update, dry_run=dry_run)
        return
    if update or dry_run:
        output.die("--update/--dry-run only apply together with --file", output.EXIT_USAGE)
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


@paths_app.command("export")
def paths_export(
    ctx: typer.Context,
    path: PathArg,
    out: Annotated[Path | None, typer.Option("--out", help="Write the TOML to a file instead of stdout.")] = None,
    raw: Annotated[
        bool,
        typer.Option("--raw", help="Write raw TOML to stdout even when JSON is the resolved format."),
    ] = False,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Export a learning path as curriculum TOML in the seed schema.

    The document round-trips through ``joidy learn paths create --file``:
    path metadata plus each concept's slug/title/summary/study_items and its
    ``requires`` edges resolved back to slugs. Works on system-catalog paths
    too (export is read-only — re-importing under a new slug creates a
    user-owned copy).
    """
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    api_client = flags.client()
    record = _find_path_record(api_client, path)
    if record is None:
        output.die(f"Learning path '{path}' not found", output.EXIT_NOT_FOUND, status=404)
    detail = client_mod.call(api_client, "GET", f"/learn/paths/{record['slug']}")
    toml_text = _render_path_toml(detail)
    if out is not None:
        # Refuse to clobber without confirmation — checked before writing, the
        # same contract `export notes --out` follows (atomic tmp + rename).
        if out.exists():
            output.confirm(f"Overwrite existing file '{out}'?", yes=flags.yes)
        tmp = out.with_name(f"{out.name}.tmp")
        try:
            tmp.write_text(toml_text, encoding="utf-8")
            tmp.replace(out)
        except OSError as exc:
            tmp.unlink(missing_ok=True)
            output.die(f"cannot write export to '{out}': {exc}", output.EXIT_ERROR)
        flags.emit(
            {"status": "ok", "slug": detail["slug"], "path": str(out), "concepts": len(detail.get("concepts") or [])}
        )
        return
    mode = output.resolve_format(json_mode=flags.json or flags.jq is not None, output_format=flags.output_format)
    if not raw and mode == "json":
        flags.emit({"slug": detail["slug"], "concepts": len(detail.get("concepts") or []), "toml": toml_text})
    else:
        typer.echo(toml_text, nl=False)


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
    requires: Annotated[
        list[str] | None,
        typer.Option("--requires", help="Prerequisite slug(s)/id(s) in the same path — repeatable or comma-separated."),
    ] = None,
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
    created = client_mod.call(api_client, "POST", f"/learn/paths/{path_id}/concepts", body=body)
    refs = [ref.strip() for group in (requires or []) for ref in group.split(",") if ref.strip()]
    if refs:
        record = _find_path_record(api_client, path)
        if record is None:
            output.die(f"Learning path '{path}' not found", output.EXIT_NOT_FOUND, status=404)
        ref_ids = _path_concept_ids(api_client, record["slug"])
        added = 0
        for ref in refs:
            prerequisite_id = ref_ids.get(ref)
            if prerequisite_id is None:
                output.die(
                    f"prerequisite '{ref}' not found in path '{record['slug']}'",
                    output.EXIT_NOT_FOUND,
                    status=404,
                )
            client_mod.call(
                api_client,
                "POST",
                f"/learn/concepts/{created['id']}/requires",
                body={"prerequisite_id": prerequisite_id},
            )
            added += 1
        created["requires_added"] = added
    flags.emit(created)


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


@requires_app.command("rm")
def requires_rm(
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
    """Remove a prerequisite edge — removing it can unlock the dependent."""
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
    output.confirm(
        f"Remove prerequisite '{prerequisite}' (id={prerequisite_id}) from concept '{concept}' (id={concept_id})?",
        yes=flags.yes,
    )
    client_mod.call(api_client, "DELETE", f"/learn/concepts/{concept_id}/requires/{prerequisite_id}")
    flags.emit({"status": "deleted", "concept_id": concept_id, "prerequisite_id": prerequisite_id})
