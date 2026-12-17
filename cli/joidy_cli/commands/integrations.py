"""``joidy integrations`` — connection state of external integrations."""

from __future__ import annotations

import typer

from .. import client as client_mod
from .. import output
from ..options import ApiUrlOpt, Flags, JQOpt, JSONOpt, TokenOpt, YesOpt

integrations_app = typer.Typer(
    help="Inspect external integration connections (Google, Gmail, Calendar, Contacts).",
    no_args_is_help=True,
)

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
