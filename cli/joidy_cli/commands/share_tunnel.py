# SPDX-FileCopyrightText: 2026 Axel-DaMage
# SPDX-License-Identifier: AGPL-3.0-or-later

"""``joidy share-tunnel`` — share-only public ingress (#2572, toggle #2641).

The ephemeral Cloudflare quick tunnel is gated by a DB-backed runtime flag:
both sidecars (share-proxy + share-tunnel supervisor) always run, and the
supervisor only keeps cloudflared up while the flag is on. These commands
toggle that flag through the API (same surface as Settings → Servicios) and
surface what the API knows: whether it is enabled, the registered
``https://*.trycloudflare.com`` URL and whether ``public_url`` currently
points at the tunnel.
"""

from __future__ import annotations

import typer

from .. import client as client_mod
from .. import output
from ..options import ApiUrlOpt, Flags, JQOpt, JSONOpt, NoColorOpt, OutputOpt, TokenOpt, YesOpt

share_tunnel_app = typer.Typer(
    help="Share tunnel: ephemeral public ingress for shared notes (status, enable, disable).",
    no_args_is_help=True,
)


@share_tunnel_app.command("status")
def tunnel_status(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Show tunnel state: enabled flag, live *.trycloudflare.com URL, active.

    JSON schema: ``{enabled, url, registered_at, public_url, active,
    runtime}`` — ``active`` is true while ``public_url`` equals the
    registered tunnel URL (new share links resolve publicly); ``runtime``
    is the supervisor lifecycle hint (``stopped``/``starting``/``running``).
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
    flags.emit(client_mod.call(flags.client(), "GET", "/share-tunnel/status"))


@share_tunnel_app.command("enable")
def tunnel_enable(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Turn the share tunnel on (asks for confirmation unless --yes).

    Starts exposing shared-note pages on an ephemeral
    ``*.trycloudflare.com`` URL within a few seconds — poll
    ``joidy share-tunnel status`` until ``active`` is true for the URL.
    Emits the post-toggle status (same schema as ``status``).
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
    output.confirm(
        "Expose shared notes publicly via an ephemeral trycloudflare.com URL?",
        yes=flags.yes,
    )
    flags.emit(client_mod.call(flags.client(), "POST", "/share-tunnel/enable"))


@share_tunnel_app.command("disable")
def tunnel_disable(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Turn the share tunnel off (asks for confirmation unless --yes).

    Public share links stop resolving immediately; ``public_url`` is
    restored to its pre-tunnel value. Emits the post-toggle status (same
    schema as ``status``).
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
    output.confirm(
        "Disable public access? Share links on the tunnel URL stop working.",
        yes=flags.yes,
    )
    flags.emit(client_mod.call(flags.client(), "POST", "/share-tunnel/disable"))
