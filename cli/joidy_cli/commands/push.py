"""``joidy push`` — Web Push subscription management (#2308).

Covers ``/push/*``: fetch the VAPID public key, register/replace the current
user's subscription, drop it, and send a test notification.

A subscription is three pieces of browser state: the push service
``endpoint`` URL plus the ``p256dh``/``auth`` keys. Pass them as flags or as
the JSON object ``PushSubscription.toJSON()`` produces (``--file``, ``-``
reads stdin) — the two input modes are mutually exclusive.
"""

from __future__ import annotations

import json as _json
import sys
from pathlib import Path
from typing import Annotated, Any

import typer

from .. import client as client_mod
from .. import output
from ..options import ApiUrlOpt, Flags, JQOpt, JSONOpt, NoColorOpt, OutputOpt, TokenOpt, YesOpt

push_app = typer.Typer(
    help="Manage Web Push subscriptions (VAPID key, subscribe/unsubscribe, test notification).",
    no_args_is_help=True,
)


def _subscription_from_file(raw: str) -> dict[str, Any]:
    try:
        payload = _json.loads(raw)
    except ValueError as exc:
        output.die(f"invalid subscription JSON: {exc}", output.EXIT_USAGE)
    if not isinstance(payload, dict):
        output.die("subscription file must contain a JSON object", output.EXIT_USAGE)
    endpoint = payload.get("endpoint")
    keys = payload.get("keys")
    if not isinstance(endpoint, str) or not isinstance(keys, dict):
        output.die(
            "subscription JSON must have 'endpoint' and 'keys' ({p256dh, auth})",
            output.EXIT_USAGE,
            hint="Paste the output of PushSubscription.toJSON() from the browser.",
        )
    return {"endpoint": endpoint, "keys": keys}


@push_app.command("vapid-key")
def vapid_key(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Fetch the server's VAPID public key (null when push is not configured)."""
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
    flags.emit(client_mod.call(flags.client(), "GET", "/push/vapid-public-key"))


@push_app.command("subscribe")
def subscribe(
    ctx: typer.Context,
    endpoint: Annotated[
        str | None,
        typer.Option("--endpoint", help="Push service endpoint URL (https only — the API validates it)."),
    ] = None,
    p256dh: Annotated[str | None, typer.Option("--p256dh", help="Subscription p256dh key.")] = None,
    auth: Annotated[str | None, typer.Option("--auth", help="Subscription auth secret.")] = None,
    file: Annotated[
        Path | None,
        typer.Option(
            "--file",
            "-f",
            help="JSON file with {endpoint, keys:{p256dh, auth}} (PushSubscription.toJSON()); '-' reads stdin.",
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
    """Register (or replace) the current user's push subscription."""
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
    if file is not None and (endpoint or p256dh or auth):
        output.die("--file cannot be combined with --endpoint/--p256dh/--auth", output.EXIT_USAGE)
    if file is not None:
        raw = sys.stdin.read() if str(file) == "-" else _read_file(file)
        body = _subscription_from_file(raw)
    else:
        if not (endpoint and p256dh and auth):
            output.die(
                "subscribe requires --endpoint, --p256dh and --auth (or --file with a subscription JSON)",
                output.EXIT_USAGE,
            )
        body = {"endpoint": endpoint, "keys": {"p256dh": p256dh, "auth": auth}}
    flags.emit(client_mod.call(flags.client(), "POST", "/push/subscribe", body=body))


def _read_file(path: Path) -> str:
    try:
        return path.read_text()
    except OSError as exc:
        output.die(f"cannot read '{path}': {exc}", output.EXIT_USAGE)


@push_app.command("unsubscribe")
def unsubscribe(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Remove the current user's push subscription."""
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
    flags.emit(client_mod.call(flags.client(), "POST", "/push/unsubscribe"))


@push_app.command("test")
def test_push(
    ctx: typer.Context,
    title: Annotated[str, typer.Option("--title", "-t", help="Notification title.")],
    body: Annotated[str, typer.Option("--body", "-b", help="Notification body text.")],
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Send a test push notification to the current user's subscription."""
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
    flags.emit(client_mod.call(flags.client(), "POST", "/push/test", body={"title": title, "body": body}))
