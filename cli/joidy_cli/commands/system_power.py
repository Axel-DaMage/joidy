"""``joidy system power`` — the ``/system/power`` API surface (#2308).

Distinct from the stack passthroughs (``joidy sleep``/``joidy wake`` forward
to ``scripts/joidy.sh`` Docker hibernation): these commands call the API's
power endpoints, which start/stop the compose project's containers through
the Docker socket mounted into the API container. When power management is
disabled (``POWER_MANAGEMENT_ENABLED=false``) only ``status`` exists —
sleep/wake/shutdown return 404 → exit 4.
"""

from __future__ import annotations

import typer

from .. import client as client_mod
from .. import output
from ..options import ApiUrlOpt, Flags, JQOpt, JSONOpt, NoColorOpt, OutputOpt, TokenOpt, YesOpt

power_app = typer.Typer(
    help="API power management: container status, hibernate (sleep), wake, shutdown.",
    no_args_is_help=True,
)


@power_app.command("status")
def power_status(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Per-service container status plus the hibernation flag."""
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
    flags.emit(client_mod.call(flags.client(), "GET", "/system/power/status"))


@power_app.command("sleep")
def power_sleep(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Stop heavy services (ai-service, worker); api/frontend/postgres stay up."""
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
    flags.emit(client_mod.call(flags.client(), "POST", "/system/power/sleep"))


@power_app.command("wake")
def power_wake(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Restart ai-service and worker after ``system power sleep``."""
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
    flags.emit(client_mod.call(flags.client(), "POST", "/system/power/wake"))


@power_app.command("shutdown")
def power_shutdown(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Stop frontend/ai-service/worker (asks for confirmation unless --yes).

    postgres and api stay up so the response can be delivered; restart
    everything with ``joidy up``.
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
        "Shut down frontend, ai-service and worker? (restart with `joidy up`)",
        yes=flags.yes,
    )
    flags.emit(client_mod.call(flags.client(), "POST", "/system/power/shutdown"))
