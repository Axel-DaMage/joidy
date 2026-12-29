"""Non-TTY / piped output-contract regression tests (#2369).

Under ``CliRunner`` stdout is never a TTY, so every ``invoke`` below exercises
the piped path — the mode agents actually run in. The subprocess tests verify
the same contract against a real OS-level non-TTY.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import httpx
import pytest
import typer
from joidy_cli import main as main_mod
from joidy_cli import output
from joidy_cli.commands import calendar, goals, notes, streaks, tags, vault

from tests.conftest import output_json

CLI_DIR = Path(__file__).resolve().parent.parent


def _stderr(result) -> str:
    return getattr(result, "stderr", "") or ""


def _stderr_json(result) -> dict:
    lines = [line for line in _stderr(result).splitlines() if line.strip()]
    return json.loads(lines[-1])


def _run_cli(*args: str, stdin=subprocess.DEVNULL) -> subprocess.CompletedProcess:
    env = {**os.environ, "PYTHONPATH": str(CLI_DIR)}
    return subprocess.run(
        [sys.executable, "-m", "joidy_cli.main", *args],
        capture_output=True,
        text=True,
        stdin=stdin,
        env=env,
        timeout=30,
        check=False,
    )


# --- A. piped stdout ⇒ structured JSON errors on stderr ----------------------


def test_piped_stdout_enables_json_errors(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(404, json={"detail": "Goal not found"})
    result = invoke("goals", "get", "999")
    assert result.exit_code == 4
    payload = _stderr_json(result)
    assert payload["error"]["code"] == "not_found"
    assert payload["error"]["exit_code"] == 4
    assert "Goal not found" in payload["error"]["message"]
    assert "joidy: error" not in result.output


def test_piped_usage_error_is_json(invoke):
    result = invoke("notes", "ls", "--output", "bogus")
    assert result.exit_code == 2
    payload = _stderr_json(result)
    assert payload["error"]["code"] == "usage_error"


def test_subprocess_piped_stderr_is_json_envelope():
    proc = _run_cli("notes", "rm", "3")
    assert proc.returncode == 2
    assert proc.stdout == ""
    payload = json.loads(proc.stderr.strip().splitlines()[-1])
    assert payload["error"]["code"] == "usage_error"
    assert payload["error"]["exit_code"] == 2


# --- B. export notes / auth token honor resolve_format -----------------------


def test_export_notes_piped_emits_json_envelope(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(200, content=b"# Export\nHello")
    result = invoke("export", "notes", "--format", "markdown")
    assert result.exit_code == 0
    data = output_json(result)
    assert data["format"] == "markdown"
    assert data["content"] == "# Export\nHello"
    assert data["bytes"] == len(b"# Export\nHello")


def test_export_notes_explicit_plain_and_raw(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(200, content=b"# Export\nHello")

    plain = invoke("export", "notes", "--output", "plain")
    assert plain.exit_code == 0
    assert plain.output == "# Export\nHello\n"

    raw = invoke("export", "notes", "--raw", "--output", "json")
    assert raw.exit_code == 0
    assert raw.output == "# Export\nHello\n"


def test_export_notes_jq_applies_to_envelope(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(200, content=b"# Export\nHello")
    result = invoke("export", "notes", "--jq", "content")
    assert result.exit_code == 0
    assert output_json(result) == "# Export\nHello"


def test_auth_token_piped_emits_json_envelope(invoke):
    result = invoke("auth", "token", "--token", "jwt-x")
    assert result.exit_code == 0
    data = output_json(result)
    assert data["token"] == "jwt-x"
    assert "source" in data


def test_auth_token_explicit_plain_prints_bare_token(invoke):
    result = invoke("auth", "token", "--token", "jwt-x", "--output", "plain")
    assert result.exit_code == 0
    assert result.output == "jwt-x\n"


def test_auth_token_jq_extracts_value(invoke):
    result = invoke("auth", "token", "--token", "jwt-x", "--jq", "token")
    assert result.exit_code == 0
    assert output_json(result) == "jwt-x"


def test_subprocess_auth_token_piped_is_json():
    proc = _run_cli("auth", "token", "--token", "jwt-x")
    assert proc.returncode == 0
    assert json.loads(proc.stdout)["token"] == "jwt-x"

    proc_plain = _run_cli("auth", "token", "--token", "jwt-x", "--output", "plain")
    assert proc_plain.returncode == 0
    assert proc_plain.stdout == "jwt-x\n"


# --- C. no prompt text reaches stdout when non-interactive -------------------


def test_confirm_never_writes_prompt_to_piped_stdout(invoke, api):
    result = invoke("notes", "rm", "3")
    assert result.exit_code == 2
    assert "Delete note" not in result.output
    assert "joidy: error" not in result.output
    payload = _stderr_json(result)
    assert payload["error"]["code"] == "usage_error"
    assert api.records == []  # the DELETE must not fire


def test_confirm_refuses_when_only_stdin_is_tty(monkeypatch, capsys):
    """stdin TTY + piped stdout must refuse to prompt — the prompt would leak into the pipe."""
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: False)
    with pytest.raises(typer.Exit) as exc_info:
        output.confirm("Delete note 3?")
    assert exc_info.value.exit_code == 2
    assert "Delete note" not in capsys.readouterr().out


def test_require_helpers_use_is_interactive(monkeypatch, capsys):
    """Every ``_require_*`` helper must gate prompts on stdin AND stdout."""
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: False)
    helpers = (
        notes._require_title,
        goals._require_title,
        calendar._require_title,
        tags._require_name,
        streaks._require_name,
        vault._require_repo_url,
        vault._require_repo_name,
    )
    for helper in helpers:
        with pytest.raises(typer.Exit) as exc_info:
            helper(None)
        assert exc_info.value.exit_code == 2, helper.__module__
    assert capsys.readouterr().out == ""


# --- D. unexpected exceptions never leak tracebacks ---------------------------


def test_unexpected_exception_structured_json_error(monkeypatch, capsys):
    def _boom() -> None:
        raise KeyError("exploded")

    monkeypatch.setattr(main_mod, "app", _boom)
    output.configure(json_errors=True)
    try:
        with pytest.raises(typer.Exit) as exc_info:
            main_mod.main()
    finally:
        output.configure(json_errors=False)
    assert exc_info.value.exit_code == 1
    err = capsys.readouterr().err
    assert "Traceback" not in err
    payload = json.loads(err.strip().splitlines()[-1])
    assert payload["error"]["code"] == "error"
    assert payload["error"]["exit_code"] == 1
    assert "exploded" in payload["error"]["message"]


def test_unexpected_exception_plain_error_when_not_json(monkeypatch, capsys):
    def _boom() -> None:
        raise RuntimeError("kaput")

    monkeypatch.setattr(main_mod, "app", _boom)
    output.configure(json_errors=False)
    with pytest.raises(typer.Exit) as exc_info:
        main_mod.main()
    assert exc_info.value.exit_code == 1
    err = capsys.readouterr().err
    assert "Traceback" not in err
    assert "kaput" in err


# --- E. delete-family JSON schema ---------------------------------------------


def test_deletes_emit_consistent_schema_on_empty_body(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(204)

    res = invoke("folders", "rm", "Archive", "--yes")
    assert res.exit_code == 0
    assert output_json(res) == {"status": "deleted", "path": "Archive"}

    res = invoke("vault", "unlink", "--yes")
    assert res.exit_code == 0
    assert output_json(res) == {"status": "deleted", "vault_id": "default"}

    res = invoke("streaks", "uncheckin", "7")
    assert res.exit_code == 0
    assert output_json(res) == {"status": "deleted", "id": 7}


def test_deletes_preserve_api_body_when_present(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(200, json={"deleted": "Archive", "count": 3})
    res = invoke("folders", "rm", "Archive", "--yes")
    assert res.exit_code == 0
    assert output_json(res) == {"deleted": "Archive", "count": 3}
