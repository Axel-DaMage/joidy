"""Stack commands delegate to scripts/joidy.sh, including update (#1967)."""

from __future__ import annotations

import pytest
from joidy_cli import stack

from tests.conftest import output_json


@pytest.mark.parametrize(
    ("argv", "expected"),
    [
        (("update",), ["update"]),
        (("system", "update"), ["update"]),
        (("restart",), ["restart"]),
        (("pull",), ["pull"]),
        (("system", "pull"), ["pull"]),
    ],
)
def test_stack_commands_forwarded(invoke, monkeypatch, argv, expected):
    calls: list[list[str]] = []

    def fake_run(args):
        calls.append(list(args))
        return 0

    monkeypatch.setattr(stack, "run", fake_run)
    result = invoke(*argv)
    assert result.exit_code == 0, result.output
    assert calls == [expected]


def test_stack_commands_constant_includes_update():
    assert "update" in stack.STACK_COMMANDS
    assert "pull" in stack.STACK_COMMANDS


def test_commands_tree_lists_update_and_pull(invoke):
    result = invoke("commands", "--json")
    assert result.exit_code == 0
    paths = [c["path"] for c in output_json(result)["commands"]]
    assert any("update" in path for path in paths)
    assert any("pull" in path for path in paths)


def test_completion_lists_update_and_pull(invoke):
    result = invoke("completion", "bash")
    assert result.exit_code == 0
    assert "update" in result.output
    assert "pull" in result.output


def test_help_lists_update_and_pull(invoke):
    result = invoke("--help")
    assert result.exit_code == 0
    assert "update" in result.output
    assert "pull" in result.output
