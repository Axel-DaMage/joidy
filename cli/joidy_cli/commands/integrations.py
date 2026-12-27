"""``joidy integrations`` — connection state of external integrations."""

from __future__ import annotations

import json as json_mod
from pathlib import Path
from typing import Annotated

import typer

from .. import client as client_mod
from .. import output
from ..options import ApiUrlOpt, Flags, JQOpt, JSONOpt, TokenOpt, YesOpt

integrations_app = typer.Typer(
    help="Inspect external integration connections (Google, Gmail, Calendar, Contacts, Obsidian plugins).",
    no_args_is_help=True,
)

plugins_app = typer.Typer(
    help="Inspect and update discovered Obsidian plugins (/integrations/obsidian/plugins).",
    no_args_is_help=True,
)
integrations_app.add_typer(plugins_app, name="plugins")

# Stable key → status endpoint mapping. The response schema mirrors the API:
# each key carries the raw status payload for that integration.
STATUS_ENDPOINTS = {
    "google": "/integrations/google/status",
    "calendar": "/integrations/google/calendar/status",
    "gmail": "/integrations/gmail/status",
    "contacts": "/integrations/contacts/status",
}


@integrations_app.command("status")
def status(
    ctx: typer.Context,
    json: JSONOpt = False,
    jq: JQOpt = None,
    yes: YesOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Combined connection state for the Google-backed integrations.

    ``connected`` reflects whether the stored OAuth grant can actually
    produce a usable access token — a revoked or expired grant reports
    ``false`` even though ciphertext is still stored server-side.
    """
    flags = Flags.make(ctx, json=json, jq=jq, yes=yes, api_url=api_url, token=token)
    api_client = flags.client()

    payload: dict[str, object] = {}
    for name, path in STATUS_ENDPOINTS.items():
        try:
            payload[name] = api_client.request("GET", path)
        except client_mod.ApiError as exc:
            if exc.status in (401, 403):
                output.die(str(exc), exc.exit_code)
            payload[name] = {"error": str(exc), "status_code": exc.status}
    flags.emit(payload)


@plugins_app.command("list")
def plugins_list(
    ctx: typer.Context,
    json: JSONOpt = False,
    jq: JQOpt = None,
    yes: YesOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """List installed Obsidian plugins discovered from the vault."""
    flags = Flags.make(ctx, json=json, jq=jq, yes=yes, api_url=api_url, token=token)
    flags.emit(client_mod.call(flags.client(), "GET", "/integrations/obsidian/plugins"))


@plugins_app.command("get")
def plugins_get(
    ctx: typer.Context,
    plugin_id: Annotated[str, typer.Argument(help="Obsidian plugin ID (e.g. obsidian-git).")],
    json: JSONOpt = False,
    jq: JQOpt = None,
    yes: YesOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Show metadata and stored config for a single Obsidian plugin."""
    flags = Flags.make(ctx, json=json, jq=jq, yes=yes, api_url=api_url, token=token)
    flags.emit(client_mod.call(flags.client(), "GET", f"/integrations/obsidian/plugins/{plugin_id}"))


@plugins_app.command("config")
def plugins_config(
    ctx: typer.Context,
    plugin_id: Annotated[str, typer.Argument(help="Obsidian plugin ID (e.g. obsidian-git).")],
    json: JSONOpt = False,
    jq: JQOpt = None,
    yes: YesOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Show the raw data.json configuration for a discovered Obsidian plugin."""
    flags = Flags.make(ctx, json=json, jq=jq, yes=yes, api_url=api_url, token=token)
    flags.emit(client_mod.call(flags.client(), "GET", f"/integrations/obsidian/plugins/{plugin_id}/config"))


@plugins_app.command("set-config")
def plugins_set_config(
    ctx: typer.Context,
    plugin_id: Annotated[str, typer.Argument(help="Obsidian plugin ID (e.g. obsidian-git).")],
    data: Annotated[str | None, typer.Option("--data", help="JSON object string for data.json.")] = None,
    file: Annotated[Path | None, typer.Option("--file", help="Path to a JSON file containing the config.")] = None,
    json: JSONOpt = False,
    jq: JQOpt = None,
    yes: YesOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Write a new JSON configuration object for an Obsidian plugin."""
    flags = Flags.make(ctx, json=json, jq=jq, yes=yes, api_url=api_url, token=token)
    if (data is None) == (file is None):
        output.die("Provide exactly one of --data or --file", output.EXIT_USAGE)
    raw = data if data is not None else file.read_text(encoding="utf-8")  # type: ignore[union-attr]
    try:
        parsed = json_mod.loads(raw)
    except json_mod.JSONDecodeError as exc:
        output.die(f"Invalid JSON: {exc}", output.EXIT_USAGE)
    if not isinstance(parsed, dict):
        output.die("Plugin config must be a JSON object", output.EXIT_USAGE)
    flags.emit(
        client_mod.call(
            flags.client(),
            "PUT",
            f"/integrations/obsidian/plugins/{plugin_id}/config",
            body=parsed,
        )
    )
