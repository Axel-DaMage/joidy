"""``joidy upload`` — attach images/files to notes via ``/upload`` (#2495).

``--target vault`` writes into the vault attachments dir
(``VAULT_ATTACHMENTS_FOLDER``, default ``attachments/``) and returns a
vault-relative reference (``vault_path``) plus a ready-to-insert portable
markdown snippet (``markdown``); ``--target uploads`` keeps the legacy
``UPLOAD_DIR`` + ``/uploads/…`` URL behaviour.
"""

from __future__ import annotations

import mimetypes
from pathlib import Path
from typing import Annotated, Literal

import typer

from .. import client as client_mod
from .. import output
from ..options import ApiUrlOpt, Flags, JQOpt, JSONOpt, NoColorOpt, OutputOpt, TokenOpt, YesOpt

upload_app = typer.Typer(
    help="Upload images/files as note attachments (to /uploads or the vault attachments dir).",
    no_args_is_help=True,
)

TargetOpt = Annotated[
    Literal["uploads", "vault"],
    typer.Option(
        "--target",
        help="Storage target: 'uploads' = legacy UPLOAD_DIR (/uploads/…); "
        "'vault' = the vault attachments dir (default attachments/, #2495).",
    ),
]

FileArg = Annotated[Path, typer.Argument(help="Local file to upload.", exists=True, dir_okay=False)]


def _upload(flags: Flags, endpoint: str, file: Path, target: str) -> None:
    if file.is_dir():
        output.die(f"'{file}' is a directory — expected a file", output.EXIT_USAGE)
    mime = mimetypes.guess_type(file.name)[0] or "application/octet-stream"
    try:
        content = file.read_bytes()
    except OSError as exc:
        output.die(f"cannot read '{file}': {exc}", output.EXIT_USAGE)
    result = client_mod.call(
        flags.client(),
        "POST",
        endpoint,
        params={"target": target},
        files={"file": (file.name, content, mime)},
    )
    flags.emit(result)


@upload_app.command("image")
def image(
    ctx: typer.Context,
    file: FileArg,
    target: TargetOpt = "vault",
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Upload an image (validated image/* types, ≤ upload_max_image_bytes)."""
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
    _upload(flags, "/upload/image", file, target)


@upload_app.command("file")
def file(
    ctx: typer.Context,
    file: FileArg,
    target: TargetOpt = "vault",
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Upload a non-image attachment (pdf/text/office types, ≤ upload_max_file_bytes)."""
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
    _upload(flags, "/upload/file", file, target)
