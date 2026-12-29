"""Cross-command flag manifest — every registered command must accept the
standard agent flag set (``--json --output --jq --yes --no-color --api-url
--token``) so flag drift cannot land silently when new modules are added.

Coverage is verified by construction: the parametrized tests iterate the
``--commands-json`` manifest, and a parity test asserts the manifest lists
every visible leaf in the real Typer/Click command tree — a new command that
skips the standard options fails here immediately.

Stack-delegated commands (``up``, ``status``, ``system logs``, …) are the one
sanctioned exception: they declare no per-command options because
``context_settings`` marks them passthrough — the flags still parse and
``stack.dispatch`` translates them. The test asserts that passthrough marking
explicitly instead of exempting the whole subtree.
"""

from __future__ import annotations

import pytest
import typer
from joidy_cli import stack
from joidy_cli.commands import meta as meta_mod
from joidy_cli.main import app

from tests.conftest import combined, output_json, plain

STANDARD_FLAGS = ("--json", "--output", "--jq", "--yes", "--no-color", "--api-url", "--token")


def _leaf_commands() -> dict[str, object]:
    """Walk the real Click tree the same way ``meta.introspect_commands`` does."""
    root = typer.main.get_command(app)
    leaves: dict[str, object] = {}

    def walk(cmd, prefix: list[str]) -> None:
        subcommands = getattr(cmd, "commands", None)
        if isinstance(subcommands, dict):
            for name, sub in sorted(subcommands.items()):
                if sub is None or getattr(sub, "hidden", False):
                    continue
                walk(sub, [*prefix, name])
            return
        leaves[" ".join(prefix)] = cmd

    walk(root, [])
    return leaves


def _declared_options(cmd) -> set[str]:
    opts: set[str] = set()
    for param in getattr(cmd, "params", ()):
        if getattr(param, "param_type_name", "") == "option":
            opts.update(getattr(param, "opts", ()))
            opts.update(getattr(param, "secondary_opts", ()))
    return opts


def _is_passthrough(cmd) -> bool:
    ctx_settings = getattr(cmd, "context_settings", None) or {}
    return bool(ctx_settings.get("ignore_unknown_options") and ctx_settings.get("allow_extra_args"))


LEAVES = _leaf_commands()
ALL_COMMANDS = sorted(LEAVES)


def test_commands_json_covers_every_registered_command(invoke):
    """The manifest must enumerate the full command tree — no invisible drift."""
    data = output_json(invoke("--commands-json"))
    names = {entry["command"] for entry in data["commands"]}
    assert names == set(LEAVES)
    assert len(names) > 50  # sanity floor against an accidentally empty manifest


def test_manifest_and_click_tree_agree():
    introspected = {entry["command"] for entry in meta_mod.introspect_commands()}
    assert introspected == set(LEAVES)


@pytest.mark.parametrize("command", ALL_COMMANDS)
def test_command_declares_standard_flags_or_is_stack_passthrough(command):
    cmd = LEAVES[command]
    missing = [flag for flag in STANDARD_FLAGS if flag not in _declared_options(cmd)]
    if not missing:
        return
    assert _is_passthrough(cmd), (
        f"`joidy {command}` is missing standard flags {missing} and is not marked as a stack passthrough"
    )


@pytest.mark.parametrize("command", ALL_COMMANDS)
def test_command_help_lists_standard_flags(invoke, command):
    """Every leaf renders --help; non-passthrough commands must show the flags."""
    result = invoke(*command.split(), "--help")
    assert result.exit_code == 0, f"`joidy {command} --help` failed: {combined(result)}"
    if _is_passthrough(LEAVES[command]):
        return
    help_text = plain(result)
    for flag in STANDARD_FLAGS:
        assert flag in help_text, f"{flag} missing from `joidy {command} --help`"


def test_only_stack_commands_are_passthrough():
    """Passthrough marking is reserved for commands delegated to scripts/joidy.sh."""
    for name, cmd in LEAVES.items():
        if _is_passthrough(cmd):
            leaf = name.split()[-1]
            group = name.split()[0] if " " in name else None
            assert leaf in stack.STACK_COMMANDS, f"`joidy {name}` is passthrough but not a stack command"
            assert group in (None, "system"), f"`joidy {name}` passthrough outside the stack surface"


def test_manifest_entry_schema(invoke):
    """Each manifest row carries the fields agents rely on."""
    data = output_json(invoke("--commands-json"))
    for entry in data["commands"]:
        assert entry["command"]
        assert entry["path"].startswith(entry["command"])
        assert isinstance(entry["mutating"], bool)
        assert isinstance(entry["arguments"], list)
        assert isinstance(entry["options"], list)
        assert isinstance(entry["option_details"], list)
        # Standard flags are global — they must never reappear as per-command options.
        for detail in entry["option_details"]:
            assert not (set(detail["flags"]) & set(STANDARD_FLAGS)), (
                f"`joidy {entry['command']}` redeclares a standard flag: {detail['flags']}"
            )
