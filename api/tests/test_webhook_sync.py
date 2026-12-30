"""Unit tests for webhook_sync service — create/update/delete event processing.

Runs on the shared conftest ``db_session`` fixture (PostgreSQL + pgvector in
CI, SQLite fallback locally) like the rest of the suite (#2334): the previous
per-test private ``sqlite:///:memory:`` engine plus hand-rolled
``tag_cooccurrences`` DDL bypassed the Postgres conftest entirely — schema
could drift silently from the models and the whole webhook
create/update/delete/conflict path never ran against Postgres (#409).
``TagCooccurrence`` is a real model in ``models/note.py``, so the shared
``Base.metadata.create_all`` already builds the table; no manual DDL needed.
"""

import time
from unittest.mock import patch

import pytest
from models.note import Note
from models.sync_state import SyncState
from services.sync_service import update_local_mtime
from services.webhook_sync import (
    _extract_tags,
    _parse_frontmatter,
    _title_from_path,
    process_webhook_event,
)


@pytest.fixture(autouse=True)
def _block_vault_writes():
    """Keep webhook tests off the filesystem.

    Webhook ingestion is vault-sourced (``from_vault=True``) so note_service
    never calls ``write_to_vault`` — patch it anyway so a future regression in
    that flag cannot touch the vault instead of failing the test.
    """
    with patch("services.note_service.write_to_vault", return_value=False):
        yield


class TestParseFrontmatter:
    def test_extracts_title_and_body(self) -> None:
        content = "---\ntitle: My Note\ntags: [python, web]\n---\n# Body text"
        fm, body = _parse_frontmatter(content)
        assert fm["title"] == "My Note"
        assert fm["tags"] == "[python, web]"
        assert body == "# Body text"

    def test_no_frontmatter(self) -> None:
        content = "Just plain text"
        fm, body = _parse_frontmatter(content)
        assert fm == {}
        assert body == "Just plain text"


class TestExtractTags:
    def test_frontmatter_and_inline(self) -> None:
        content = "---\ntags: [python, web]\n---\n#python is great #too"
        fm, _ = _parse_frontmatter(content)
        tags = _extract_tags(content, fm)
        assert "python" in tags
        assert "web" in tags
        assert "too" in tags

    def test_no_tags(self) -> None:
        tags = _extract_tags("no tags here", {})
        assert tags == []


class TestTitleFromPath:
    def test_simple_path(self) -> None:
        assert _title_from_path("/vault/my-note.md") == "My Note"

    def test_nested_path(self) -> None:
        assert _title_from_path("/vault/folder/another_note.md") == "Another Note"


class TestProcessWebhookCreate:
    def test_create_new_note(self, db_session) -> None:
        result = process_webhook_event(
            db_session,
            event="create",
            path="/vault/test-note.md",
            content="# Test Note\n\nHello world",
            source="obsidian",
        )
        db_session.commit()

        assert result["status"] == "ok"
        assert result["action"] == "created"
        assert result["note_id"] is not None

        note = db_session.query(Note).filter(Note.source_path == "/vault/test-note.md").first()
        assert note is not None
        assert note.source == "obsidian"

    def test_create_with_frontmatter_title(self, db_session) -> None:
        content = "---\ntitle: Custom Title\ntags: [python]\n---\nBody"
        process_webhook_event(
            db_session,
            event="create",
            path="/vault/note.md",
            content=content,
            source="obsidian",
        )
        db_session.commit()

        note = db_session.query(Note).filter(Note.source_path == "/vault/note.md").first()
        assert note is not None
        assert note.title == "Custom Title"

    def test_create_extracts_tags(self, db_session) -> None:
        content = "---\ntags: [python, web]\n---\n#python is great"
        process_webhook_event(
            db_session,
            event="create",
            path="/vault/tagged.md",
            content=content,
            source="obsidian",
        )
        db_session.commit()

        note = db_session.query(Note).filter(Note.source_path == "/vault/tagged.md").first()
        assert note is not None
        tag_names = {nt.tag.name for nt in note.tags}
        assert "python" in tag_names
        assert "web" in tag_names

    def test_create_sets_sync_state(self, db_session) -> None:
        result = process_webhook_event(
            db_session,
            event="create",
            path="/vault/synced.md",
            content="content",
            mtime=1700000000,
            source="obsidian",
        )
        db_session.commit()

        sync = db_session.query(SyncState).filter(SyncState.note_id == result["note_id"]).first()
        assert sync is not None
        assert sync.remote_mtime is not None
        assert sync.conflict is False


class TestProcessWebhookUpdate:
    def test_update_existing_note(self, db_session) -> None:
        process_webhook_event(
            db_session,
            event="create",
            path="/vault/update.md",
            content="original content",
            source="obsidian",
        )
        db_session.commit()

        result = process_webhook_event(
            db_session,
            event="update",
            path="/vault/update.md",
            content="updated content",
            source="obsidian",
        )
        db_session.commit()

        assert result["action"] == "updated"

        note = db_session.query(Note).filter(Note.source_path == "/vault/update.md").first()
        assert note is not None
        assert note.content == "updated content"

    def test_update_creates_if_not_found(self, db_session) -> None:
        result = process_webhook_event(
            db_session,
            event="update",
            path="/vault/missing.md",
            content="content for missing note",
            source="obsidian",
        )
        db_session.commit()

        assert result["action"] == "created"


class TestProcessWebhookDelete:
    def test_delete_existing_note(self, db_session) -> None:
        create_result = process_webhook_event(
            db_session,
            event="create",
            path="/vault/delete-me.md",
            content="to be deleted",
            source="obsidian",
        )
        db_session.commit()
        note_id = create_result["note_id"]

        result = process_webhook_event(
            db_session,
            event="delete",
            path="/vault/delete-me.md",
            source="obsidian",
        )
        db_session.commit()

        assert result["action"] == "deleted"
        assert result["note_id"] == note_id

        note = db_session.query(Note).filter(Note.id == note_id).first()
        assert note is None

    def test_delete_unknown_path_is_noop(self, db_session) -> None:
        result = process_webhook_event(
            db_session,
            event="delete",
            path="/vault/nonexistent.md",
            source="obsidian",
        )
        db_session.commit()

        assert result["action"] == "noop"
        assert result["note_id"] is None


class TestProcessWebhookValidation:
    def test_invalid_event_raises(self, db_session) -> None:
        with pytest.raises(ValueError):
            process_webhook_event(
                db_session,
                event="invalid",
                path="/vault/note.md",
                content="content",
                source="obsidian",
            )

    def test_create_without_content_raises(self, db_session) -> None:
        with pytest.raises(ValueError):
            process_webhook_event(
                db_session,
                event="create",
                path="/vault/note.md",
                content=None,
                source="obsidian",
            )

    def test_update_without_content_raises(self, db_session) -> None:
        with pytest.raises(ValueError):
            process_webhook_event(
                db_session,
                event="update",
                path="/vault/note.md",
                content=None,
                source="obsidian",
            )


class TestProcessWebhookConflict:
    """Conflict detection — when remote mtime diverges from local mtime beyond
    the tolerance window, the sync state should be flagged as conflicted (#402)."""

    def test_no_conflict_when_local_mtime_missing(self, db_session) -> None:
        """A note with no prior local_mtime (fresh from vault) should not be
        flagged as conflicted even if a remote mtime is provided."""
        result = process_webhook_event(
            db_session,
            event="create",
            path="/vault/no-conflict.md",
            content="content",
            mtime=1700000000,
            source="obsidian",
        )
        db_session.commit()
        assert result["conflict"] is False

    def test_conflict_detected_on_diverging_mtimes(self, db_session) -> None:
        """When local_mtime was set (note edited in Joidy) and the remote
        mtime differs significantly, a conflict should be flagged."""
        # Create the note first.
        create_result = process_webhook_event(
            db_session,
            event="create",
            path="/vault/conflict-note.md",
            content="original",
            mtime=1700000000,
            source="obsidian",
        )
        db_session.commit()
        note_id = create_result["note_id"]

        # Simulate a local edit (sets local_mtime to now).
        update_local_mtime(db_session, note_id)
        db_session.commit()

        # Now a webhook update arrives with a remote mtime far in the past.
        result = process_webhook_event(
            db_session,
            event="update",
            path="/vault/conflict-note.md",
            content="remote content",
            mtime=1600000000,  # ~2020, far from local_mtime
            source="obsidian",
        )
        db_session.commit()

        assert result["conflict"] is True

    def test_no_conflict_when_mtimes_within_tolerance(self, db_session) -> None:
        """When local and remote mtimes are within the 2s tolerance window,
        no conflict should be flagged."""
        create_result = process_webhook_event(
            db_session,
            event="create",
            path="/vault/synced-note.md",
            content="original",
            mtime=1700000000,
            source="obsidian",
        )
        db_session.commit()
        note_id = create_result["note_id"]

        update_local_mtime(db_session, note_id)
        db_session.commit()

        # Remote mtime within ~1s of local (now) — should not conflict.
        now_ts = int(time.time())
        result = process_webhook_event(
            db_session,
            event="update",
            path="/vault/synced-note.md",
            content="updated content",
            mtime=now_ts,  # ~now, within tolerance
            source="obsidian",
        )
        db_session.commit()

        assert result["conflict"] is False

    def test_sync_state_remote_mtime_set(self, db_session) -> None:
        """The SyncState record should store the remote mtime from the webhook."""
        result = process_webhook_event(
            db_session,
            event="create",
            path="/vault/mtime-test.md",
            content="content",
            mtime=1700000123,
            source="obsidian",
        )
        db_session.commit()

        sync = db_session.query(SyncState).filter(SyncState.note_id == result["note_id"]).first()
        assert sync is not None
        assert sync.remote_mtime is not None
        assert sync.last_synced_at is not None

    def test_delete_removes_sync_state(self, db_session) -> None:
        """Deleting a note via webhook should also remove its SyncState to
        avoid orphaned FK references."""
        create_result = process_webhook_event(
            db_session,
            event="create",
            path="/vault/delete-sync.md",
            content="content",
            mtime=1700000000,
            source="obsidian",
        )
        db_session.commit()
        note_id = create_result["note_id"]

        process_webhook_event(
            db_session,
            event="delete",
            path="/vault/delete-sync.md",
            source="obsidian",
        )
        db_session.commit()

        sync = db_session.query(SyncState).filter(SyncState.note_id == note_id).first()
        assert sync is None
