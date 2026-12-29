"""Stack commands delegate to scripts/joidy.sh, including update (#1967).

Flag mapping (#2367): global flags are translated to stack equivalents
(--json → JSON path or usage error, --no-color → NO_COLOR, --yes → JOIDY_YES)
and unsupported ones fail with exit 2 instead of reaching joidy.sh verbatim.
"""

from __future__ import annotations

import pytest
from joidy_cli import stack

from tests.conftest import output_json


def _record_run(monkeypatch):
    """Patch ``stack.run``; returns a list of ``(argv, env)`` calls."""
    calls: list[tuple[list[str], dict[str, str]]] = []

    def fake_run(args, *, env=None):
        calls.append((list(args), dict(env or {})))
        return 0

    monkeypatch.setattr(stack, "run", fake_run)
    return calls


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
    calls = _record_run(monkeypatch)
    result = invoke(*argv)
    assert result.exit_code == 0, result.output
    assert calls == [(expected, {})]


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


# ─── #2367: global-flag mapping and exit codes ────────────────────


@pytest.mark.parametrize("cmd", ["up", "logs"])
def test_stack_json_unsupported_command_exits_2(invoke, monkeypatch, cmd):
    """`joidy up|logs --json` has no JSON envelope — exit 2, never forwarded."""
    calls = _record_run(monkeypatch)
    result = invoke(cmd, "--json")
    assert result.exit_code == 2, result.output
    assert calls == []


def test_stack_json_flag_after_subcommand_and_before(invoke, monkeypatch):
    """Both `joidy up --json` and `joidy --json up` are usage errors."""
    calls = _record_run(monkeypatch)
    assert invoke("up", "--json").exit_code == 2
    assert invoke("--json", "up").exit_code == 2
    assert calls == []


def test_stack_status_json_flag_uses_json_path(invoke, monkeypatch):
    """`joidy status --json` goes to status_json, not the shell delegate."""
    calls = _record_run(monkeypatch)
    seen: list[bool] = []
    monkeypatch.setattr(stack, "status_json", lambda: seen.append(True))
    result = invoke("status", "--json")
    assert result.exit_code == 0, result.output
    assert seen == [True]
    assert calls == []


def test_stack_status_output_json_uses_json_path(invoke, monkeypatch):
    """`joidy status --output json` is equivalent to --json."""
    calls = _record_run(monkeypatch)
    seen: list[bool] = []
    monkeypatch.setattr(stack, "status_json", lambda: seen.append(True))
    result = invoke("status", "--output", "json")
    assert result.exit_code == 0, result.output
    assert seen == [True]
    assert calls == []


def test_stack_status_extra_arg_is_usage_error(invoke, monkeypatch):
    calls = _record_run(monkeypatch)
    result = invoke("status", "--json", "bogus")
    assert result.exit_code == 2, result.output
    assert calls == []


def test_stack_doctor_json_forwarded(invoke, monkeypatch):
    """`joidy doctor --json` maps to joidy.sh's own --json flag."""
    calls = _record_run(monkeypatch)
    result = invoke("doctor", "--json")
    assert result.exit_code == 0, result.output
    assert calls == [(["doctor", "--json"], {})]


def test_stack_no_color_maps_to_no_color_env(invoke, monkeypatch):
    """`joidy up --no-color` exports NO_COLOR=1 instead of forwarding the flag."""
    calls = _record_run(monkeypatch)
    result = invoke("up", "--no-color")
    assert result.exit_code == 0, result.output
    assert calls == [(["up"], {"NO_COLOR": "1"})]


def test_stack_no_color_before_subcommand(invoke, monkeypatch):
    calls = _record_run(monkeypatch)
    result = invoke("--no-color", "up")
    assert result.exit_code == 0, result.output
    assert calls == [(["up"], {"NO_COLOR": "1"})]


def test_stack_yes_maps_to_joidy_yes_env(invoke, monkeypatch):
    """`joidy up --yes` exports JOIDY_YES=1 so the pull prompt auto-accepts."""
    calls = _record_run(monkeypatch)
    result = invoke("up", "--yes")
    assert result.exit_code == 0, result.output
    assert calls == [(["up"], {"JOIDY_YES": "1"})]


@pytest.mark.parametrize(
    "argv",
    [
        ("up", "--api-url", "http://x"),
        ("logs", "--api-url=http://x"),
        ("logs", "--token", "t"),
        ("up", "--jq", "x"),
        ("up", "--output", "table"),
        ("up", "-o", "plain"),
        ("logs", "--output"),
        ("--api-url", "http://x", "up"),
        ("--token", "t", "logs"),
        ("--jq", "x", "up"),
        ("--output", "table", "up"),
    ],
)
def test_stack_unsupported_flags_exit_2(invoke, monkeypatch, argv):
    """Flags with no stack equivalent die with exit 2 — never forwarded raw."""
    calls = _record_run(monkeypatch)
    result = invoke(*argv)
    assert result.exit_code == 2, result.output
    assert calls == []


def test_stack_positional_and_command_flags_preserved(invoke, monkeypatch):
    """Command-level args still pass through verbatim."""
    calls = _record_run(monkeypatch)
    assert invoke("logs", "api").exit_code == 0
    assert invoke("idle", "enable", "--idle-hibernate-db").exit_code == 0
    assert invoke("restore", "x.dump", "--force").exit_code == 0
    assert calls == [
        (["logs", "api"], {}),
        (["idle", "enable", "--idle-hibernate-db"], {}),
        (["restore", "x.dump", "--force"], {}),
    ]
