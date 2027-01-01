# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Tests for /internal/agent-tools (#2549).

AC coverage: internal-secret enforcement on the callback endpoint, read-tool
execution (search_notes / get_note / list_goals), schema rejection of bad
arguments, and unknown-tool handling.
"""

from __future__ import annotations

import pytest
from models.goal import Goal
from models.note import Note
from services.note_service import create_note


def _make_note(db_session, title="Metas 2026", content="# Metas\n\nAprender Rust") -> Note:
    note, _ = create_note(
        db_session,
        title=title,
        content=content,
        tags=["metas"],
        source="joidy",
        source_path=None,
    )
    assert note is not None
    return note


@pytest.fixture
def internal_secret(monkeypatch):
    """Configure the shared internal secret; client must present it."""
    monkeypatch.setattr("services.collab_service.get_effective_secret", lambda key, fallback="": "agent-secret")
    return {"X-Internal-Secret": "agent-secret"}


class TestInternalAuth:
    """The callback endpoint enforces X-Internal-Secret (#2549 AC)."""

    def test_no_secret_configured_allows_loopback_dev(self, client, db_session):
        """Dev/test posture: no secret configured → loopback caller allowed."""
        resp = client.get("/internal/agent-tools")
        assert resp.status_code == 200

    def test_no_secret_configured_desktop_fails_closed(self, client, db_session, monkeypatch):
        """APP_ENV=desktop (#2315): the loopback dev bypass is not offered —
        the bundled runtime always generates INTERNAL_SECRET, so a missing
        secret must fail closed exactly like production."""
        from config import settings

        monkeypatch.setattr(settings, "app_env", "desktop")
        resp = client.get("/internal/agent-tools")
        assert resp.status_code == 401

    def test_secret_required_when_configured(self, client, internal_secret):
        resp = client.get("/internal/agent-tools")
        assert resp.status_code == 401

    def test_wrong_secret_rejected(self, client, internal_secret):
        resp = client.get("/internal/agent-tools", headers={"X-Internal-Secret": "nope"})
        assert resp.status_code == 401

    def test_correct_secret_accepted(self, client, internal_secret):
        resp = client.get("/internal/agent-tools", headers=internal_secret)
        assert resp.status_code == 200

    def test_execution_requires_secret(self, client, db_session, internal_secret):
        note = _make_note(db_session)
        resp = client.post("/internal/agent-tools/get_note", json={"arguments": {"note_id": note.id}})
        assert resp.status_code == 401


class TestToolListing:
    def test_lists_registered_tools(self, client):
        resp = client.get("/internal/agent-tools")
        names = {t["name"] for t in resp.json()["tools"]}
        assert {"search_notes", "get_note", "list_goals"} <= names
        for t in resp.json()["tools"]:
            assert t["parameters"]["type"] == "object"


class TestToolExecution:
    def test_search_notes_finds_match(self, client, db_session):
        _make_note(db_session)
        resp = client.post(
            "/internal/agent-tools/search_notes",
            json={"arguments": {"query": "Metas"}},
        )
        assert resp.status_code == 200
        result = resp.json()["result"]
        assert result["count"] == 1
        assert result["notes"][0]["title"] == "Metas 2026"
        assert "metas" in result["notes"][0]["tags"]

    def test_search_notes_no_match(self, client, db_session):
        _make_note(db_session)
        resp = client.post(
            "/internal/agent-tools/search_notes",
            json={"arguments": {"query": "nonexistent-xyz"}},
        )
        assert resp.status_code == 200
        assert resp.json()["result"]["count"] == 0

    def test_search_notes_like_metachars_are_literal(self, client, db_session):
        """A model-supplied ``%`` must not become a LIKE wildcard."""
        _make_note(db_session, title="exact", content="body")
        resp = client.post(
            "/internal/agent-tools/search_notes",
            json={"arguments": {"query": "%%%"}},
        )
        assert resp.status_code == 200
        assert resp.json()["result"]["count"] == 0

    def test_get_note_returns_content(self, client, db_session):
        note = _make_note(db_session)
        resp = client.post(
            "/internal/agent-tools/get_note",
            json={"arguments": {"note_id": note.id}},
        )
        assert resp.status_code == 200
        result = resp.json()["result"]
        assert result["id"] == note.id
        assert "Aprender Rust" in result["content"]
        assert result["tags"] == ["metas"]

    def test_get_note_missing_returns_error_payload(self, client, db_session):
        resp = client.post(
            "/internal/agent-tools/get_note",
            json={"arguments": {"note_id": 99999}},
        )
        assert resp.status_code == 200
        assert resp.json()["result"]["error"] == "note not found"

    def test_list_goals(self, client, db_session):
        db_session.add(Goal(title="Correr 5k"))
        db_session.flush()
        resp = client.post("/internal/agent-tools/list_goals", json={"arguments": {}})
        assert resp.status_code == 200
        goals = resp.json()["result"]["goals"]
        assert any(g["title"] == "Correr 5k" for g in goals)

    def test_unknown_tool_404(self, client, db_session):
        resp = client.post("/internal/agent-tools/drop_database", json={"arguments": {}})
        assert resp.status_code == 404

    def test_bad_arguments_422(self, client, db_session):
        """Schema-invalid args are rejected before the tool runs (#2549)."""
        resp = client.post(
            "/internal/agent-tools/search_notes",
            json={"arguments": {"query": ""}},
        )
        assert resp.status_code == 422

    def test_wrong_arg_type_422(self, client, db_session):
        resp = client.post(
            "/internal/agent-tools/get_note",
            json={"arguments": {"note_id": "abc"}},
        )
        assert resp.status_code == 422
