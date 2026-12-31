"""Non-TTY prompt refusal — commands must never block on prompts when piped.

``CliRunner`` already supplies a non-TTY stdin/stdout, so ``invoke`` exercises
the real ``output.is_interactive()`` guard. Unit-level cases additionally mock
``sys.stdin.isatty()``/``sys.stdout.isatty()`` to pin the guard's semantics
(stdin AND stdout must both be TTYs).
"""

from __future__ import annotations

import json
import sys

import httpx
import pytest
import typer
from joidy_cli import config, output
from joidy_cli.commands import notes as notes_mod

from tests.conftest import combined


class _Stream:
    """Minimal stream stand-in exposing only ``isatty()``."""

    def __init__(self, tty: bool):
        self._tty = tty

    def isatty(self) -> bool:
        return self._tty


# ---------------------------------------------------------------------------
# The guard itself
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("stdin_tty", "stdout_tty", "expected"),
    [
        (True, True, True),
        (False, True, False),  # piped stdin must disable prompts even on a TTY stdout
        (True, False, False),  # piped stdout likewise
        (False, False, False),
    ],
)
def test_is_interactive_requires_both_streams(monkeypatch, stdin_tty, stdout_tty, expected):
    monkeypatch.setattr(sys, "stdin", _Stream(stdin_tty))
    monkeypatch.setattr(sys, "stdout", _Stream(stdout_tty))
    assert output.is_interactive() is expected


def test_prompt_guard_when_only_stdin_is_piped(monkeypatch):
    """``notes new`` without --title must refuse even if stdout is a TTY."""
    monkeypatch.setattr(sys, "stdin", _Stream(False))
    monkeypatch.setattr(sys, "stdout", _Stream(True))
    with pytest.raises(typer.Exit) as excinfo:
        notes_mod._require_title(None)
    assert excinfo.value.exit_code == 2


def test_confirm_refuses_without_yes_on_non_tty(monkeypatch):
    monkeypatch.setattr(sys, "stdin", _Stream(False))
    monkeypatch.setattr(sys, "stdout", _Stream(True))
    monkeypatch.setattr(typer, "confirm", lambda p: pytest.fail("prompt must not be shown"))
    with pytest.raises(typer.Exit) as excinfo:
        output.confirm("Delete?")
    assert excinfo.value.exit_code == 2


def test_confirm_yes_short_circuits_without_prompting(monkeypatch):
    monkeypatch.setattr(typer, "confirm", lambda p: pytest.fail("--yes must skip the prompt"))
    output.confirm("Delete?", yes=True)


@pytest.mark.parametrize("answer", [True, False])
def test_confirm_prompts_on_tty_and_honours_answer(monkeypatch, answer):
    monkeypatch.setattr(sys, "stdin", _Stream(True))
    monkeypatch.setattr(sys, "stdout", _Stream(True))
    monkeypatch.setattr(typer, "confirm", lambda p: answer)
    if answer:
        output.confirm("Delete?")  # proceeds
    else:
        with pytest.raises(typer.Exit) as excinfo:
            output.confirm("Delete?")
        assert excinfo.value.exit_code == 1  # "aborted"


# ---------------------------------------------------------------------------
# Per-command prompt refusal (CliRunner supplies non-TTY stdin)
# ---------------------------------------------------------------------------

PROMPT_REFUSALS = [
    (("notes", "new"), "--title is required in non-interactive mode"),
    (("goals", "new"), "--title is required in non-interactive mode"),
    (("streaks", "new"), "--name is required in non-interactive mode"),
    (("tags", "new"), "--name is required in non-interactive mode"),
    (("calendar", "new"), "--title is required in non-interactive mode"),
    (("ai", "chat"), "prompt is required in non-interactive mode"),
    (("ai", "classify", "--note-id", "1"), "--content is required in non-interactive mode"),
    (("vault", "link"), "--repo-url is required in non-interactive mode"),
    (("vault", "init-repo"), "--name is required in non-interactive mode"),
    (("auth", "login"), "--password is required in non-interactive mode"),
    (("auth", "passwd"), "--current-password is required in non-interactive mode"),
    (("users", "new"), "--username is required in non-interactive mode"),
]


@pytest.mark.parametrize(
    ("args", "message"),
    PROMPT_REFUSALS,
    ids=[" ".join(args) for args, _ in PROMPT_REFUSALS],
)
def test_prompting_command_refuses_on_non_tty(invoke, api, args, message):
    result = invoke(*args)
    assert result.exit_code == 2
    assert message in combined(result)
    assert api.records == []  # refusal happens before any API traffic


def test_auth_login_refusal_hint_mentions_stdin_piping(invoke, api):
    result = invoke("auth", "login")
    assert result.exit_code == 2
    assert "--password -" in combined(result)


# ---------------------------------------------------------------------------
# Destructive commands: confirmation is refused without --yes
# ---------------------------------------------------------------------------

DESTRUCTIVE_REFUSALS = [
    ("notes", "rm", "7"),
    ("notes", "unshare", "7", "3"),
    ("goals", "rm", "7"),
    ("streaks", "rm", "7"),
    ("calendar", "rm", "7"),
    ("folders", "rm", "areas/work"),
    ("integrations", "disconnect", "github"),
    ("ai", "clear-history"),
    ("vault", "unlink"),
    ("vault", "conditions", "reset"),
    ("inbox", "triage", "--kind", "note", "--action", "delete", "--ref-id", "1"),
    ("users", "rm", "3"),
    ("users", "revoke-sessions", "3"),
    ("auth", "sessions", "revoke", "fam-1"),
]


@pytest.mark.parametrize("args", DESTRUCTIVE_REFUSALS, ids=[" ".join(a) for a in DESTRUCTIVE_REFUSALS])
def test_destructive_command_requires_yes_on_non_tty(invoke, api, args):
    result = invoke(*args)
    assert result.exit_code == 2
    assert "confirmation required" in combined(result)
    assert api.records == []  # nothing was mutated


def test_yes_flag_allows_destructive_non_interactive(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(204)
    result = invoke("notes", "rm", "7", "--yes")
    assert result.exit_code == 0, combined(result)
    assert api.records[-1].method == "DELETE" and api.records[-1].url.path == "/notes/7"


# ---------------------------------------------------------------------------
# The documented non-TTY alternatives keep working (piped stdin via ``-``)
# ---------------------------------------------------------------------------


def test_auth_login_password_dash_reads_piped_stdin(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(
        200, json={"access_token": "jwt-9", "refresh_token": "rt-9", "token_type": "bearer"}
    )
    result = invoke("auth", "login", "--username", "bob", "--password", "-", stdin="s3cret\n")
    assert result.exit_code == 0, combined(result)
    assert json.loads(api.records[-1].content) == {"username": "bob", "password": "s3cret"}
    assert config.get_token()[0] == "jwt-9"


def test_notes_content_dash_reads_piped_stdin(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(201, json={"id": 1})
    result = invoke("notes", "new", "--title", "T", "--content", "-", stdin="body text\n")
    assert result.exit_code == 0, combined(result)
    assert json.loads(api.records[-1].content)["content"] == "body text\n"


def test_structured_error_envelope_on_refusal(invoke, api):
    """Piped stdout activates the JSON error envelope on stderr."""
    result = invoke("notes", "new")
    assert result.exit_code == 2
    payload = json.loads(combined(result).strip().splitlines()[-1])
    assert payload["error"]["code"] == "usage_error"
    assert payload["error"]["exit_code"] == 2
    assert "--title" in payload["error"]["message"]
