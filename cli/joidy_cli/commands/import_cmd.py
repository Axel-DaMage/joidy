# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
"""``joidy import`` — import external exports into the vault (#2493)."""

from __future__ import annotations

from typing import Annotated

import typer

from .. import client as client_mod
from .. import config
from ..options import ApiUrlOpt, Flags, JQOpt, JSONOpt, NoColorOpt, OutputOpt, TokenOpt, YesOpt

import_app = typer.Typer(
    help="Import external exports (Notion 'Markdown & CSV') into the vault.",
    no_args_is_help=True,
)


@import_app.command("notion")
def notion(
    ctx: typer.Context,
    path: Annotated[
        str,
        typer.Argument(
            help="Path of the unzipped Notion export directory. Vault-relative, or an absolute path "
            "under the vault — it must be visible to the API container (stage it inside the vault mount)."
        ),
    ],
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
    """Import a Notion "Markdown & CSV" export staged inside the vault.

    Unzip the Notion export into a folder inside the vault first (e.g.
    ``<vault>/staging/notion-export``), then run ``joidy import notion
    staging/notion-export``. The report lists created/updated/skipped/failed
    vault-relative paths plus warnings; user files are never overwritten.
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
