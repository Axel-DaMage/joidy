"""Stack commands delegate to scripts/joidy.sh, including update (#1967).

Flag mapping (#2367): global flags are translated to stack equivalents
(--json → JSON path or usage error, --no-color → NO_COLOR, --yes → JOIDY_YES)
and unsupported ones fail with exit 2 instead of reaching joidy.sh verbatim.
"""

from __future__ import annotations

import json
import subprocess

import pytest
import typer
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


# ─── #2349: docker/compose subprocess timeouts ────────────────────


def _fake_stack_cli(monkeypatch, tmp_path):
    """Point find_stack_cli at a stub script; return the script path."""
    script = tmp_path / "joidy.sh"
    script.write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setenv("JOIDY_STACK_CLI", str(script))
    return script


def test_status_json_passes_timeout_to_compose_ps(invoke, monkeypatch, tmp_path):
    """`docker compose ps` must run under a deadline — a wedged daemon
    otherwise hangs `joidy status --json` forever (#2349)."""
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "docker-compose.yml").write_text("services: {}\n", encoding="utf-8")
    monkeypatch.setenv("JOIDY_DIR", str(proj))
    captured: list[dict] = []

    class FakeProc:
        returncode = 0
        stdout = ""
        stderr = ""

    def fake_run(cmd, **kwargs):
        captured.append(kwargs)
        return FakeProc()

    monkeypatch.setattr(stack.subprocess, "run", fake_run)
    result = invoke("status", "--json")
    assert result.exit_code == 0, result.output
    assert captured[0]["timeout"] == stack.STATUS_PS_TIMEOUT


def test_status_json_timeout_emits_structured_error(invoke, monkeypatch, tmp_path):
    """Timeout → exit 5 with a JSON error envelope, never a traceback."""
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "docker-compose.yml").write_text("services: {}\n", encoding="utf-8")
    monkeypatch.setenv("JOIDY_DIR", str(proj))

    def wedged(cmd, **kwargs):
        raise subprocess.TimeoutExpired(cmd, kwargs.get("timeout"))

    monkeypatch.setattr(stack.subprocess, "run", wedged)
    result = invoke("status", "--json")
    assert result.exit_code == 5, result.output
    err_lines = [ln for ln in (getattr(result, "stderr", "") or "").splitlines() if ln.strip()]
    payload = json.loads(err_lines[-1])["error"]
    assert payload["code"] == "server_error"
    assert payload["exit_code"] == 5
    assert "timed out" in payload["message"]


def test_run_bounded_commands_pass_timeout(monkeypatch, tmp_path):
    """Delegated bounded commands get their STACK_RUN_TIMEOUTS ceiling."""
    _fake_stack_cli(monkeypatch, tmp_path)
    captured: list[dict] = []

    class FakeProc:
        returncode = 0

    def fake_run(cmd, **kwargs):
        captured.append(kwargs)
        return FakeProc()

    monkeypatch.setattr(stack.subprocess, "run", fake_run)
    for command in ("status", "doctor", "down", "sleep", "wake", "backup", "restore"):
        assert stack.run([command]) == 0
        assert captured[-1]["timeout"] == stack.STACK_RUN_TIMEOUTS[command]


def test_run_streaming_commands_stay_unbounded(monkeypatch, tmp_path):
    """`logs -f`, `idle run` and image pulls legitimately run forever —
    they must not get a deadline (#2349)."""
    _fake_stack_cli(monkeypatch, tmp_path)
    captured: list[dict] = []

    class FakeProc:
        returncode = 0

    def fake_run(cmd, **kwargs):
        captured.append(kwargs)
        return FakeProc()

    monkeypatch.setattr(stack.subprocess, "run", fake_run)
    for argv in (["logs"], ["idle", "run"], ["up"], ["update"], ["pull"], ["restart"]):
        assert stack.run(argv) == 0
        assert captured[-1]["timeout"] is None


def test_run_timeout_dies_server_error(monkeypatch, tmp_path):
    """A delegated command hitting the deadline dies with EXIT_SERVER."""
    _fake_stack_cli(monkeypatch, tmp_path)

    def wedged(cmd, **kwargs):
        raise subprocess.TimeoutExpired(cmd, kwargs.get("timeout"))

    monkeypatch.setattr(stack.subprocess, "run", wedged)
    with pytest.raises(typer.Exit) as exc_info:
        stack.run(["backup"])
    assert exc_info.value.exit_code == 5
