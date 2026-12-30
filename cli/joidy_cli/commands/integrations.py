"""``joidy integrations`` — inspect and manage external integrations."""

from __future__ import annotations

from typing import Annotated

import typer

from .. import client as client_mod
from .. import output
from ..options import ApiUrlOpt, Flags, JQOpt, JSONOpt, NoColorOpt, OutputOpt, TokenOpt, YesOpt
from .contacts_cmd import contacts_app
from .github_cmd import github_app
from .gmail_cmd import gmail_app
from .spotify_cmd import spotify_app
from .strava_cmd import strava_app

integrations_app = typer.Typer(
    help=(
        "List, inspect, connect, and disconnect external integrations "
        "(GitHub, Telegram, Google, Gmail, Strava, Spotify)."
    ),
    no_args_is_help=True,
)

# Stable key -> status endpoint mapping.
STATUS_ENDPOINTS: dict[str, str] = {
    "google": "/integrations/google/status",
    "calendar": "/integrations/google/calendar/status",
    "gmail": "/integrations/gmail/status",
    "contacts": "/integrations/contacts/status",
    "github": "/integrations/github/status",
    "telegram": "/telegram/status",
    "strava": "/integrations/strava/status",
    "spotify": "/integrations/spotify/status",
}

_CONNECT_ENDPOINTS: dict[str, tuple[str, str]] = {
    "google": ("GET", "/integrations/google/auth"),
    "gmail": ("GET", "/integrations/gmail/accounts/auth"),
    "github": ("GET", "/integrations/github/oauth/device/start"),
    "strava": ("GET", "/integrations/strava/auth"),
    "spotify": ("GET", "/integrations/spotify/auth"),
    "telegram": ("PUT", "/telegram/webhook"),
}

_DISCONNECT_ENDPOINTS: dict[str, tuple[str, str]] = {
    "google": ("POST", "/integrations/google/disconnect"),
    "github": ("POST", "/integrations/github/oauth/revoke"),
    "strava": ("POST", "/integrations/strava/disconnect"),
    "spotify": ("POST", "/integrations/spotify/disconnect"),
    "telegram": ("DELETE", "/telegram/webhook"),
}


@integrations_app.command("list")
def list_integrations(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """List supported integrations and their capabilities."""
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
    rows = [
        {
            "name": name,
            "status_endpoint": path,
            "connect": name in _CONNECT_ENDPOINTS,
            "disconnect": name in _DISCONNECT_ENDPOINTS,
        }
        for name, path in STATUS_ENDPOINTS.items()
    ]
    flags.emit(rows)


@integrations_app.command("status")
def status(
    ctx: typer.Context,
    provider: Annotated[
        str | None,
        typer.Argument(
            help="Optional provider name (google, calendar, gmail, contacts, github, telegram, strava, spotify)."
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
    """Connection state for one or all external integrations."""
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
    api_client = flags.client()

    if provider is not None:
        key = provider.lower()
        path = STATUS_ENDPOINTS.get(key)
        if not path:
            output.die(
                f"unknown integration '{provider}' (allowed: {', '.join(STATUS_ENDPOINTS)})",
                output.EXIT_USAGE,
            )
        flags.emit(client_mod.call(api_client, "GET", path))
        return

    payload: dict[str, object] = {}
    succeeded = 0
    for name, path in STATUS_ENDPOINTS.items():
        try:
            payload[name] = api_client.request("GET", path)
            succeeded += 1
        except client_mod.ApiError as exc:
            # Only degrade per provider on 404/501 ("not configured" / endpoint
            # not implemented on this API). An unreachable API, a server error,
            # or an auth failure is a real failure — exit non-zero (#2368).
            if exc.status in (401, 403) or exc.status is None or exc.status >= 500:
                output.die(str(exc), exc.exit_code, hint=exc.hint, status=exc.status)
            payload[name] = {"error": str(exc), "status_code": exc.status}
    if succeeded == 0:
        output.die(
            "every integration status probe failed",
            output.EXIT_ERROR,
            hint="Check `joidy status` — the API may be down or too old for this CLI.",
        )
    flags.emit(payload)


@integrations_app.command("health")
def health(
    ctx: typer.Context,
    check: Annotated[
        bool,
        typer.Option(
            "--check",
            help="Run a fresh connection-health sweep instead of reading the last snapshot.",
        ),
    ] = False,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Aggregated connection-health snapshot (#2515).

    Shows the periodic sweep's per-provider state: ``connected``,
    ``needs_reauth``, ``error`` or ``not_configured``, plus the episode
    ``since`` timestamp and the ``notified`` dedup latch.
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
    api_client = flags.client()
    if check:
        flags.emit(client_mod.call(api_client, "POST", "/integrations/health/check"))
        return
    flags.emit(client_mod.call(api_client, "GET", "/integrations/health"))


@integrations_app.command("connect")
def connect(
    ctx: typer.Context,
    provider: Annotated[
        str,
        typer.Argument(help="Provider to connect: google, gmail, github, strava, spotify, telegram."),
    ],
    url: Annotated[str | None, typer.Option("--url", help="HTTPS webhook URL (required for telegram).")] = None,
    code: Annotated[
        str | None,
        typer.Option(
            "--code",
            help="Removed: Google OAuth completes via the browser callback — passing --code is an error.",
        ),
    ] = None,
    web: Annotated[bool, typer.Option("--web", help="Use web OAuth flow instead of device flow (github).")] = False,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Start OAuth / connection flow for an integration."""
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
    key = provider.lower()
    if key not in _CONNECT_ENDPOINTS:
        output.die(
            f"unsupported provider '{provider}' (allowed: {', '.join(_CONNECT_ENDPOINTS)})",
            output.EXIT_USAGE,
        )
    api_client = flags.client()
    if key == "telegram":
        if not url:
            output.die("--url is required when connecting telegram", output.EXIT_USAGE)
        flags.emit(client_mod.call(api_client, "PUT", "/telegram/webhook", body={"url": url}))
        return
    if code is not None:
        # There is no POST /integrations/google/connect endpoint: Google OAuth
        # completes in the browser via GET /callback?code=…&state=…, where the
        # signed state carries the PKCE verifier (#2368). A bare --code can
        # never succeed, so reject it instead of hitting a dead endpoint.
        output.die(
            "--code is not supported: Google OAuth completes via the browser callback redirect",
            output.EXIT_USAGE,
            hint="Run `joidy integrations connect google` and open the returned auth URL in a browser.",
        )
    if key == "github" and web:
        flags.emit(client_mod.call(api_client, "GET", "/integrations/github/oauth/web/start"))
        return
    method, path = _CONNECT_ENDPOINTS[key]
    flags.emit(client_mod.call(api_client, method, path))


@integrations_app.command("disconnect")
def disconnect(
    ctx: typer.Context,
    provider: Annotated[
        str,
        typer.Argument(help="Provider to disconnect: google, github, strava, spotify, telegram."),
    ],
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Disconnect an external integration (asks for confirmation unless --yes)."""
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
    key = provider.lower()
    if key not in _DISCONNECT_ENDPOINTS:
        output.die(
            f"unsupported provider '{provider}' (allowed: {', '.join(_DISCONNECT_ENDPOINTS)})",
            output.EXIT_USAGE,
        )
    output.confirm(f"Disconnect {key} integration?", yes=flags.yes)
    method, path = _DISCONNECT_ENDPOINTS[key]
    result = client_mod.call(flags.client(), method, path)
    flags.emit(result if result is not None else {"status": "disconnected", "provider": key})


integrations_app.command("ls", hidden=True)(list_integrations)

# Data-plane sub-groups (#2308): connection lifecycle lives in the commands
# above; these cover each provider's operational endpoints.
integrations_app.add_typer(gmail_app, name="gmail")
integrations_app.add_typer(github_app, name="github")
integrations_app.add_typer(contacts_app, name="contacts")
integrations_app.add_typer(strava_app, name="strava")
integrations_app.add_typer(spotify_app, name="spotify")
