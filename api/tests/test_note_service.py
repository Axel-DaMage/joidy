"""Unit tests for note_service — core note CRUD and tag/link sync logic."""

import sys
import types
import unittest
from unittest.mock import patch

from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

# Stub sqlite_vec before importing any app modules
if "sqlite_vec" not in sys.modules:
    _stub = types.ModuleType("sqlite_vec")
    _stub.__dict__["load"] = lambda _conn: None
    sys.modules["sqlite_vec"] = _stub

from database import Base
from models.note import Note, NoteLink, NoteTag
from services.note_service import (
    create_note,
    delete_note,
    get_or_create_tag,
    list_backlinks,
    note_to_response,
    sync_note_links,
    update_note,
)


class NoteServiceTestBase(unittest.TestCase):
    """Base class with in-memory SQLite setup."""

    def setUp(self) -> None:
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        # Create tag_cooccurrences table (used by tag_graph service)
        with self.engine.begin() as conn:
            try:
                conn.execute(
                    text(
                        "CREATE TABLE IF NOT EXISTS tag_cooccurrences "
                        "(tag_a_id INTEGER, tag_b_id INTEGER, weight INTEGER, "
                        "updated_at DATETIME DEFAULT CURRENT_TIMESTAMP)"
                    )
                )
            except Exception:
                pass  # Table may already exist via Base.metadata
        self.Session = sessionmaker(bind=self.engine)

    def tearDown(self) -> None:
        self.engine.dispose()


class TestGetOrCreateTag(NoteServiceTestBase):
    def test_creates_new_tag(self) -> None:
        with self.Session() as db:
            tag = get_or_create_tag(db, "python")
            db.commit()
            self.assertEqual(tag.name, "python")
            self.assertIsNotNone(tag.id)

    def test_returns_existing_tag(self) -> None:
        with self.Session() as db:
            tag1 = get_or_create_tag(db, "python")
            db.commit()
            tag2 = get_or_create_tag(db, "Python")  # Different case
            self.assertEqual(tag1.id, tag2.id)

    def test_normalizes_whitespace(self) -> None:
        with self.Session() as db:
            tag = get_or_create_tag(db, "  machine learning  ")
            db.commit()
            self.assertEqual(tag.name, "machine learning")


class TestNoteToResponse(NoteServiceTestBase):
    def test_serializes_note_with_tags(self) -> None:
        with self.Session() as db:
            note = Note(title="Test", content="Body", source="joidy")
            db.add(note)
            db.flush()
            tag = get_or_create_tag(db, "test-tag")
            db.add(NoteTag(note_id=note.id, tag_id=tag.id))
            db.commit()
            db.refresh(note)

            resp = note_to_response(note)
            self.assertEqual(resp["title"], "Test")
            self.assertEqual(resp["tags"], ["test-tag"])
            self.assertIn("created_at", resp)
            self.assertIn("updated_at", resp)


class TestCreateNote(NoteServiceTestBase):
    def test_creates_note_with_tags(self) -> None:
        with self.Session() as db:
            note, gami = create_note(
                db,
                title="My Note",
                content="Hello world",
                tags=["python", "tutorial"],
                source="joidy",
                source_path=None,
                rebuild_derived_data=False,
            )
            assert note is not None
            assert gami is not None
            self.assertIsNotNone(note.id)
            self.assertEqual(note.title, "My Note")
            self.assertEqual(len(note.tags), 2)
            self.assertIsNotNone(gami)

    def test_create_note_strips_empty_tags(self) -> None:
        with self.Session() as db:
            note, _ = create_note(
                db,
                title="Tag Test",
                content="Content",
                tags=["valid", "", "  ", "also-valid"],
                source="joidy",
                source_path=None,
                rebuild_derived_data=False,
            )
            assert note is not None
            tag_names = sorted([nt.tag.name for nt in note.tags])
            self.assertIn("valid", tag_names)
            self.assertIn("also-valid", tag_names)
            self.assertEqual(len(tag_names), 2)

    def test_create_note_sanitizes_title(self) -> None:
        with self.Session() as db:
            note, _ = create_note(
                db,
                title="Test <script>alert('xss')</script> Note",
                content="Safe content",
                tags=[],
                source="joidy",
                source_path=None,
                rebuild_derived_data=False,
            )
            assert note is not None
            self.assertNotIn("<script>", note.title)


class TestCreateNoteDedup(NoteServiceTestBase):
    """Idempotent creation by source_path (#1099)."""

    def setUp(self) -> None:
        super().setUp()
        self.env_patch = patch("services.vault_paths.read_env", return_value={})
        self.env_patch.start()
        # Keep the test hermetic — no touches to a real /vault mount
        self.write_patch = patch("services.note_service.write_to_vault", return_value=True)
        self.write_patch.start()

    def tearDown(self) -> None:
        self.write_patch.stop()
        self.env_patch.stop()
        super().tearDown()

    def test_same_source_path_reuses_existing_note(self) -> None:
        with self.Session() as db:
            first, gami1 = create_note(
                db,
                title="Daily",
                content="V1",
                tags=["daily"],
                source="joidy",
                source_path="/vault/Daily/2025-01-01.md",
                rebuild_derived_data=False,
            )
            assert first is not None
            assert gami1 is not None
            second, gami2 = create_note(
                db,
                title="Daily",
                content="V2",
                tags=[],
                source="joidy",
                source_path="/vault/Daily/2025-01-01.md",
                rebuild_derived_data=False,
            )
            assert second is not None
            assert gami2 is not None
            self.assertEqual(first.id, second.id)
            self.assertEqual(first.content, "V1")  # content untouched on dedup
            # No XP granted twice for the same source file
            self.assertEqual(gami2.xp_awarded, 0)

    def test_create_normalizes_client_side_vault_domain(self) -> None:
        # The frontend builds source_path with the host vault path from .env
        # (issue #1099): the service must store it on the effective domain.
        env = {"JOIDY_VAULT_PATH": "/home/user/ObsidianVault"}
        with (
            self.Session() as db,
            patch("services.vault_paths.read_env", return_value=env),
            patch("services.vault_paths.settings.vault_path", "/vault"),
        ):
            note, _ = create_note(
                db,
                title="Daily",
                content="C",
                tags=[],
                source="joidy",
                source_path="/home/user/ObsidianVault/Daily/x.md",
                rebuild_derived_data=False,
            )
            assert note is not None
            self.assertEqual(note.source_path, "/vault/Daily/x.md")


class TestUpdateNote(NoteServiceTestBase):
    def test_updates_title_and_content(self) -> None:
        with self.Session() as db:
            note, _ = create_note(
                db,
                title="Original",
                content="Old " * 50,
                tags=[],
                source="joidy",
                source_path=None,
                rebuild_derived_data=False,
            )
            assert note is not None
            updated, gami = update_note(
                db,
                note.id,
                title="Updated Title",
                content="New " * 50,
                rebuild_derived_data=False,
            )
            assert updated is not None
            self.assertEqual(updated.title, "Updated Title")
            self.assertIsNotNone(gami)

    def test_update_returns_none_for_missing_note(self) -> None:
        with self.Session() as db:
            note, gami = update_note(db, 99999, title="X", rebuild_derived_data=False)
            self.assertIsNone(note)
            self.assertIsNone(gami)

    def test_update_replaces_tags(self) -> None:
        with self.Session() as db:
            note, _ = create_note(
                db,
                title="Tags",
                content="C",
                tags=["old-tag"],
                source="joidy",
                source_path=None,
                rebuild_derived_data=False,
            )
            assert note is not None
            updated, _ = update_note(
                db,
                note.id,
                tags=["new-tag-a", "new-tag-b"],
                rebuild_derived_data=False,
            )
            assert updated is not None
            tag_names = sorted([nt.tag.name for nt in updated.tags])
            self.assertEqual(tag_names, ["new-tag-a", "new-tag-b"])


class TestDeleteNote(NoteServiceTestBase):
    def test_deletes_existing_note(self) -> None:
        with self.Session() as db:
            note, _ = create_note(
                db,
                title="Delete Me",
                content="X",
                tags=["removable"],
                source="joidy",
                source_path=None,
                rebuild_derived_data=False,
            )
            assert note is not None
            result = delete_note(db, note.id)
            self.assertTrue(result)
            self.assertIsNone(db.query(Note).filter(Note.id == note.id).first())

    def test_delete_returns_false_for_missing(self) -> None:
        with self.Session() as db:
            self.assertFalse(delete_note(db, 99999))


class TestSyncNoteLinks(NoteServiceTestBase):
    def test_parses_wikilinks(self) -> None:
        with self.Session() as db:
            target = Note(title="Target Note", content="", source="joidy")
            db.add(target)
            source = Note(title="Source", content="See [[Target Note]]", source="joidy")
            db.add(source)
            db.flush()

            sync_note_links(db, source.id, source.content)
            db.commit()

            links = db.query(NoteLink).filter(NoteLink.source_note_id == source.id).all()
            self.assertEqual(len(links), 1)
            self.assertEqual(links[0].target_note_id, target.id)

    def test_wikilinks_with_alias(self) -> None:
        with self.Session() as db:
            target = Note(title="My Note", content="", source="joidy")
            db.add(target)
            source = Note(title="Source", content="See [[My Note|alias]]", source="joidy")
            db.add(source)
            db.flush()

            sync_note_links(db, source.id, source.content)
            db.commit()

            links = db.query(NoteLink).filter(NoteLink.source_note_id == source.id).all()
            self.assertEqual(len(links), 1)

    def test_wikilinks_whitespace_edge_cases_and_adversarial_redos(self) -> None:
        import time

        from services.note_service import _extract_wikilink_titles

        self.assertEqual(
            sorted(_extract_wikilink_titles("[[  Alpha  ]] [[Beta|b]] [[a] [[Gamma]] [[]] [[|x]] [[EmptyAlias|]]")),
            ["Alpha", "Beta", "Gamma"],
        )

        # Adversarial ReDoS payloads that triggered polynomial backtracking on the old regex
        for payload in (
            "[[" + " " * 50_000,
            "[[" + "\\|" * 25_000,
            "[[ " * 10_000 + "]]",
        ):
            t0 = time.perf_counter()
            _extract_wikilink_titles(payload)
            elapsed = time.perf_counter() - t0
            self.assertLess(elapsed, 0.5, f"WikiLink parser took too long ({elapsed:.3f}s)")

    def test_wikilink_titles_capped(self) -> None:
        """#2275 — content-controlled wikilinks stop at MAX_WIKILINK_TARGETS
        so the link sync issues bounded queries and writes."""
        from services.note_service import MAX_WIKILINK_TARGETS, _extract_wikilink_titles

        total = MAX_WIKILINK_TARGETS + 50
        content = " ".join(f"[[T{i}]]" for i in range(total))
        self.assertEqual(len(_extract_wikilink_titles(content)), MAX_WIKILINK_TARGETS)

        with self.Session() as db:
            for i in range(total):
                db.add(Note(title=f"T{i}", content="", source="joidy"))
            source = Note(title="Source", content=content, source="joidy")
            db.add(source)
            db.flush()
            sync_note_links(db, source.id, content)
            db.commit()
            # Every title has a matching note, but the link burst is capped.
            link_count = db.query(NoteLink).filter(NoteLink.source_note_id == source.id).count()
            self.assertEqual(link_count, MAX_WIKILINK_TARGETS)

    def test_wikilink_wildcard_chars_match_literally(self) -> None:
        """#2275 — ``%``/``_`` in a wikilink title are literal now that the
        match is an exact ``lower() IN ()`` — the old OR-of-ILIKEs treated
        them as LIKE wildcards and over-linked."""
        with self.Session() as db:
            exact = Note(title="100%", content="", source="joidy")
            decoy = Note(title="10000 things", content="", source="joidy")
            source = Note(title="Source", content="see [[100%]]", source="joidy")
            db.add_all([exact, decoy, source])
            db.flush()

            sync_note_links(db, source.id, source.content)
            db.commit()

            links = db.query(NoteLink).filter(NoteLink.source_note_id == source.id).all()
            self.assertEqual([link.target_note_id for link in links], [exact.id])

    def test_wikilink_match_is_case_insensitive(self) -> None:
        with self.Session() as db:
            target = Note(title="Target Note", content="", source="joidy")
            source = Note(title="Source", content="See [[target note]]", source="joidy")
            db.add_all([target, source])
            db.flush()

            sync_note_links(db, source.id, source.content)
            db.commit()

            links = db.query(NoteLink).filter(NoteLink.source_note_id == source.id).all()
            self.assertEqual([link.target_note_id for link in links], [target.id])


class TestListBacklinks(NoteServiceTestBase):
    def test_returns_notes_linking_to_target(self) -> None:
        with self.Session() as db:
            target = Note(title="Target", content="", source="joidy")
            source1 = Note(title="Source1", content="[[Target]]", source="joidy")
            source2 = Note(title="Source2", content="[[Target]]", source="joidy")
            db.add_all([target, source1, source2])
            db.flush()

            sync_note_links(db, source1.id, source1.content)
            sync_note_links(db, source2.id, source2.content)
            db.commit()

            backlinks = list_backlinks(db, target.id)
            self.assertEqual(len(backlinks), 2)
            titles = sorted([n.title for n in backlinks])
            self.assertEqual(titles, ["Source1", "Source2"])


class TestWriteToVault(NoteServiceTestBase):
    def test_create_note_from_vault_skips_write_to_vault(self) -> None:
        with self.Session() as db, patch("services.note_service.write_to_vault") as mock_write:
            note, _ = create_note(
                db,
                title="Vault Note",
                content="Body",
                tags=[],
                source="obsidian",
                source_path="/vault/note.md",
                rebuild_derived_data=False,
                from_vault=True,
            )
            assert note is not None
            db.commit()
            mock_write.assert_not_called()
            self.assertEqual(note.source, "obsidian")

    def test_update_note_from_vault_skips_write_to_vault(self) -> None:
        with self.Session() as db, patch("services.note_service.write_to_vault") as mock_write:
            note, _ = create_note(
                db,
                title="Vault Note",
                content="Body",
                tags=[],
                source="obsidian",
                source_path="/vault/note.md",
                rebuild_derived_data=False,
            )
            assert note is not None
            mock_write.reset_mock()
            update_note(
                db,
                note.id,
                content="Updated body",
                rebuild_derived_data=False,
                from_vault=True,
            )
            db.commit()
            mock_write.assert_not_called()

    def test_write_to_vault_skips_noop_writes(self) -> None:
        from pathlib import Path

        from services.note_service import write_to_vault

        with self.Session() as db:
            note, _ = create_note(
                db,
                title="Vault Note",
                content="same content",
                tags=[],
                source="joidy",
                source_path=None,
                rebuild_derived_data=False,
            )
            assert note is not None
            note.source_path = "/tmp/joidy_test_note.md"
            db.commit()
            db.refresh(note)

            Path(note.source_path).write_text("same content", encoding="utf-8")
            try:
                with patch("services.note_service.settings.vault_path", "/tmp"):
                    result = write_to_vault(note, from_vault=False)
                    self.assertTrue(result)
                    mtime_after_first = Path(note.source_path).stat().st_mtime
                    # Second write with identical content should not re-touch the file
                    result = write_to_vault(note, from_vault=False)
                    self.assertTrue(result)
                    self.assertEqual(Path(note.source_path).stat().st_mtime, mtime_after_first)
            finally:
                Path(note.source_path).unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
