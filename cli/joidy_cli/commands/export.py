"""``joidy export`` — export notes as markdown, html, or zip against ``/export``."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from .. import client as client_mod
from .. import config, output
from ..options import ApiUrlOpt, Flags, JQOpt, JSONOpt, NoColorOpt, OutputOpt, TokenOpt, YesOpt

export_app = typer.Typer(help="Export notes in markdown, HTML, or zip format.", no_args_is_help=True)

FORMATS = ("markdown", "html", "zip")
# Full-vault exports can take far longer than the 15s default request timeout;
# JOIDY_API_TIMEOUT overrides this floor for very large vaults (#2310).
EXPORT_TIMEOUT = 300.0


@export_app.command("notes")
def export_notes(
    ctx: typer.Context,
    fmt: Annotated[str, typer.Option("--format", "-f", help="Export format: markdown, html, or zip.")] = "markdown",
    out: Annotated[Path | None, typer.Option("--out", help="Write export bytes to a file path.")] = None,
    raw: Annotated[
        bool,
        typer.Option("--raw", help="Write the raw export body to stdout even when JSON is the resolved format."),
    ] = False,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Export all notes as markdown, HTML, or zip archive."""
    flags = Flags.make(
        ctx, json=json, output_format=output_format, jq=jq, yes=yes, no_color=no_color, api_url=api_url, token=token
    )
    f = fmt.lower().strip()
    if f not in FORMATS:
        output.die(f"invalid --format '{fmt}' (allowed: {', '.join(FORMATS)})", output.EXIT_USAGE)
    if f == "zip" and out is None:
        output.die("--out is required for zip exports", output.EXIT_USAGE)
    raw_bytes: bytes = client_mod.call(
        flags.client(),
        "GET",
        f"/export/notes/{f}",
        timeout=config.get_timeout(EXPORT_TIMEOUT),
        raw=True,
    )
    if out is not None:
        out.write_bytes(raw_bytes)
        flags.emit({"status": "ok", "format": f, "path": str(out), "bytes": len(raw_bytes)})
        return
    text = raw_bytes.decode("utf-8", errors="replace")
    mode = output.resolve_format(json_mode=flags.json or flags.jq is not None, output_format=flags.output_format)
    if not raw and mode == "json":
        flags.emit({"format": f, "bytes": len(raw_bytes), "content": text})
    else:
        typer.echo(text)
