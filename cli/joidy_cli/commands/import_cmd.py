# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
"""``joidy import`` — import external exports into the vault (#2493)."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from .. import client as client_mod
from .. import config, output
from ..options import ApiUrlOpt, Flags, JQOpt, JSONOpt, NoColorOpt, OutputOpt, TokenOpt, YesOpt

import_app = typer.Typer(
    help="Import external exports (Notion 'Markdown & CSV') into the vault.",
    no_args_is_help=True,
)


@import_app.command("notion")
def notion(
    ctx: typer.Context,
    path: Annotated[
        str | None,
        typer.Argument(
            help="Path of the unzipped Notion export directory. Vault-relative, or an absolute path "
            "under the vault — it must be visible to the API container (stage it inside the vault mount). "
            "Mutually exclusive with --zip."
        ),
    ] = None,
    zip_file: Annotated[
        Path | None,
        typer.Option(
            "--zip",
            help="Upload a local Notion export .zip instead of importing a staged directory — "
            "the API unzips it inside the vault and runs the same pipeline.",
            exists=True,
            file_okay=True,
            dir_okay=False,
            resolve_path=True,
        ),
    ] = None,
    folder: Annotated[
        str,
        typer.Option("--folder", "-f", help="Vault folder to import into."),
    ] = "Notion",
    dry_run: Annotated[
        bool,
        typer.Option("--dry-run", help="Compute the import report without writing any files."),
    ] = False,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Import a Notion "Markdown & CSV" export into the vault.

    Either stage the unzipped export inside the vault first and pass its path
    (``joidy import notion staging/notion-export``), or upload the ``.zip``
    Notion gives you directly (``joidy import notion --zip ~/Downloads/export.zip``).
    The report lists created/updated/skipped/failed vault-relative paths plus
    warnings; user files are never overwritten.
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
    if (path is None) == (zip_file is None):
        output.die(
            "exactly one of PATH or --zip is required",
            output.EXIT_USAGE,
            hint="joidy import notion staging/export  — or —  joidy import notion --zip export.zip",
        )
    if zip_file is not None:
        with zip_file.open("rb") as fh:
            flags.emit(
                client_mod.call(
                    flags.client(),
                    "POST",
                    "/vault/import/notion/upload",
                    files={"file": (zip_file.name, fh, "application/zip")},
                    data={
                        "target_folder": folder,
                        "dry_run": "true" if dry_run else "false",
                    },
                    timeout=config.get_timeout(300.0),
                )
            )
        return
    body = {"export_path": path, "target_folder": folder, "dry_run": dry_run}
    flags.emit(
        client_mod.call(
            flags.client(),
            "POST",
            "/vault/import/notion",
            body=body,
            timeout=config.get_timeout(300.0),
        )
    )
