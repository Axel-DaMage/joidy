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


def test_status_json_uses_user_env_file_for_system_install(invoke, monkeypatch, tmp_path):
    proj = tmp_path / "share-joidy"
    proj.mkdir()
    (proj / "docker-compose.yml").write_text("services: {}\n", encoding="utf-8")

    cfg = tmp_path / "user-cfg"
    cfg.mkdir()
    env_file = cfg / ".env"
    env_file.write_text("POSTGRES_PASSWORD=test\n", encoding="utf-8")

    monkeypatch.setenv("JOIDY_DIR", str(proj))
    monkeypatch.setenv("JOIDY_CONFIG_DIR", str(cfg))

    captured: list[list[str]] = []

    class FakeProc:
        returncode = 0
        stdout = '{"Service":"api","State":"running"}\n'
        stderr = ""

    def fake_run(cmd, **kwargs):
        captured.append(list(cmd))
        return FakeProc()

    monkeypatch.setattr(stack.subprocess, "run", fake_run)
    result = invoke("status", "--json")
    assert result.exit_code == 0, result.output
    assert captured == [["docker", "compose", "--env-file", str(env_file), "ps", "--format", "json"]]
    assert output_json(result) == [{"Service": "api", "State": "running"}]
