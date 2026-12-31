# SPDX-FileCopyrightText: 2026 Axel-DaMage
# SPDX-License-Identifier: AGPL-3.0-or-later

"""``joidy share-tunnel`` — share-only public ingress status (#2572).

The ephemeral Cloudflare quick tunnel is enabled at the stack level
(``SHARE_TUNNEL_ENABLED=true`` + ``joidy up`` adds
``docker-compose.share-tunnel.yml``); these commands surface what the API
knows about it: whether it is enabled, the registered
``https://*.trycloudflare.com`` URL and whether ``public_url`` currently
points at the tunnel.
"""

from __future__ import annotations

import typer

from .. import client as client_mod
from ..options import ApiUrlOpt, Flags, JQOpt, JSONOpt, NoColorOpt, OutputOpt, TokenOpt, YesOpt

share_tunnel_app = typer.Typer(
    help="Share tunnel: ephemeral public ingress for shared notes (status).",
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

    JSON schema: ``{enabled, url, registered_at, public_url, active}`` —
    ``active`` is true while ``public_url`` equals the registered tunnel URL
    (new share links resolve publicly).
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
