"""End-to-end smoke test against a live Joidy API.

Skipped by default. Enable by pointing at a running stack:

    JOIDY_SMOKE_API_URL=http://localhost:8000 JOIDY_SMOKE_PASSWORD=<pw> \\
        pytest cli/tests/test_smoke.py -v

Covers the #1825 agent-native CLI contract against the live compose stack:
``--version``, ``--commands-json``, ``auth login/status/token``, ``notes``,
``goals``, ``streaks``, read-only domains (``tags``, ``gamification``,
``config``, ``sync``), structured JSON errors, and cleanup.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from joidy_cli.main import app
from typer.testing import CliRunner

API_URL = os.environ.get("JOIDY_SMOKE_API_URL")
PASSWORD = os.environ.get("JOIDY_SMOKE_PASSWORD", "")

pytestmark = pytest.mark.skipif(not API_URL, reason="set JOIDY_SMOKE_API_URL to run the live smoke test")


def _parse(result):
    return json.loads(result.output)


def test_smoke_agent_native_cli(tmp_path, monkeypatch):
    monkeypatch.setenv("JOIDY_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("JOIDY_API_URL", API_URL)
    monkeypatch.delenv("JOIDY_TOKEN", raising=False)
    runner = CliRunner()

    # Version parity with root VERSION + dynamic introspection manifest
    root_version = (Path(__file__).resolve().parents[2] / "VERSION").read_text(encoding="utf-8").strip()
    ver = runner.invoke(app, ["--version"])
    assert ver.exit_code == 0, ver.output
    assert root_version in ver.output

    manifest = runner.invoke(app, ["--commands-json"])
    assert manifest.exit_code == 0, manifest.output
    assert len(_parse(manifest)["commands"]) > 20

    # auth login + transparent token reuse
    login = runner.invoke(app, ["auth", "login", "--password", PASSWORD, "--json"])
    assert login.exit_code in (0, 3), login.output
    status = runner.invoke(app, ["auth", "status", "--json"])
    assert status.exit_code == 0, status.output

    # notes create -> get -> list
    note = runner.invoke(app, ["notes", "new", "--title", "joidy-cli-smoke", "--content", "smoke body", "--json"])
    assert note.exit_code == 0, note.output
    note_id = _parse(note)["id"]
    assert runner.invoke(app, ["notes", "get", str(note_id), "--json"]).exit_code == 0
    assert runner.invoke(app, ["notes", "ls", "--json"]).exit_code == 0

    # goals create -> list -> done
    goal = runner.invoke(app, ["goals", "new", "--title", "joidy-cli-smoke-goal", "--temporality", "DAILY", "--json"])
    assert goal.exit_code == 0, goal.output
    goal_id = _parse(goal)["id"]
    assert runner.invoke(app, ["goals", "ls", "--json"]).exit_code == 0
    assert runner.invoke(app, ["goals", "done", str(goal_id), "--json"]).exit_code == 0

    # streaks create -> checkin
    streak = runner.invoke(app, ["streaks", "new", "--name", "joidy-cli-smoke", "--json"])
    assert streak.exit_code == 0, streak.output
    streak_id = _parse(streak)["id"]
    checkin = runner.invoke(app, ["streaks", "checkin", str(streak_id), "--note", "smoke", "--json"])
    assert checkin.exit_code == 0, checkin.output

    # read-only domains
    for cmd in (
        ["tags", "ls", "--json"],
        ["gamification", "status", "--json"],
        ["config", "list", "--json"],
        ["sync", "status", "--json"],
    ):
        res = runner.invoke(app, cmd)
        assert res.exit_code == 0, f"{cmd} failed: {res.output}"
        _parse(res)

    # structured error + exit code 4 on missing resource
    missing = runner.invoke(app, ["goals", "get", "99999999", "--json"])
    assert missing.exit_code == 4, missing.output

    # cleanup
    assert runner.invoke(app, ["streaks", "rm", str(streak_id), "--yes", "--json"]).exit_code == 0
    assert runner.invoke(app, ["goals", "rm", str(goal_id), "--yes", "--json"]).exit_code == 0
    assert runner.invoke(app, ["notes", "rm", str(note_id), "--yes", "--json"]).exit_code == 0
