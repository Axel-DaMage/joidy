"""Goal files under the managed objectives folder are never notes.

The vault watcher used to import ``joidy_managed`` goal files as regular
notes, duplicating every Goal row in the notes tree, dashboard recents and
search — and letting note APIs write over files the Goal model owns.

The exclusion is deliberately **folder-scoped, not marker-scoped**:
``joidy_managed`` also marks daily notes (``daily_notes_folder``), which
must keep importing. The objectives folder itself is Joidy-managed
territory, so a folder-prefix match is the guard predicate.
"""

from unittest.mock import patch

from config import settings
from models.note import Note
from services.joidy_vault_writer import is_objectives_vault_path, objectives_folder_name
from services.note_service import accept_ai_tag, create_note, delete_note, update_note
from services.webhook_sync import process_webhook_event

GOAL_PATH = "/vault/Objetivos/7_my-goal.md"
GOAL_CONTENT = "---\ngoal_id: 7\njoidy_managed: true\nstate: ACTIVE\n---\n# My Goal\n\nDescription here"
# joidy_managed on a daily note — the marker overlap that makes a
# marker-scoped exclusion wrong.
DAILY_PATH = "/vault/Diario/2026-02-14.md"
DAILY_CONTENT = "---\njoidy_managed: true\ndate: 2026-02-14\n---\n# February 14, 2026\n"


def _phantom_goal_note(db_session) -> Note:
    """Insert a goal-file note directly — the shape the old watcher
    import left behind before the exclusion landed."""
    note = Note(title="7 my-goal", content=GOAL_CONTENT, source="obsidian", source_path=GOAL_PATH)
    db_session.add(note)
    db_session.commit()
    db_session.refresh(note)
    return note


class TestObjectivesPathPredicate:
    """The folder-prefix predicate is the single source of truth."""

    def test_folder_file_and_children_match(self):
        assert is_objectives_vault_path("/vault/Objetivos/7_x.md")
        assert is_objectives_vault_path("/vault/Objetivos/sub/7_x.md")

    def test_vault_relative_spelling_matches(self):
        # Stored/legacy rows can arrive vault-relative — the predicate
        # anchors them under the effective root first.
        assert is_objectives_vault_path("Objetivos/7_x.md")

    def test_other_folders_and_prefix_cousins_do_not_match(self):
        assert not is_objectives_vault_path("/vault/Diario/2026-01-01.md")
        assert not is_objectives_vault_path("/vault/ObjetivosArchive/7_x.md")
        assert not is_objectives_vault_path("/vault/ObjetivosExtra/7_x.md")
        assert not is_objectives_vault_path("/etc/passwd.md")
        assert not is_objectives_vault_path(None)
        assert not is_objectives_vault_path("")

    def test_custom_objectives_folder(self, monkeypatch):
        monkeypatch.setattr(settings, "vault_objectives_folder", "Metas")
        assert objectives_folder_name() == "Metas"
        assert is_objectives_vault_path("/vault/Metas/7_x.md")
        assert not is_objectives_vault_path("/vault/Objetivos/7_x.md")


class TestCreateNoteSkip:
    def test_objectives_folder_file_is_skipped(self, db_session):
        note, gami = create_note(
            db_session,
            title="7 my-goal",
            content=GOAL_CONTENT,
            tags=[],
            source="obsidian",
            source_path=GOAL_PATH,
            from_vault=True,
        )
        assert note is None
        assert gami is None
        assert db_session.query(Note).count() == 0

    def test_managed_daily_note_still_imports(self, db_session):
        """Critical regression case: ``joidy_managed`` daily notes carry the
        same marker as goal files but MUST keep importing as notes."""
        note, gami = create_note(
            db_session,
            title="February 14, 2026",
            content=DAILY_CONTENT,
            tags=[],
            source="obsidian",
            source_path=DAILY_PATH,
            from_vault=True,
        )
        assert note is not None
        assert gami is not None
        assert note.source_path == DAILY_PATH
        assert note.source == "obsidian"


class TestGoalFileNoteGuards:
    """A residual goal-file note answers not-found on every note API."""

    def test_update_returns_none(self, db_session):
        note = _phantom_goal_note(db_session)
        updated, gami = update_note(db_session, note.id, content="takeover attempt")
        assert updated is None
        assert gami is None
        db_session.refresh(note)
        assert note.content == GOAL_CONTENT

    def test_update_retarget_into_objectives_returns_none(self, db_session):
        note = Note(title="plain", content="c", source="obsidian", source_path="/vault/plain.md")
        db_session.add(note)
        db_session.commit()
        updated, gami = update_note(db_session, note.id, source_path=GOAL_PATH)
        assert updated is None
        assert gami is None

    def test_delete_returns_false(self, db_session):
        note = _phantom_goal_note(db_session)
        assert delete_note(db_session, note.id) is False
        assert db_session.get(Note, note.id) is not None

    def test_accept_ai_tag_returns_none(self, db_session):
        note = _phantom_goal_note(db_session)
        tag, gami = accept_ai_tag(db_session, note.id, "sneaky")
        assert tag is None
        assert gami is None


class TestRouterGuards:
    """HTTP surface: watcher traffic resolves quietly, everything else 404s."""

    def test_watcher_post_for_goal_file_is_204(self, client, db_session, worker_headers):
        res = client.post(
            "/notes/",
            json={
                "title": "7 my-goal",
                "content": GOAL_CONTENT,
                "tags": [],
                "source": "obsidian",
                "source_path": GOAL_PATH,
            },
            headers={**worker_headers, "X-From-Vault": "1"},
        )
        assert res.status_code == 204
        assert db_session.query(Note).count() == 0

    def test_watcher_post_for_managed_daily_note_creates(self, client, db_session, worker_headers):
        res = client.post(
            "/notes/",
            json={
                "title": "February 14, 2026",
                "content": DAILY_CONTENT,
                "tags": [],
                "source": "obsidian",
                "source_path": DAILY_PATH,
            },
            headers={**worker_headers, "X-From-Vault": "1"},
        )
        assert res.status_code == 201
        assert db_session.query(Note).filter(Note.source_path == DAILY_PATH).count() == 1

    def test_direct_create_into_objectives_folder_is_400(self, client, db_session):
        res = client.post(
            "/notes/",
            json={
                "title": "planted",
                "content": "x",
                "tags": [],
                "source": "joidy",
                "source_path": GOAL_PATH,
            },
        )
        assert res.status_code == 400
        assert db_session.query(Note).count() == 0

    def test_goal_file_note_is_404_everywhere(self, client, db_session):
        note = _phantom_goal_note(db_session)
        assert client.get(f"/notes/{note.id}").status_code == 404
        assert client.put(f"/notes/{note.id}", json={"content": "takeover"}).status_code == 404
        assert client.put(f"/notes/{note.id}", json={"source_path": "/vault/other.md"}).status_code == 404
        assert client.delete(f"/notes/{note.id}").status_code == 404
        assert db_session.get(Note, note.id) is not None

    def test_goal_file_note_hidden_from_lists(self, client, db_session):
        _phantom_goal_note(db_session)
        db_session.add(Note(title="real", content="c", source="obsidian", source_path="/vault/real.md"))
        db_session.commit()

        res = client.get("/notes/")
        assert res.status_code == 200
        assert [n["title"] for n in res.json()] == ["real"]

        res = client.get("/notes/source-paths")
        assert res.status_code == 200
        assert res.json() == ["/vault/real.md"]


class TestWebhookSkip:
    """Webhook-delivered goal file events are acknowledged, never imported."""

    @patch("config.settings.vault_webhook_secret", "")
    @patch("config.settings.auth_password", "")
    def test_webhook_create_skips_objectives_folder(self, client, db_session):
        resp = client.post(
            "/webhook/vault",
            json={"event": "create", "path": "/vault/Objetivos/9_w.md", "content": GOAL_CONTENT},
        )
        assert resp.status_code == 200
        assert resp.json()["action"] == "skipped"
        assert db_session.query(Note).count() == 0

    @patch("config.settings.vault_webhook_secret", "")
    @patch("config.settings.auth_password", "")
    def test_webhook_delete_skips_objectives_folder(self, client, db_session):
        _phantom_goal_note(db_session)
        resp = client.post(
            "/webhook/vault",
            json={"event": "delete", "path": GOAL_PATH},
        )
        assert resp.status_code == 200
        assert resp.json()["action"] == "skipped"

    def test_process_webhook_event_skips_objectives_folder(self, db_session):
        result = process_webhook_event(
            db_session,
            event="update",
            path="/vault/Objetivos/9_w.md",
            content=GOAL_CONTENT,
        )
        assert result["action"] == "skipped"
        assert result["note_id"] is None
