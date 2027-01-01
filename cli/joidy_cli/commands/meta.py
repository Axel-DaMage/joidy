"""Meta commands: ``joidy commands`` and ``joidy completion``.

``joidy commands --json`` (and ``joidy --commands-json``) dynamically
introspects the live Typer/Click command tree and returns a machine-readable
manifest — the CLI equivalent of MCP tool discovery, so an agent can enumerate
every command, argument, option, default, and exit code without reading docs.
"""

from __future__ import annotations

import sys
from typing import Annotated, Any

import typer

from .. import __version__, output
from ..options import ApiUrlOpt, Flags, JQOpt, JSONOpt, NoColorOpt, OutputOpt, TokenOpt, YesOpt
from ..output import EXIT_CODES

GLOBAL_OPTIONS = {
    "--json": "emit raw JSON output (shorthand for --output json; default when stdout is not a TTY)",
    "--output / -o <json|table|plain>": "select output format",
    "--jq <expr>": "JMESPath filter applied to the output",
    "--yes / -y": "skip confirmation prompts (required for destructive ops when non-interactive)",
    "--no-color": "disable ANSI colors (also honors NO_COLOR)",
    "--api-url <url>": "override the Joidy API base URL",
    "--token <jwt>": "override the bearer token",
}

ENVIRONMENT = {
    "JOIDY_API_URL": "API base URL (default http://localhost:8000)",
    "JOIDY_TOKEN": "bearer token, overrides ~/.config/joidy/config.toml",
    "JOIDY_CONFIG_DIR": "override the config directory",
    "JOIDY_DIR": "project directory used for stack delegation",
    "JOIDY_STACK_CLI": "explicit path to the stack-management CLI",
    "NO_COLOR": "when non-empty, disables ANSI colors in human output",
}

_GLOBAL_OPT_NAMES = {
    "--json",
    "--output",
    "-o",
    "--jq",
    "--yes",
    "-y",
    "--no-color",
    "--api-url",
    "--token",
    "--help",
    "-h",
}

_READ_ONLY_VERBS = {
    "ls",
    "list",
    "get",
    "status",
    "history",
    "stats",
    "categories",
    "search",
    "backlinks",
    "similar",
    "tree",
    "graph",
    "usage",
    "keys",
    "gamification",
    "conflicts",
    "xp",
    "achievements",
    "today",
    "shortlist",
    "rules",
    "queue",
    "metrics",
    "dashboard",
    "overview",
    "activity",
    "notes",
    "streak",
    "token",
    "commands",
    "completion",
    "logs",
    "doctor",
    "source-paths",
    "dead-letters",
    "setup-status",
    # #2308 — push/metrics/power and the integrations data plane.
    "vapid-key",
    "accounts",
    "labels",
    "attachment",
    "user",
    "repo",
    "repos",
    "orgs",
    "org",
    "org-repos",
    "branches",
    "issues",
    "issue",
    "pulls",
    "repo-issues",
    "repo-pulls",
    "comments",
    "commits",
    "tracked",
    "items",
    "events",
    "scopes",
    "groups",
    "activities",
    "streams",
    "athlete",
    "routes",
    "now",
    "recent",
    "top-artists",
    "top-tracks",
    "playlists",
    "playlist",
    # #2552 — agent tools read surface.
    "tools",
    "actions",
    "me",
    # #2721 — learning paths read surface.
    "show",
    "next",
}

_CONFIRM_VERBS = {
    "rm",
    "delete",
    "unlink",
    "disconnect",
    "clear-history",
    "bulk-delete",
    "purge",
    "revoke",
    "revoke-sessions",
    "forget",
}


def _arg_placeholder(name: str) -> str:
    if name.endswith("_id"):
        return "<id>"
    return f"<{name.replace('_', '-')}>"


def _is_mutating(cmd_name: str) -> bool:
    return cmd_name not in _READ_ONLY_VERBS


def _param_type_name(param: Any) -> str:
    td = getattr(param, "type_descriptor", None)
    if td is not None:
        ann = getattr(td, "annotation", None)
        if ann is not None:
            return getattr(ann, "__name__", str(ann))
    ptype = getattr(param, "type", None)
    if ptype is not None:
        return str(getattr(ptype, "name", "string"))
    return "string"


def _walk_command(cmd: Any, prefix: list[str], entries: list[dict[str, Any]]) -> None:
    subcommands = getattr(cmd, "commands", None)
    if isinstance(subcommands, dict):
        for name, sub in sorted(subcommands.items()):
            if sub is None or getattr(sub, "hidden", False):
                continue
            _walk_command(sub, [*prefix, name], entries)
        return

    args: list[dict[str, Any]] = []
    options: list[str] = []
    option_details: list[dict[str, Any]] = []
    placeholders: list[str] = []

    for param in getattr(cmd, "params", ()):
        kind = getattr(param, "param_type_name", "")
        if kind == "argument":
            pname = param.name or "arg"
            placeholders.append(_arg_placeholder(pname))
            args.append(
                {
                    "name": pname,
                    "type": _param_type_name(param),
                    "required": bool(param.required),
                }
            )
        elif kind == "option":
            if getattr(param, "hidden", False):
                continue
            opts = list(getattr(param, "opts", ())) + list(getattr(param, "secondary_opts", ()))
            if any(o in _GLOBAL_OPT_NAMES for o in opts):
                continue
            primary = opts[0] if opts else f"--{param.name}"
            options.append(primary)
            default_val = getattr(param, "default", None)
            if callable(default_val):
                default_val = None
            option_details.append(
                {
                    "flags": opts,
                    "type": _param_type_name(param),
                    "required": bool(param.required),
                    "default": default_val,
                    "help": (getattr(param, "help", None) or "").strip(),
                }
            )

    bare_cmd = " ".join(prefix)
    display_path = " ".join([*prefix, *placeholders])
    summary = ((getattr(cmd, "help", None) or getattr(cmd, "short_help", None) or "").strip().splitlines() or [""])[0]
    leaf = prefix[-1] if prefix else ""

    entry: dict[str, Any] = {
        "path": display_path,
        "command": bare_cmd,
        "summary": summary,
        "mutating": _is_mutating(leaf),
        "arguments": args,
        "options": options,
        "option_details": option_details,
    }
    if leaf in _CONFIRM_VERBS:
        entry["confirm"] = True
    entries.append(entry)


def _root_command() -> Any:
    from ..main import app

    return typer.main.get_command(app)


def introspect_commands() -> list[dict[str, Any]]:
    """Dynamically enumerate every visible command registered on the root app."""
    entries: list[dict[str, Any]] = []
    _walk_command(_root_command(), [], entries)
    return entries


def manifest() -> dict[str, Any]:
    return {
        "name": "joidy",
        "version": __version__,
        "description": "Interactive terminal client and agent-native interface for the Joidy API.",
        "schema_version": 2,
        "global_options": GLOBAL_OPTIONS,
        "environment": ENVIRONMENT,
        "exit_codes": EXIT_CODES,
        "commands": introspect_commands(),
    }


def commands(
    ctx: typer.Context,
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Print the machine-readable command tree for agent discovery."""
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
    data = manifest()
    if flags.jq is None and not flags.json and flags.output_format is None and sys.stdout.isatty():
        for entry in data["commands"]:
            typer.echo(f"{entry['path']:<40} {entry['summary']}")
        return
    flags.emit(data)


def _completion_tree() -> tuple[list[str], dict[str, list[str]]]:
    root = _root_command()
    top: list[str] = []
    subs: dict[str, list[str]] = {}
    for name, sub in sorted(getattr(root, "commands", {}).items()):
        if sub is None or getattr(sub, "hidden", False):
            continue
        top.append(name)
        sub_cmds = getattr(sub, "commands", None)
        if isinstance(sub_cmds, dict):
            children = [
                child for child, c in sorted(sub_cmds.items()) if c is not None and not getattr(c, "hidden", False)
            ]
            if children:
                subs[name] = children
    return top, subs


_GLOBAL_OPTS = "--json --output -o --jq --yes -y --no-color --api-url --token --commands-json --help -h"

_BASH_TEMPLATE = """\
# joidy bash completion — generated by `joidy completion bash`
# Install: joidy completion bash > ~/.local/share/bash-completion/completions/joidy
_joidy() {
    local cur prev
    cur="${COMP_WORDS[COMP_CWORD]}"
    prev="${COMP_WORDS[COMP_CWORD-1]}"
    local groups="%GROUPS%"
    local top="%TOP%"
    local opts="%OPTS%"

    case "$prev" in
        --jq|--api-url|--token) return 0 ;;
        --output|-o) COMPREPLY=( $(compgen -W "json table plain" -- "$cur") ); return 0 ;;
    esac
    case "$cur" in
        -*) COMPREPLY=( $(compgen -W "$opts" -- "$cur") ); return 0 ;;
    esac

    local group=""
    for g in $groups; do
        for ((i=1; i<COMP_CWORD; i++)); do
            [ "${COMP_WORDS[i]}" = "$g" ] && group="$g"
        done
    done
    if [ -n "$group" ]; then
        case "$group" in
%SUBCASES%
        esac
    fi
    COMPREPLY=( $(compgen -W "$top" -- "$cur") )
}
complete -F _joidy joidy
"""

_ZSH_TEMPLATE = """\
#compdef joidy
# joidy zsh completion — generated by `joidy completion zsh`
# Install: joidy completion zsh > "${fpath[1]}/_joidy"
_joidy() {
    local -a top opts
    top=(%TOP%)
    opts=(%OPTS%)
    if (( CURRENT == 2 )); then
        _describe 'command' top
        return
    fi
    case "$words[2]" in
%SUBCASES%
        *) _arguments '*: :_files' ;;
    esac
}
_joidy "$@"
"""

_FISH_TEMPLATE = """\
# joidy fish completion — generated by `joidy completion fish`
# Install: joidy completion fish > ~/.config/fish/completions/joidy.fish
complete -c joidy -f
%TOP_LINES%
%SUB_LINES%
complete -c joidy -s h -l help -d 'Show help'
complete -c joidy -l json -d 'Emit raw JSON output'
complete -c joidy -s o -l output -r -a 'json table plain' -d 'Output format'
complete -c joidy -l jq -r -d 'JMESPath output filter'
complete -c joidy -s y -l yes -d 'Skip confirmation prompts'
complete -c joidy -l no-color -d 'Disable ANSI colors'
complete -c joidy -l api-url -r -d 'Joidy API base URL'
complete -c joidy -l token -r -d 'Bearer token'
complete -c joidy -l commands-json -d 'Print machine-readable command tree'
"""

_SHELLS = ("bash", "zsh", "fish")


def completion_script(shell: str) -> str:
    top, subs = _completion_tree()
    top_str = " ".join(top)
    if shell == "bash":
        subcases = "\n".join(
            f'            {group}) COMPREPLY=( $(compgen -W "{" ".join(children)}" -- "$cur") ); return 0 ;;'
            for group, children in subs.items()
        )
        return (
            _BASH_TEMPLATE.replace("%GROUPS%", " ".join(subs))
            .replace("%TOP%", top_str)
            .replace("%OPTS%", _GLOBAL_OPTS)
            .replace("%SUBCASES%", subcases)
        )
    if shell == "zsh":
        subcases = "\n".join(
            f"        {group}) _describe '{group} command' '({' '.join(repr(s) for s in children)})' ;;"
            for group, children in subs.items()
        )
        return (
            _ZSH_TEMPLATE.replace("%TOP%", " ".join(f"'{c}'" for c in top))
            .replace("%OPTS%", " ".join(f"'{o}'" for o in _GLOBAL_OPTS.split()))
            .replace("%SUBCASES%", subcases)
        )
    top_lines = "\n".join(f"complete -c joidy -n '__fish_use_subcommand' -a '{cmd}'" for cmd in top)
    sub_lines = "\n".join(
        f"complete -c joidy -n '__fish_seen_subcommand_from {group}' -a '{' '.join(children)}'"
        for group, children in subs.items()
    )
    return _FISH_TEMPLATE.replace("%TOP_LINES%", top_lines).replace("%SUB_LINES%", sub_lines)


def completion(
    ctx: typer.Context,
    shell: Annotated[str, typer.Argument(help="Target shell: bash, zsh or fish.")],
    json: JSONOpt = False,
    output_format: OutputOpt = None,
    jq: JQOpt = None,
    yes: YesOpt = False,
    no_color: NoColorOpt = False,
    api_url: ApiUrlOpt = None,
    token: TokenOpt = None,
) -> None:
    """Print the shell completion script.

    Install example: ``joidy completion bash > ~/.local/share/bash-completion/completions/joidy``
    """
    _ = Flags.make(
        ctx,
        json=json,
        output_format=output_format,
        jq=jq,
        yes=yes,
        no_color=no_color,
        api_url=api_url,
        token=token,
    )
    shell = shell.lower()
    if shell not in _SHELLS:
        output.die(
            f"unsupported shell '{shell}' (allowed: {', '.join(_SHELLS)})",
            output.EXIT_USAGE,
            hint=f"Choose one of: {', '.join(_SHELLS)}.",
        )
    typer.echo(completion_script(shell))
