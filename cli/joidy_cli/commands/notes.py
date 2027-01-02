"""``joidy notes`` — note capture, search, and management against ``/notes``."""

from __future__ import annotations

import sys
from typing import Annotated

import typer

from .. import client as client_mod
from .. import config, output
from ..options import ApiUrlOpt, Flags, JQOpt, JSONOpt, NoColorOpt, OutputOpt, TokenOpt, YesOpt

notes_app = typer.Typer(
    help="Create, list, search, edit and delete notes (aliases: list, create, delete).",
    no_args_is_help=True,
)

# Bulk and rebuild calls process hundreds of notes server-side — they outlive
# the 15s default request timeout on large vaults. JOIDY_API_TIMEOUT overrides
# this floor (#2310).
BULK_TIMEOUT = 120.0


def _require_title(title: str | None) -> str:
    if title is not None:
        return title
    if output.is_interactive():
        return typer.prompt("Title")
    output.die("--title is required in non-interactive mode", output.EXIT_USAGE)
    raise AssertionError("unreachable")


def _read_content(content: str | None) -> str:
    if content == "-":
        return sys.stdin.read()
    if content is not None:
        return content
    if output.is_interactive():
        return typer.prompt("Content", default="", show_default=False)
    return ""


@notes_app.command("ls")
def ls(
    ctx: typer.Context,
    tag: Annotated[str | None, typer.Option("--tag", help="Filter by tag name.")] = None,
    source_path: Annotated[str | None, typer.Option("--source-path", help="Filter by vault path.")] = None,
    limit: Annotated[int, typer.Option("--limit", min=1, max=1000)] = 100,
    skip: Annotated[int, typer.Option("--skip", min=0)] = 0,
    updated_since: Annotated[
        str | None,
        typer.Option(
            "--updated-since",
            help="Incremental sync cursor (ISO-8601, inclusive): only notes changed since then, oldest first.",
        ),
    ] = None,
    include_content: Annotated[
        bool,
        typer.Option("--include-content", help="Include note bodies (the API defers them by default)."),
    ] = False,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """List notes (newest first; ``--updated-since`` switches to the incremental sync pull)."""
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
    params: dict = {"limit": limit, "skip": skip}
    if include_content:
        params["include_content"] = "true"
    if tag:
        params["tag"] = tag
    if source_path:
        params["source_path"] = source_path
    if updated_since:
        params["updated_since"] = updated_since
    flags.emit(client_mod.call(flags.client(), "GET", "/notes/", params=params))


@notes_app.command("new")
def new(
    ctx: typer.Context,
    title: Annotated[str | None, typer.Option("--title", "-t", help="Note title.")] = None,
    content: Annotated[
        str | None,
        typer.Option("--content", "-c", help="Note body; '-' reads it from stdin."),
    ] = None,
    tag: Annotated[list[str] | None, typer.Option("--tag", help="Tag to attach (repeatable).")] = None,
    client_request_id: Annotated[
        str | None,
        typer.Option(
            "--client-request-id",
            help="Idempotency key (UUID): retrying with the same key replays the first response, no duplicate.",
        ),
    ] = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Create a note. Example: cat note.md | joidy notes new --title T --content - --json"""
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
    body = {
        "title": _require_title(title),
        "content": _read_content(content),
        "tags": tag or [],
        "source": "api",
    }
    if client_request_id is not None:
        body["client_request_id"] = client_request_id
    flags.emit(client_mod.call(flags.client(), "POST", "/notes/", body=body))


@notes_app.command("get")
def get(
    ctx: typer.Context,
    note_id: Annotated[int, typer.Argument(help="Note ID.")],
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Fetch a single note by ID."""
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
    flags.emit(client_mod.call(flags.client(), "GET", f"/notes/{note_id}"))


@notes_app.command("edit")
def edit(
    ctx: typer.Context,
    note_id: Annotated[int, typer.Argument(help="Note ID.")],
    title: Annotated[str | None, typer.Option("--title", "-t")] = None,
    content: Annotated[str | None, typer.Option("--content", "-c", help="New body; '-' reads stdin.")] = None,
    tag: Annotated[list[str] | None, typer.Option("--tag", help="Replace tag set (repeatable).")] = None,
    expected_updated_at: Annotated[
        str | None,
        typer.Option(
            "--expected-updated-at",
            help="Optimistic etag (the note's updated_at); the API refuses with 409 on mismatch.",
        ),
    ] = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Update a note's title, content, and/or tags."""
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
    body: dict = {}
    if title is not None:
        body["title"] = title
    if content is not None:
        body["content"] = sys.stdin.read() if content == "-" else content
    if tag is not None:
        body["tags"] = tag
    if expected_updated_at is not None:
        body["expected_updated_at"] = expected_updated_at
    if not body:
        output.die("nothing to update — pass --title, --content or --tag", output.EXIT_USAGE)
    flags.emit(client_mod.call(flags.client(), "PUT", f"/notes/{note_id}", body=body))


@notes_app.command("rm")
def rm(
    ctx: typer.Context,
    note_id: Annotated[int | None, typer.Argument(help="Note ID.")] = None,
    path: Annotated[
        str | None,
        typer.Option("--path", help="Delete the note whose source_path matches this vault path, instead of an ID."),
    ] = None,
    expected_updated_at: Annotated[
        str | None,
        typer.Option(
            "--expected-updated-at",
            help="Optimistic etag for --path deletes (the note's updated_at); the API refuses with 409 on mismatch.",
        ),
    ] = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Delete a note by ID or vault path (asks for confirmation unless --yes).

    ``--path`` deletes atomically by ``source_path`` (no TOCTOU between a
    lookup and the delete); pair it with ``--expected-updated-at`` for an
    optimistic-concurrency check.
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
    if path is not None:
        if note_id is not None:
            output.die("pass either a note ID or --path, not both", output.EXIT_USAGE)
        output.confirm(f"Delete note at path '{path}'?", yes=flags.yes)
        params: dict = {"source_path": path}
        if expected_updated_at is not None:
            params["expected_updated_at"] = expected_updated_at
        flags.emit(client_mod.call(flags.client(), "DELETE", "/notes/by-path", params=params))
        return
    if expected_updated_at is not None:
        output.die("--expected-updated-at requires --path", output.EXIT_USAGE)
    if note_id is None:
        output.die("a note ID or --path is required", output.EXIT_USAGE)
    output.confirm(f"Delete note {note_id}?", yes=flags.yes)
    client_mod.call(flags.client(), "DELETE", f"/notes/{note_id}")
    flags.emit({"status": "deleted", "id": note_id})


@notes_app.command("search")
def search(
    ctx: typer.Context,
    query: Annotated[str, typer.Argument(help="Semantic search query.")],
    limit: Annotated[int, typer.Option("--limit", min=1, max=100, help="Max results.")] = 10,
    threshold: Annotated[float, typer.Option("--threshold", help="Max cosine distance threshold.")] = 0.3,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Semantic search over notes via pgvector embeddings."""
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
    body = {"query": query, "limit": limit, "threshold": threshold}
    flags.emit(client_mod.call(flags.client(), "POST", "/notes/search/semantic", body=body))


@notes_app.command("backlinks")
def backlinks(
    ctx: typer.Context,
    note_id: Annotated[int, typer.Argument(help="Note ID.")],
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """List notes that link to this note."""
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
    flags.emit(client_mod.call(flags.client(), "GET", f"/notes/{note_id}/backlinks"))


@notes_app.command("similar")
def similar(
    ctx: typer.Context,
    note_id: Annotated[int, typer.Argument(help="Note ID.")],
    limit: Annotated[int, typer.Option("--limit", min=1, max=100)] = 5,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Find semantically similar notes."""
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
    flags.emit(client_mod.call(flags.client(), "GET", f"/notes/{note_id}/similar", params={"limit": limit}))


@notes_app.command("collaborators")
def collaborators(
    ctx: typer.Context,
    note_id: Annotated[int, typer.Argument(help="Note ID.")],
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """List collaborators currently connected to a note."""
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
    flags.emit(client_mod.call(flags.client(), "GET", f"/notes/{note_id}/collaborators"))


@notes_app.command("shares")
def shares(
    ctx: typer.Context,
    note_id: Annotated[int, typer.Argument(help="Note ID.")],
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """List active share links for a note."""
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
    flags.emit(client_mod.call(flags.client(), "GET", f"/notes/{note_id}/shares"))


@notes_app.command("share")
def share(
    ctx: typer.Context,
    note_id: Annotated[int, typer.Argument(help="Note ID.")],
    role: Annotated[str, typer.Option("--role", help="Collaborator role: viewer or editor.")] = "viewer",
    label: Annotated[str | None, typer.Option("--label", help="Optional label for the share link.")] = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Create a collaborative share link for a note."""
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
    if role not in ("viewer", "editor"):
        output.die("--role must be 'viewer' or 'editor'", output.EXIT_USAGE)
    body: dict = {"role": role}
    if label is not None:
        body["label"] = label
    flags.emit(client_mod.call(flags.client(), "POST", f"/notes/{note_id}/shares", body=body))


@notes_app.command("share-update")
def share_update(
    ctx: typer.Context,
    note_id: Annotated[int, typer.Argument(help="Note ID.")],
    share_id: Annotated[int, typer.Argument(help="Share ID.")],
    role: Annotated[str | None, typer.Option("--role", help="Updated role: viewer or editor.")] = None,
    label: Annotated[str | None, typer.Option("--label", help="Updated label.")] = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Update a note share link's role or label."""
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
    body: dict = {}
    if role is not None:
        if role not in ("viewer", "editor"):
            output.die("--role must be 'viewer' or 'editor'", output.EXIT_USAGE)
        body["role"] = role
    if label is not None:
        body["label"] = label
    if not body:
        output.die("nothing to update — pass --role or --label", output.EXIT_USAGE)
    flags.emit(client_mod.call(flags.client(), "PATCH", f"/notes/{note_id}/shares/{share_id}", body=body))


@notes_app.command("unshare")
def unshare(
    ctx: typer.Context,
    note_id: Annotated[int, typer.Argument(help="Note ID.")],
    share_id: Annotated[int, typer.Argument(help="Share ID.")],
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Revoke a collaborative share link for a note."""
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
    output.confirm(f"Revoke share {share_id} on note {note_id}?", yes=flags.yes)
    client_mod.call(flags.client(), "DELETE", f"/notes/{note_id}/shares/{share_id}")
    flags.emit({"status": "deleted", "note_id": note_id, "share_id": share_id})


@notes_app.command("rebuild-derived")
def rebuild_derived(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Rebuild derived note data (tag co-occurrences, skills) server-side."""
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
    flags.emit(
        client_mod.call(
            flags.client(),
            "POST",
            "/notes/rebuild-derived",
            timeout=config.get_timeout(BULK_TIMEOUT),
        )
    )


@notes_app.command("bulk-delete")
def bulk_delete(
    ctx: typer.Context,
    note_ids: Annotated[list[int], typer.Argument(help="Note IDs to delete (max 500).")],
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Delete many notes in one request (asks for confirmation unless --yes)."""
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
    output.confirm(f"Delete {len(note_ids)} notes?", yes=flags.yes)
    flags.emit(
        client_mod.call(
            flags.client(),
            "POST",
            "/notes/bulk-delete",
            body={"ids": note_ids},
            timeout=config.get_timeout(BULK_TIMEOUT),
        )
    )


def _require_tags(tags: list[str] | None) -> list[str]:
    if tags:
        return tags
    output.die("at least one --tag is required", output.EXIT_USAGE)
    raise AssertionError("unreachable")


@notes_app.command("bulk-tag")
def bulk_tag(
    ctx: typer.Context,
    note_ids: Annotated[list[int], typer.Argument(help="Note IDs to tag (max 500).")],
    tag: Annotated[list[str] | None, typer.Option("--tag", help="Tag to add (repeatable, max 50).")] = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Add tags to many notes in one request."""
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
    body = {"ids": note_ids, "tags": _require_tags(tag)}
    flags.emit(
        client_mod.call(
            flags.client(),
            "POST",
            "/notes/bulk-tag",
            body=body,
            timeout=config.get_timeout(BULK_TIMEOUT),
        )
    )


@notes_app.command("bulk-untag")
def bulk_untag(
    ctx: typer.Context,
    note_ids: Annotated[list[int], typer.Argument(help="Note IDs to untag (max 500).")],
    tag: Annotated[list[str] | None, typer.Option("--tag", help="Tag to remove (repeatable, max 50).")] = None,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Remove tags from many notes in one request."""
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
    body = {"ids": note_ids, "tags": _require_tags(tag)}
    flags.emit(
        client_mod.call(
            flags.client(),
            "POST",
            "/notes/bulk-untag",
            body=body,
            timeout=config.get_timeout(BULK_TIMEOUT),
        )
    )


@notes_app.command("accept-tag")
def accept_tag(
    ctx: typer.Context,
    note_id: Annotated[int, typer.Argument(help="Note ID.")],
    tag: Annotated[str, typer.Option("--tag", help="AI-suggested tag name to accept.")],
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Accept an AI-suggested tag on a note (awards XP)."""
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
    flags.emit(client_mod.call(flags.client(), "POST", f"/notes/{note_id}/accept-tag", params={"tag_name": tag}))


@notes_app.command("source-paths")
def source_paths(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """List every non-null source_path stored in the notes table."""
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
    flags.emit(client_mod.call(flags.client(), "GET", "/notes/source-paths"))


embeddings_app = typer.Typer(
    help="Embedding pipeline admin: retry failures and manage the dead-letter queue.",
    no_args_is_help=True,
)
notes_app.add_typer(embeddings_app, name="embeddings")


@embeddings_app.command("retry-failed")
def embeddings_retry_failed(
    ctx: typer.Context,
    limit: Annotated[int, typer.Option("--limit", min=1, help="Max failed notes to requeue.")] = 20,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Requeue notes whose embedding generation failed (up to --limit)."""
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
    flags.emit(client_mod.call(flags.client(), "POST", "/notes/embeddings/retry-failed", params={"limit": limit}))


@embeddings_app.command("dead-letters")
def embeddings_dead_letters(
    ctx: typer.Context,
    limit: Annotated[int, typer.Option("--limit", min=1, help="Max entries to return.")] = 50,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """List embedding failures that exceeded the max retry attempts."""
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
    flags.emit(client_mod.call(flags.client(), "GET", "/notes/embeddings/dead-letters", params={"limit": limit}))


@embeddings_app.command("reset")
def embeddings_dead_letter_reset(
    ctx: typer.Context,
    note_id: Annotated[int, typer.Argument(help="Note ID of the dead-letter entry to reset.")],
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Reset one dead-lettered embedding failure so it can be retried."""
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
    flags.emit(client_mod.call(flags.client(), "POST", f"/notes/embeddings/dead-letters/{note_id}/reset"))


@embeddings_app.command("purge")
def embeddings_dead_letters_purge(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Purge the whole embedding dead-letter queue (asks for confirmation unless --yes)."""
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
    output.confirm("Purge all embedding dead-letter entries?", yes=flags.yes)
    flags.emit(client_mod.call(flags.client(), "DELETE", "/notes/embeddings/dead-letters"))


# Standard verb aliases (hidden from --help to keep output crisp).
notes_app.command("list", hidden=True)(ls)
notes_app.command("create", hidden=True)(new)
notes_app.command("delete", hidden=True)(rm)
