"""``joidy`` — interactive terminal client and agent-native interface.

Two operating modes:

- **Interactive** (humans): bare ``joidy`` on a TTY opens a guided picker.
- **Script** (agents): every command accepts flags for all inputs, emits
  JSON on stdout (default when piped), writes structured errors to stderr
  and never blocks on prompts when stdin/stdout is not a TTY.

Stack management (``up/down/status/logs/backup/restore/idle/doctor/...``) is
delegated to ``scripts/joidy.sh`` — see ``joidy_cli.stack``.
"""

from __future__ import annotations

import sys

import typer

from . import __version__, interactive, output, stack
from .commands import meta as meta_mod
from .commands.agent import agent_app
from .commands.ai import ai_app
from .commands.analytics import analytics_app
from .commands.auth import auth_app
from .commands.calendar import calendar_app
from .commands.config_cmd import config_app
from .commands.export import export_app
from .commands.focus import focus_app
from .commands.folders import folders_app
from .commands.gamification import gamification_app
from .commands.goals import goals_app
from .commands.import_cmd import import_app
from .commands.inbox import inbox_app
from .commands.integrations import integrations_app
from .commands.learn import learn_app
from .commands.metrics import metrics as metrics_cmd
from .commands.mood import mood_app
from .commands.notes import notes_app
from .commands.planning import planning_app
from .commands.push import push_app
from .commands.ritual import ritual_app
from .commands.share_tunnel import share_tunnel_app
from .commands.skills import skills_app
from .commands.streaks import streaks_app
from .commands.sync import sync_app
from .commands.system_power import power_app
from .commands.tags import tags_app
from .commands.upload import upload_app
from .commands.users import users_app
from .commands.vault import vault_app

_PASSTHROUGH = {"allow_extra_args": True, "ignore_unknown_options": True}

app = typer.Typer(
    name="joidy",
    help=(
        "Joidy — interactive terminal client and agent-native interface. "
        "Run bare `joidy` on a TTY for the interactive picker; every command "
        "supports --json, --output json|table|plain, --jq and --yes for agents."
    ),
    invoke_without_command=True,
    no_args_is_help=False,
    add_completion=False,
    context_settings={"help_option_names": ["-h", "--help"]},
    pretty_exceptions_enable=False,
)

app.add_typer(auth_app, name="auth")
app.add_typer(users_app, name="users")
app.add_typer(notes_app, name="notes")
app.add_typer(goals_app, name="goals")
app.add_typer(streaks_app, name="streaks")
app.add_typer(tags_app, name="tags")
app.add_typer(skills_app, name="skills")
app.add_typer(learn_app, name="learn")
app.add_typer(ai_app, name="ai")
app.add_typer(agent_app, name="agent")
app.add_typer(config_app, name="config")
app.add_typer(sync_app, name="sync")
app.add_typer(gamification_app, name="gamification")
app.add_typer(integrations_app, name="integrations")
app.add_typer(vault_app, name="vault")
app.add_typer(inbox_app, name="inbox")
app.add_typer(ritual_app, name="ritual")
app.add_typer(focus_app, name="focus")
app.add_typer(calendar_app, name="calendar")
app.add_typer(planning_app, name="planning")
app.add_typer(mood_app, name="mood")
app.add_typer(folders_app, name="folders")
app.add_typer(upload_app, name="upload")
app.add_typer(push_app, name="push")
app.add_typer(analytics_app, name="analytics")
app.add_typer(export_app, name="export")
app.add_typer(import_app, name="import")
app.command("metrics")(metrics_cmd)
# Share-only public ingress (#2572, runtime toggle #2641): status +
# enable/disable against the API's DB-backed flag — the sidecars always run
# and the supervisor gates cloudflared on it. SHARE_TUNNEL_ENABLED is
# deprecated (back-compat seed only).
app.add_typer(share_tunnel_app, name="share-tunnel")

system_app = typer.Typer(help="Manage the Docker stack (delegated to scripts/joidy.sh).", no_args_is_help=True)
app.add_typer(system_app, name="system")
# API-side power management (/system/power) — distinct from the `sleep`/`wake`
# passthroughs below, which drive joidy.sh Docker hibernation.
system_app.add_typer(power_app, name="power")

# Meta commands live at the top level: `joidy commands`, `joidy completion`.
app.command("commands")(meta_mod.commands)
app.command("completion")(meta_mod.completion)


@app.command("help", hidden=True)
def _help_cmd(ctx: typer.Context) -> None:
    """Print top-level help (compatibility alias for `joidy --help`)."""
    parent = ctx.parent or ctx
    typer.echo(parent.get_help())


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"joidy {__version__}")
        raise typer.Exit()


def _commands_json_callback(value: bool) -> None:
    if value:
        output.emit(meta_mod.manifest(), json_mode=True)
        raise typer.Exit()


@app.callback()
def _root(
    ctx: typer.Context,
    version: bool = typer.Option(
        False,
        "--version",
        callback=_version_callback,
        is_eager=True,
        help="Print version and exit.",
    ),
    commands_json: bool = typer.Option(
        False,
        "--commands-json",
        callback=_commands_json_callback,
        is_eager=True,
        help="Print the full machine-readable command manifest as JSON and exit.",
    ),
    json: bool = typer.Option(False, "--json", help="Emit raw JSON output.", hidden=True),
    output_format: str | None = typer.Option(
        None, "--output", "-o", help="Output format: json, table, or plain.", hidden=True
    ),
    jq: str | None = typer.Option(None, "--jq", help="JMESPath output filter.", hidden=True),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation prompts.", hidden=True),
    no_color: bool = typer.Option(False, "--no-color", help="Disable ANSI colors.", hidden=True),
    api_url: str | None = typer.Option(None, "--api-url", help="Joidy API base URL.", hidden=True),
    token: str | None = typer.Option(None, "--token", help="Bearer token.", hidden=True),
) -> None:
    json_errors = (
        json
        or (output_format is not None and output_format.strip().lower() == "json")
        or jq is not None
        or not sys.stdout.isatty()
    )
    output.configure(json_errors=json_errors, no_color=no_color)
    ctx.obj = {
        "json": json,
        "output_format": output_format,
        "jq": jq,
        "yes": yes,
        "no_color": no_color,
        "api_url": api_url,
        "token": token,
    }
    if ctx.invoked_subcommand is None:
        if interactive.is_interactive():
            interactive.run()
        else:
            typer.echo(ctx.get_help())
        raise typer.Exit()


def _stack_cmd(name: str):
    """Build a passthrough command forwarding `joidy <name>` to the stack CLI.

    Global flags are mapped to stack equivalents by ``stack.dispatch`` — never
    forwarded verbatim, since joidy.sh would drop or misparse them (#2367).
    """

    def _cmd(ctx: typer.Context) -> None:
        raise typer.Exit(stack.dispatch(name, ctx.args, ctx.obj or {}))

    _cmd.__doc__ = f"Forward `joidy {name}` to the stack CLI (scripts/joidy.sh)."
    return _cmd


for _name in (
    "up",
    "update",
    "down",
    "restart",
    "sleep",
    "wake",
    "pull",
    "logs",
    "backup",
    "restore",
    "idle",
    "doctor",
):
    app.command(_name, context_settings=_PASSTHROUGH)(_stack_cmd(_name))
    system_app.command(_name, context_settings=_PASSTHROUGH)(_stack_cmd(_name))


def _status_cmd(ctx: typer.Context) -> None:
    """Show stack status — JSON array with --json or when piped."""
    raise typer.Exit(stack.dispatch("status", ctx.args, ctx.obj or {}))


app.command("status", context_settings=_PASSTHROUGH)(_status_cmd)
system_app.command("status", context_settings=_PASSTHROUGH)(_status_cmd)


def main() -> None:
    try:
        app()
    except Exception as exc:
        # Last-resort guard: bugs must surface as the documented structured
        # error (JSON envelope when json_errors is active), not a traceback.
        output.die(f"unexpected internal error: {exc}", output.EXIT_ERROR)


if __name__ == "__main__":
    main()
