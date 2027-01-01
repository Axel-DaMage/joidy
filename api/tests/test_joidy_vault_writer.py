"""Unit tests for joidy_vault_writer — vault file I/O, markdown generation,
goal file CRUD, daily journal writing, and goal restoration from vault.

The vault writer is the core integration between Joidy and Obsidian: it writes
Joidy-owned files into configurable managed folders inside the vault. Bugs here could
corrupt user vault files or lose goal data (#402). All filesystem operations use
tempfile.TemporaryDirectory so tests never touch a real vault.
"""

import sys
import tempfile
import types
import unittest
from datetime import UTC, date, datetime, time
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

# Stub sqlite_vec before importing app modules (matches conftest pattern).
if "sqlite_vec" not in sys.modules:
    _stub = types.ModuleType("sqlite_vec")
    _stub.__dict__["load"] = lambda _conn: None
    sys.modules["sqlite_vec"] = _stub

from config import settings
from database import Base
from models.calendar_task import CalendarTask
from models.daily_session import CLOSE_MODE_MANUAL, STARTUP_COMPLETED, DailySession
from models.gamification import StreakRecord, UserStats, XPEvent
from models.goal import Goal
from models.mood_entry import MoodEntry
from models.note import Note, Tag
from models.skill import Skill
from services.joidy_vault_writer import (
    GENERATED_HEADER,
    OBJECTIVES_DIR,
    _frontmatter_scalar,
    _parse_goal_content,
    daily_note_date_patterns,
    delete_goal_file,
    get_objectives_dir,
    get_vault_path,
    read_goal_file,
    restore_goals_from_vault,
    slugify,
    update_goal_file,
    validate_managed_folder,
    write_daily,
    write_goal_file,
    write_objectives,
    write_skills,
)


class VaultWriterTestBase(unittest.TestCase):
    """Base class with a temporary vault directory and in-memory SQLite DB."""

    def setUp(self) -> None:
        self._orig_vault = settings.vault_path
        self._orig_daily = settings.daily_notes_folder
        self._orig_objectives = settings.vault_objectives_folder
        self._orig_skills = settings.vault_skills_folder
        self._orig_date_format = settings.daily_notes_date_format
        self._tmpdir = tempfile.TemporaryDirectory()
        settings.vault_path = self._tmpdir.name
        settings.daily_notes_folder = "Diario"
        settings.vault_objectives_folder = OBJECTIVES_DIR
        settings.vault_skills_folder = "Habilidades"
        settings.daily_notes_date_format = "YYYY-MM-DD"

        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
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
                pass
        self.Session = sessionmaker(bind=self.engine)

    def tearDown(self) -> None:
        settings.vault_path = self._orig_vault
        settings.daily_notes_folder = self._orig_daily
        settings.vault_objectives_folder = self._orig_objectives
        settings.vault_skills_folder = self._orig_skills
        settings.daily_notes_date_format = self._orig_date_format
        self._tmpdir.cleanup()
        self.engine.dispose()


class GetVaultPathTest(VaultWriterTestBase):
    def test_returns_path_when_vault_exists(self) -> None:
        path = get_vault_path()
        assert path is not None
        self.assertTrue(path.exists())

    def test_returns_none_when_vault_not_set(self) -> None:
        settings.vault_path = ""
        self.assertIsNone(get_vault_path())

    def test_returns_none_when_vault_does_not_exist(self) -> None:
        settings.vault_path = "/nonexistent/path/that/does/not/exist"
        self.assertIsNone(get_vault_path())


class GetObjectivesDirTest(VaultWriterTestBase):
    def test_creates_objectives_dir(self) -> None:
        obj_dir = get_objectives_dir()
        assert obj_dir is not None
        self.assertTrue(obj_dir.exists())
        self.assertEqual(obj_dir.name, OBJECTIVES_DIR)

    def test_returns_none_when_no_vault(self) -> None:
        settings.vault_path = ""
        self.assertIsNone(get_objectives_dir())


class SlugifyTest(unittest.TestCase):
    def test_lowercases_text(self) -> None:
        self.assertEqual(slugify("Hello World"), "hello-world")

    def test_replaces_spaces_with_hyphens(self) -> None:
        self.assertEqual(slugify("my  goal"), "my-goal")

    def test_replaces_underscores_with_hyphens(self) -> None:
        self.assertEqual(slugify("my_goal"), "my-goal")

    def test_strips_special_chars(self) -> None:
        self.assertEqual(slugify("goal! @#$%"), "goal")

    def test_collapses_multiple_hyphens(self) -> None:
        self.assertEqual(slugify("a---b"), "a-b")

    def test_strips_leading_trailing_hyphens(self) -> None:
        self.assertEqual(slugify("--test--"), "test")

    def test_empty_string(self) -> None:
        self.assertEqual(slugify(""), "")


class ParseGoalContentTest(unittest.TestCase):
    def test_parses_frontmatter_and_body(self) -> None:
        content = "---\ngoal_id: 1\ntitle: My Goal\njoidy_managed: true\n---\n# My Goal\n\nDescription here"
        parsed = _parse_goal_content(content)
        self.assertEqual(parsed["goal_id"], "1")
        self.assertEqual(parsed["title"], "My Goal")
        self.assertEqual(parsed["joidy_managed"], "true")
        self.assertEqual(parsed["content"], "Description here")

    def test_falls_back_to_heading_title(self) -> None:
        content = "---\n---\n# Heading Title\n\nBody text"
        parsed = _parse_goal_content(content)
        self.assertEqual(parsed["title"], "Heading Title")
        self.assertEqual(parsed["content"], "Body text")

    def test_no_frontmatter(self) -> None:
        content = "# Just a Title\n\nBody"
        parsed = _parse_goal_content(content)
        self.assertEqual(parsed["title"], "Just a Title")
        self.assertEqual(parsed["content"], "Body")

    def test_skips_blank_lines_and_empty_headers_before_title(self) -> None:
        """Files written while the goal had an empty title start the body with
        bare ``#`` lines; the real ``# Title`` heading sits several lines down."""
        content = "---\ngoal_id: 62\njoidy_managed: true\n---\n\n#\n#\n# Real Title\n\nBody text"
        parsed = _parse_goal_content(content)
        self.assertEqual(parsed["title"], "Real Title")
        self.assertEqual(parsed["content"], "Body text")

    def test_no_heading_keeps_empty_title_fallback(self) -> None:
        content = "---\ngoal_id: 63\n---\nFirst line\nSecond line"
        parsed = _parse_goal_content(content)
        self.assertEqual(parsed["title"], "")
        self.assertEqual(parsed["content"], "Second line")


class UpdateGoalFileTest(VaultWriterTestBase):
    def test_creates_new_goal_file(self) -> None:
        result = update_goal_file(1, "My Goal", "Description", {"temporality": "DAILY"})
        self.assertTrue(result)

        obj_dir = get_objectives_dir()
        assert obj_dir is not None
        files = list(obj_dir.glob("1_*.md"))
        self.assertEqual(len(files), 1)
        content = files[0].read_text(encoding="utf-8")
        self.assertIn("goal_id: 1", content)
        self.assertIn("joidy_managed: true", content)
        self.assertIn("# My Goal", content)
        self.assertIn("Description", content)

    def test_updates_existing_goal_file(self) -> None:
        update_goal_file(2, "Original Title", "Original", {"state": "ACTIVE"})
        update_goal_file(2, "Updated Title", "Updated content", {"state": "COMPLETED"})

        obj_dir = get_objectives_dir()
        assert obj_dir is not None
        files = list(obj_dir.glob("2_*.md"))
        self.assertEqual(len(files), 1)
        content = files[0].read_text(encoding="utf-8")
        self.assertIn("# Updated Title", content)
        self.assertIn("Updated content", content)
        self.assertIn("state: COMPLETED", content)

    def test_metadata_none_values_excluded(self) -> None:
        update_goal_file(3, "Goal", "Body", {"note_id": None, "tag_id": 5})
        obj_dir = get_objectives_dir()
        assert obj_dir is not None
        content = list(obj_dir.glob("3_*.md"))[0].read_text(encoding="utf-8")
        self.assertNotIn("note_id", content)
        self.assertIn("tag_id: 5", content)

    def test_returns_false_when_no_vault(self) -> None:
        settings.vault_path = ""
        result = update_goal_file(1, "Goal", "Body", {})
        self.assertFalse(result)

    def test_prefers_canonical_file_and_removes_stale_twin(self) -> None:
        """With duplicate ``{id}_.md``/``{id}_<slug>.md`` files, the update must
        write the canonical slugged file — not the empty-slug twin that sorts
        first — and the managed stale twin is removed so a later vault restore
        cannot shadow the good file."""
        obj_dir = get_objectives_dir()
        assert obj_dir is not None
        (obj_dir / "62_.md").write_text(
            "---\ngoal_id: 62\njoidy_managed: true\n---\n#\n#\n",
            encoding="utf-8",
        )
        (obj_dir / "62_real-goal.md").write_text(
            "---\ngoal_id: 62\njoidy_managed: true\n---\n# Real Goal\n\nOld body",
            encoding="utf-8",
        )

        filepath = update_goal_file(62, "Real Goal", "New body", {"state": "ACTIVE"})

        self.assertEqual(filepath, obj_dir / "62_real-goal.md")
        self.assertFalse((obj_dir / "62_.md").exists())
        assert filepath is not None
        content = filepath.read_text(encoding="utf-8")
        self.assertIn("# Real Goal", content)
        self.assertIn("New body", content)

    def test_keeps_user_owned_empty_slug_file(self) -> None:
        """A ``{id}_.md`` file without ``joidy_managed`` is user content —
        update writes the canonical file but must not delete it."""
        obj_dir = get_objectives_dir()
        assert obj_dir is not None
        (obj_dir / "63_.md").write_text("---\ngoal_id: 63\n---\n#\nUser owned", encoding="utf-8")
        (obj_dir / "63_real-goal.md").write_text(
            "---\ngoal_id: 63\njoidy_managed: true\n---\n# Real Goal\n\nOld body",
            encoding="utf-8",
        )

        update_goal_file(63, "Real Goal", "New body", {})

        self.assertTrue((obj_dir / "63_.md").exists())


class ReadGoalFileTest(VaultWriterTestBase):
    def test_reads_existing_goal_file(self) -> None:
        # Write a goal file directly with frontmatter title (the format
        # _parse_goal_content expects for title extraction).
        obj_dir = get_objectives_dir()
        assert obj_dir is not None
        filepath = obj_dir / "5_readable-goal.md"
        filepath.write_text(
            "---\ngoal_id: 5\ntitle: Readable Goal\nstate: ACTIVE\n---\n# Readable Goal\n\nContent here",
            encoding="utf-8",
        )
        parsed = read_goal_file(5)
        assert parsed is not None
        self.assertEqual(parsed["title"], "Readable Goal")
        self.assertEqual(parsed["content"], "Content here")
        self.assertEqual(parsed["state"], "ACTIVE")

    def test_reads_goal_file_with_heading_title(self) -> None:
        """When no frontmatter title, the H1 heading is used as fallback."""
        obj_dir = get_objectives_dir()
        assert obj_dir is not None
        filepath = obj_dir / "6_heading-title.md"
        filepath.write_text(
            "---\ngoal_id: 6\n---\n# Heading Title\n\nBody text",
            encoding="utf-8",
        )
        parsed = read_goal_file(6)
        assert parsed is not None
        self.assertEqual(parsed["title"], "Heading Title")
        self.assertEqual(parsed["content"], "Body text")

    def test_returns_none_when_goal_not_found(self) -> None:
        self.assertIsNone(read_goal_file(999))

    def test_returns_none_when_no_vault(self) -> None:
        settings.vault_path = ""
        self.assertIsNone(read_goal_file(1))


class DeleteGoalFileTest(VaultWriterTestBase):
    def test_deletes_existing_goal_file(self) -> None:
        update_goal_file(7, "Delete Me", "Content", {})
        self.assertTrue(delete_goal_file(7))

        obj_dir = get_objectives_dir()
        assert obj_dir is not None
        self.assertEqual(len(list(obj_dir.glob("7_*.md"))), 0)

    def test_returns_false_when_goal_not_found(self) -> None:
        self.assertFalse(delete_goal_file(999))

    def test_returns_false_when_no_vault(self) -> None:
        settings.vault_path = ""
        self.assertFalse(delete_goal_file(1))


class WriteObjectivesTest(VaultWriterTestBase):
    def test_writes_all_goals_to_vault(self) -> None:
        with self.Session() as db:
            db.add(Goal(id=1, title="First Goal", description="Desc 1"))
            db.add(Goal(id=2, title="Second Goal", description="Desc 2"))
            db.commit()

            result = write_objectives(db)
            self.assertTrue(result)

        obj_dir = get_objectives_dir()
        assert obj_dir is not None
        files = sorted(obj_dir.glob("*.md"))
        self.assertEqual(len(files), 2)
        content1 = files[0].read_text(encoding="utf-8")
        self.assertIn("goal_id: 1", content1)
        self.assertIn("# First Goal", content1)

    def test_returns_false_when_no_vault(self) -> None:
        settings.vault_path = ""
        with self.Session() as db:
            self.assertFalse(write_objectives(db))

    def test_batch_is_bounded(self) -> None:
        """#2275 — the write pass hydrates and writes at most
        ``_VAULT_WRITE_BATCH_LIMIT`` goals per call."""
        with self.Session() as db:
            for i in range(5):
                db.add(Goal(title=f"Goal {i}", description="d"))
            db.commit()

            with patch("services.joidy_vault_writer._VAULT_WRITE_BATCH_LIMIT", 2):
                result = write_objectives(db)
            self.assertTrue(result)

        obj_dir = get_objectives_dir()
        assert obj_dir is not None
        self.assertEqual(len(list(obj_dir.glob("*.md"))), 2)

    def test_persists_source_path_via_commit(self) -> None:
        """#1597 — write_objectives assigns ``source_path`` in-memory inside
        ``write_goal_file``; only its trailing ``db.commit()`` (#1583)
        persists the update. Verify through a second session so pending,
        never-committed state on the caller's session cannot satisfy the
        check — the test fails if that commit is removed."""
        with self.Session() as db:
            db.add(Goal(id=1, title="First Goal", description="Desc 1"))
            db.commit()
            self.assertTrue(write_objectives(db))

        with self.Session() as verify:
            goal = verify.get(Goal, 1)
            assert goal is not None
            self.assertEqual(goal.source_path, "Objetivos/1_first-goal.md")


class WriteDailyTest(VaultWriterTestBase):
    def test_writes_daily_journal(self) -> None:
        target = date(2025, 6, 15)
        with self.Session() as db:
            db.add(UserStats(id=1, total_xp=500, current_streak=7))
            db.commit()
            result = write_daily(db, target_date=target)
            self.assertTrue(result)

        daily_path = Path(settings.vault_path) / "Diario" / "2025-06-15.md"
        self.assertTrue(daily_path.exists())
        content = daily_path.read_text(encoding="utf-8")
        self.assertIn(GENERATED_HEADER, content)
        self.assertIn("date: 2025-06-15", content)
        self.assertIn("Daily Journal", content)
        self.assertIn("XP ganado: **0**", content)
        self.assertIn("Racha: **7 días**", content)

    def test_daily_includes_streak_xp(self) -> None:
        target = date(2025, 6, 15)
        with self.Session() as db:
            db.add(UserStats(id=1, total_xp=100, current_streak=3))
            db.add(StreakRecord(activity_date=target, xp_earned=25))
            db.commit()
            write_daily(db, target_date=target)

        content = (Path(settings.vault_path) / "Diario" / "2025-06-15.md").read_text("utf-8")
        self.assertIn("xp_earned: 25", content)
        self.assertIn("XP ganado: **25**", content)

    def test_returns_false_when_no_vault(self) -> None:
        settings.vault_path = ""
        with self.Session() as db:
            self.assertFalse(write_daily(db))

    def test_member_daily_note_is_tenant_scoped(self) -> None:
        """#2595: write_daily(user_id=2) must write inside ``.users/2`` and
        must not render the bootstrap user's DailySession or notes —
        the session lookup is user-scoped and the note listing was already
        filtered on ``Note.user_id``."""
        target = date(2025, 6, 15)
        member_root = Path(settings.vault_path) / ".users" / "2"
        member_root.mkdir(parents=True)
        with self.Session() as db:
            db.add(Goal(id=1, title="Owner Goal", state="ACTIVE"))
            db.add(
                DailySession(
                    user_id=1,
                    day=target,
                    startup_status=STARTUP_COMPLETED,
                    closed_at=datetime(2025, 6, 15, 18, tzinfo=UTC),
                    close_mode=CLOSE_MODE_MANUAL,
                    retro_line="owner only retro",
                    plan_json={"primary_goal_id": 1},
                )
            )
            db.add(MoodEntry(user_id=1, score=5, entry_date=target))
            db.add(Note(user_id=1, title="Owner note", created_at=datetime(2025, 6, 15, 10)))
            db.add(Note(user_id=2, title="Member note", created_at=datetime(2025, 6, 15, 11)))
            db.commit()
            self.assertTrue(write_daily(db, target_date=target, user_id=2))

        self.assertFalse((Path(settings.vault_path) / "Diario" / "2025-06-15.md").exists())
        content = (member_root / "Diario" / "2025-06-15.md").read_text(encoding="utf-8")
        # The owner's session is invisible to the member: no plan, no retro,
        # no mood — the note reports an unstarted day.
        self.assertIn("startup: open", content)
        self.assertIn("Startup aún no iniciado.", content)
        self.assertNotIn("owner only retro", content)
        self.assertNotIn("Owner Goal", content)
        self.assertNotIn("Ánimo: **5/5**", content)
        # The created-today listing stays inside the member's tenancy.
        self.assertIn("Member note", content)
        self.assertNotIn("Owner note", content)

    def test_bootstrap_daily_note_still_reads_own_session(self) -> None:
        """#2595: the user_id filter must not break legacy user 1 — the
        bootstrap session and notes still render exactly as before."""
        target = date(2025, 6, 15)
        with self.Session() as db:
            db.add(
                DailySession(
                    user_id=1,
                    day=target,
                    startup_status=STARTUP_COMPLETED,
                    retro_line="bootstrap retro",
                    plan_json={},
                )
            )
            db.add(Note(user_id=1, title="Bootstrap note", created_at=datetime(2025, 6, 15, 10)))
            db.commit()
            self.assertTrue(write_daily(db, target_date=target))

        content = (Path(settings.vault_path) / "Diario" / "2025-06-15.md").read_text(encoding="utf-8")
        self.assertIn("startup: completed", content)
        self.assertIn("Bootstrap note", content)


class ValidateManagedFolderTest(unittest.TestCase):
    """#2481 — invalid persisted values still resolve to the safe default,
    but the fallback must now be loud so a hand-edited .env is diagnosable."""

    def test_valid_value_passes_through(self) -> None:
        self.assertEqual(validate_managed_folder("Areas/Diario", "Diario"), "Areas/Diario")

    def test_blank_falls_back_without_warning(self) -> None:
        with self.assertNoLogs("services.joidy_vault_writer", level="WARNING"):
            self.assertEqual(validate_managed_folder("", "Diario"), "Diario")
            self.assertEqual(validate_managed_folder(None, "Diario"), "Diario")

    def test_invalid_falls_back_with_warning(self) -> None:
        for bad in ("/etc", "~/vault", "C:/vault", "../escape", "a//b", ".hidden", "bad:name"):
            with self.subTest(bad=bad):
                with self.assertLogs("services.joidy_vault_writer", level="WARNING") as logs:
                    self.assertEqual(validate_managed_folder(bad, "Diario"), "Diario")
                self.assertTrue(any("Invalid managed vault folder" in line for line in logs.output))


class DailyNoteDateFormatTest(VaultWriterTestBase):
    """#2482 — ``daily_notes_date_format`` drives the daily filename and H1
    through a fixed preset→pattern map; frontmatter ``date:`` stays ISO."""

    def _write(self, target: date = date(2025, 6, 15)) -> None:
        with self.Session() as db:
            self.assertTrue(write_daily(db, target_date=target))

    def test_default_preset_keeps_iso_filename_and_long_title(self) -> None:
        self._write()
        path = Path(settings.vault_path) / "Diario" / "2025-06-15.md"
        self.assertTrue(path.exists())
        content = path.read_text(encoding="utf-8")
        self.assertIn("# Daily Journal — June 15, 2025", content)
        self.assertIn("date: 2025-06-15", content)

    def test_dd_mm_yyyy_preset(self) -> None:
        settings.daily_notes_date_format = "DD-MM-YYYY"
        self._write()
        path = Path(settings.vault_path) / "Diario" / "15-06-2025.md"
        self.assertTrue(path.exists())
        content = path.read_text(encoding="utf-8")
        self.assertIn("# Daily Journal — 15-06-2025", content)
        self.assertIn("date: 2025-06-15", content)

    def test_mm_dd_yyyy_preset(self) -> None:
        settings.daily_notes_date_format = "MM-DD-YYYY"
        self._write()
        self.assertTrue((Path(settings.vault_path) / "Diario" / "06-15-2025.md").exists())

    def test_dd_slash_mm_yyyy_preset_keeps_filename_safe(self) -> None:
        """``DD/MM/YYYY`` renders slashes only inside the H1 — the filename
        stays filesystem-safe."""
        settings.daily_notes_date_format = "DD/MM/YYYY"
        self._write()
        daily = Path(settings.vault_path) / "Diario"
        path = daily / "15-06-2025.md"
        self.assertTrue(path.exists())
        # No nested date directories may be created by the preset.
        self.assertFalse((daily / "15").exists())
        content = path.read_text(encoding="utf-8")
        self.assertIn("# Daily Journal — 15/06/2025", content)

    def test_yyyymmdd_preset(self) -> None:
        settings.daily_notes_date_format = "YYYYMMDD"
        self._write()
        path = Path(settings.vault_path) / "Diario" / "20250615.md"
        self.assertTrue(path.exists())
        self.assertIn("# Daily Journal — 20250615", path.read_text(encoding="utf-8"))

    def test_invalid_preset_falls_back_with_warning(self) -> None:
        settings.daily_notes_date_format = "%Y%m%d;%evil%"
        with self.assertLogs("services.joidy_vault_writer", level="WARNING") as logs:
            filename_pattern, _ = daily_note_date_patterns()
        self.assertEqual(filename_pattern, "%Y-%m-%d")
        self.assertTrue(any("Invalid daily_notes_date_format" in line for line in logs.output))
        self._write()
        self.assertTrue((Path(settings.vault_path) / "Diario" / "2025-06-15.md").exists())


class WriteSkillsTest(VaultWriterTestBase):
    def test_writes_skills_file(self) -> None:
        with self.Session() as db:
            tag = Tag(name="python")
            db.add(tag)
            db.flush()
            db.add(Skill(tag_id=tag.id, note_count=5, level="journeyman"))
            db.commit()

            result = write_skills(db)
            self.assertTrue(result)

        skills_path = Path(settings.vault_path) / "Habilidades" / "skills.md"
        self.assertTrue(skills_path.exists())
        content = skills_path.read_text(encoding="utf-8")
        self.assertIn(GENERATED_HEADER, content)
        self.assertIn("Árbol de Habilidades", content)
        self.assertIn("python", content)

    def test_writes_empty_skills_message(self) -> None:
        with self.Session() as db:
            write_skills(db)

        content = (Path(settings.vault_path) / "Habilidades" / "skills.md").read_text("utf-8")
        self.assertIn("Sin habilidades aún", content)

    def test_returns_false_when_no_vault(self) -> None:
        settings.vault_path = ""
        with self.Session() as db:
            self.assertFalse(write_skills(db))

    def test_batch_is_bounded(self) -> None:
        """#2275 — the skills tree renders at most ``_VAULT_WRITE_BATCH_LIMIT``
        skills per call."""
        with self.Session() as db:
            for i in range(3):
                tag = Tag(name=f"skill-{i}")
                db.add(tag)
                db.flush()
                db.add(Skill(tag_id=tag.id, note_count=10 - i, level="journeyman"))
            db.commit()

            with patch("services.joidy_vault_writer._VAULT_WRITE_BATCH_LIMIT", 1):
                result = write_skills(db)
            self.assertTrue(result)

        content = (Path(settings.vault_path) / "Habilidades" / "skills.md").read_text("utf-8")
        self.assertIn("skill-0", content)
        self.assertNotIn("skill-1", content)

    def test_only_referenced_tags_are_loaded(self) -> None:
        """#2275 — unrelated tags must not appear in the rendered tree."""
        with self.Session() as db:
            used = Tag(name="used-tag")
            unused = Tag(name="unused-tag")
            db.add_all([used, unused])
            db.flush()
            db.add(Skill(tag_id=used.id, note_count=5, level="journeyman"))
            db.commit()

            self.assertTrue(write_skills(db))

        content = (Path(settings.vault_path) / "Habilidades" / "skills.md").read_text("utf-8")
        self.assertIn("used-tag", content)
        self.assertNotIn("unused-tag", content)


class RestoreGoalsFromVaultTest(VaultWriterTestBase):
    def test_restores_missing_goals(self) -> None:
        # Write a joidy_managed goal file directly with frontmatter title
        # (the format restore_goals_from_vault expects).
        obj_dir = get_objectives_dir()
        assert obj_dir is not None
        (obj_dir / "10_restored-goal.md").write_text(
            "---\n"
            "goal_id: 10\n"
            "joidy_managed: true\n"
            "title: Restored Goal\n"
            "temporality: WEEKLY\n"
            "measurement_type: COUNT\n"
            "target_value: 5.0\n"
            "current_value: 2.0\n"
            "state: ACTIVE\n"
            "fail_config: STATIC\n"
            "fail_emoji: \U0001f534\n"
            "color: #c8a96e\n"
            "theme: solid\n"
            "---\n"
            "# Restored Goal\n\nDescription",
            encoding="utf-8",
        )

        with self.Session() as db:
            result = restore_goals_from_vault(db)
            self.assertEqual(result["status"], "ok")
            self.assertEqual(result["restored"], 1)
            self.assertEqual(result["skipped"], 0)

            goal = db.query(Goal).filter(Goal.id == 10).first()
            assert goal is not None
            self.assertEqual(goal.title, "Restored Goal")
            self.assertEqual(goal.description, "Description")

    def test_skips_existing_goals(self) -> None:
        obj_dir = get_objectives_dir()
        assert obj_dir is not None
        (obj_dir / "11_existing-goal.md").write_text(
            "---\ngoal_id: 11\njoidy_managed: true\ntitle: Vault Goal\n---\n# Vault Goal\n\nDesc",
            encoding="utf-8",
        )

        with self.Session() as db:
            db.add(Goal(id=11, title="Already in DB", description="DB desc"))
            db.commit()
            result = restore_goals_from_vault(db)
            self.assertEqual(result["restored"], 0)
            self.assertEqual(result["skipped"], 1)

            goal = db.query(Goal).filter(Goal.id == 11).first()
            assert goal is not None
            self.assertEqual(goal.title, "Already in DB")

    def test_ignores_unmanaged_files(self) -> None:
        obj_dir = get_objectives_dir()
        assert obj_dir is not None
        (obj_dir / "manual_note.md").write_text("---\n---\n# Manual Note\n\nNot joidy managed", encoding="utf-8")

        with self.Session() as db:
            result = restore_goals_from_vault(db)
            self.assertEqual(result["restored"], 0)

    def test_returns_no_vault_when_path_unset(self) -> None:
        settings.vault_path = ""
        with self.Session() as db:
            result = restore_goals_from_vault(db)
            self.assertEqual(result["status"], "no_vault")

    def test_unreadable_file_does_not_abort_restore(self) -> None:
        """#2351 — a single non-UTF-8 .md in Objetivos/ is counted in
        ``failed`` and must not abort the restore. It sorts first so the
        good file only restores if iteration survives the failure."""
        obj_dir = get_objectives_dir()
        assert obj_dir is not None
        (obj_dir / "00_corrupt.md").write_bytes(b"\xff\xfe\x00 not utf-8 \x80\x81")
        (obj_dir / "12_surviving-goal.md").write_text(
            "---\ngoal_id: 12\njoidy_managed: true\ntitle: Surviving Goal\n---\n# Surviving Goal\n\nDesc",
            encoding="utf-8",
        )

        with self.Session() as db:
            result = restore_goals_from_vault(db)
            self.assertEqual(result["status"], "ok")
            self.assertEqual(result["restored"], 1)
            self.assertEqual(result["failed"], 1)

            goal = db.query(Goal).filter(Goal.id == 12).first()
            assert goal is not None
            self.assertEqual(goal.title, "Surviving Goal")

    def test_dedupes_empty_slug_twin(self) -> None:
        """A goal synced while its title was empty left a corrupt ``62_.md``
        twin next to the canonical ``62_real-goal.md``. The twin sorts first
        alphabetically, so restore must pick the best candidate per goal_id —
        not the first file — or the goal comes back with an empty title."""
        obj_dir = get_objectives_dir()
        assert obj_dir is not None
        (obj_dir / "62_.md").write_text(
            "---\ngoal_id: 62\njoidy_managed: true\nstate: ACTIVE\n---\n#\n#\n",
            encoding="utf-8",
        )
        (obj_dir / "62_real-goal.md").write_text(
            "---\ngoal_id: 62\njoidy_managed: true\nnote_id: 7\nstate: COMPLETED\n---\n# Real Goal\n\nDesc",
            encoding="utf-8",
        )

        with self.Session() as db:
            result = restore_goals_from_vault(db)
            self.assertEqual(result["restored"], 1)
            self.assertEqual(result["skipped"], 0)

            goal = db.query(Goal).filter(Goal.id == 62).first()
            assert goal is not None
            self.assertEqual(goal.title, "Real Goal")
            self.assertEqual(goal.description, "Desc")
            self.assertEqual(goal.state, "COMPLETED")

    def test_twin_only_restores_empty_title_fallback(self) -> None:
        """When only the corrupt twin exists there is no better candidate —
        the goal still restores with the historical empty-title behavior."""
        obj_dir = get_objectives_dir()
        assert obj_dir is not None
        (obj_dir / "64_.md").write_text(
            "---\ngoal_id: 64\njoidy_managed: true\nstate: ACTIVE\n---\n#\n#\n",
            encoding="utf-8",
        )

        with self.Session() as db:
            result = restore_goals_from_vault(db)
            self.assertEqual(result["restored"], 1)

            goal = db.query(Goal).filter(Goal.id == 64).first()
            assert goal is not None
            self.assertEqual(goal.title, "")


class GoalFileAtomicWriteTest(VaultWriterTestBase):
    """#2351 — goal files go through ``_atomic_write_text``: a mid-write
    crash leaves either the old or the new complete file, never a torn
    ``joidy_managed`` file that a later restore would read as corrupted."""

    def test_update_goal_file_keeps_old_file_when_write_fails(self) -> None:
        update_goal_file(30, "Atomic", "v1 body", {})
        obj_dir = get_objectives_dir()
        assert obj_dir is not None
        filepath = obj_dir / "30_atomic.md"
        before = filepath.read_text(encoding="utf-8")

        with (
            patch("services.joidy_vault_writer.os.replace", side_effect=OSError("simulated crash")),
            self.assertRaises(OSError),
        ):
            update_goal_file(30, "Atomic", "v2 body", {})

        self.assertEqual(filepath.read_text(encoding="utf-8"), before)
        self.assertEqual([p for p in obj_dir.iterdir() if ".tmp" in p.name], [])

    def test_write_goal_file_keeps_old_file_when_write_fails(self) -> None:
        obj_dir = get_objectives_dir()
        assert obj_dir is not None
        with self.Session() as db:
            db.add(Goal(id=31, title="Atomic", description="v1 body"))
            db.commit()
            goal = db.get(Goal, 31)
            assert goal is not None
            filepath = write_goal_file(db, goal, obj_dir)
            assert filepath is not None
            before = filepath.read_text(encoding="utf-8")

            goal.description = "v2 body"
            with (
                patch("services.joidy_vault_writer.os.replace", side_effect=OSError("simulated crash")),
                self.assertRaises(OSError),
            ):
                write_goal_file(db, goal, obj_dir)

            self.assertEqual(filepath.read_text(encoding="utf-8"), before)
            self.assertEqual([p for p in obj_dir.iterdir() if ".tmp" in p.name], [])


class FilePathHandlingTest(VaultWriterTestBase):
    def test_goal_file_uses_slugified_filename(self) -> None:
        update_goal_file(20, "My Complex Goal Title!", "Content", {})
        obj_dir = get_objectives_dir()
        assert obj_dir is not None
        files = list(obj_dir.glob("20_*.md"))
        self.assertEqual(len(files), 1)
        self.assertIn("my-complex-goal-title", files[0].name)

    def test_daily_dir_created_on_daily_write(self) -> None:
        with self.Session() as db:
            write_daily(db, target_date=date(2025, 1, 1))
        daily_dir = Path(settings.vault_path) / "Diario"
        self.assertTrue(daily_dir.exists())

    def test_skills_dir_created_on_skills_write(self) -> None:
        with self.Session() as db:
            write_skills(db)
        skills_dir = Path(settings.vault_path) / "Habilidades"
        self.assertTrue(skills_dir.exists())


class GeneratedNoteSafetyTest(VaultWriterTestBase):
    def test_preserves_user_text_outside_managed_sections(self) -> None:
        target = date(2025, 6, 15)
        with self.Session() as db:
            write_daily(db, target_date=target)
        path = Path(settings.vault_path) / "Diario" / "2025-06-15.md"
        content = path.read_text(encoding="utf-8")
        path.write_text(content + "\nMi texto personal\n", encoding="utf-8")
        with self.Session() as db:
            write_daily(db, target_date=target)
        self.assertIn("Mi texto personal", path.read_text(encoding="utf-8"))

    def test_never_overwrites_user_note_collision(self) -> None:
        target = date(2025, 6, 15)
        daily = Path(settings.vault_path) / "Diario"
        daily.mkdir(parents=True)
        path = daily / "2025-06-15.md"
        path.write_text("# My own note\n", encoding="utf-8")
        with self.Session() as db:
            self.assertFalse(write_daily(db, target_date=target))
        self.assertEqual(path.read_text(encoding="utf-8"), "# My own note\n")


class FrontmatterEscapingTest(unittest.TestCase):
    def test_newlines_collapse_to_single_line(self) -> None:
        self.assertEqual(_frontmatter_scalar("one\nclosed: forged\rtwo"), "one closed: forged two")


class EventDrivenDailyTest(VaultWriterTestBase):
    def test_daily_contains_plan_progress_result_and_frontmatter(self) -> None:
        target = date(2025, 6, 15)
        with self.Session() as db:
            primary = Goal(id=1, title="Primary Goal", state="ACTIVE")
            secondary = Goal(id=2, title="Secondary Goal", state="ACTIVE", is_completed=True)
            task = CalendarTask(id=3, title="Deep work", date=target, start_time=time(9, 0), end_time=time(10, 0))
            db.add_all([primary, secondary, task])
            db.add(MoodEntry(user_id=1, score=4, entry_date=target))
            db.add(
                DailySession(
                    user_id=1,
                    day=target,
                    startup_status=STARTUP_COMPLETED,
                    startup_completed_at=datetime(2025, 6, 15, 8, tzinfo=UTC),
                    closed_at=datetime(2025, 6, 15, 18, tzinfo=UTC),
                    close_mode=CLOSE_MODE_MANUAL,
                    retro_line="Good day",
                    plan_json={"primary_goal_id": 1, "secondary_goal_ids": [2], "light_task_ids": [3]},
                )
            )
            db.add(
                XPEvent(
                    event_type="pomodoro_completed",
                    xp=15,
                    metadata_json='{"duration_minutes": 25}',
                    created_at=datetime(2025, 6, 15, 12, tzinfo=UTC),
                )
            )
            db.commit()
            self.assertTrue(write_daily(db, target_date=target))

        content = (Path(settings.vault_path) / "Diario" / "2025-06-15.md").read_text(encoding="utf-8")
        self.assertIn("startup: completed", content)
        self.assertIn("closed: manual", content)
        self.assertIn("primary_goal: 1", content)
        self.assertIn("Primary Goal", content)
        self.assertIn("Secondary Goal", content)
        self.assertIn("Deep work", content)
        self.assertIn("Ánimo: **4/5**", content)
        self.assertIn("Pomodoros completados: **1**", content)
        self.assertIn("Minutos de foco: **25**", content)
        self.assertIn("Retrospectiva: Good day", content)

    def test_pomodoro_progress_respects_logical_day_cutoff(self) -> None:
        """Pomodoro counting is filtered in SQL by the cutoff-aware logical
        day bounds (#2016): a pomodoro at 02:00 the next morning still belongs
        to the previous logical day (default cutoff 04:00), one at 05:00
        already belongs to the next."""
        target = date(2025, 6, 15)
        with self.Session() as db:
            db.add_all(
                [
                    XPEvent(
                        event_type="pomodoro_completed",
                        xp=15,
                        metadata_json='{"duration_minutes": 25}',
                        created_at=datetime(2025, 6, 15, 12, tzinfo=UTC),
                    ),
                    # 02:00 on the 16th — before the 04:00 cutoff, still the 15th.
                    XPEvent(
                        event_type="pomodoro_completed",
                        xp=15,
                        metadata_json='{"duration_minutes": 30}',
                        created_at=datetime(2025, 6, 16, 2, tzinfo=UTC),
                    ),
                    # 05:00 on the 16th — past the cutoff, belongs to the 16th.
                    XPEvent(
                        event_type="pomodoro_completed",
                        xp=15,
                        metadata_json='{"duration_minutes": 50}',
                        created_at=datetime(2025, 6, 16, 5, tzinfo=UTC),
                    ),
                ]
            )
            db.commit()
            self.assertTrue(write_daily(db, target_date=target))

        content = (Path(settings.vault_path) / "Diario" / "2025-06-15.md").read_text(encoding="utf-8")
        self.assertIn("Pomodoros completados: **2**", content)
        self.assertIn("Minutos de foco: **55**", content)

    def test_daily_renders_checkin_energy(self) -> None:
        """The check-in step's energy (plan_json.checkin, #1809) lands in the
        Estado section (#1814); absent or out-of-range values stay unlogged."""
        target = date(2025, 6, 15)
        with self.Session() as db:
            db.add(
                DailySession(
                    user_id=1,
                    day=target,
                    startup_status=STARTUP_COMPLETED,
                    plan_json={"primary_goal_id": 1, "checkin": {"energy": 3}},
                )
            )
            db.commit()
            self.assertTrue(write_daily(db, target_date=target))
        content = (Path(settings.vault_path) / "Diario" / "2025-06-15.md").read_text(encoding="utf-8")
        self.assertIn("Energía: **3/5**", content)

    def test_daily_energy_defaults_to_unlogged(self) -> None:
        target = date(2025, 6, 15)
        for bad_checkin in (None, {"energy": 9}, {"energy": "high"}):
            with self.Session() as db:
                db.add(
                    DailySession(
                        user_id=1,
                        day=target,
                        startup_status=STARTUP_COMPLETED,
                        plan_json={"checkin": bad_checkin} if bad_checkin is not None else {},
                    )
                )
                db.commit()
                self.assertTrue(write_daily(db, target_date=target))
            content = (Path(settings.vault_path) / "Diario" / "2025-06-15.md").read_text(encoding="utf-8")
            self.assertIn("Energía: **sin registrar**", content, bad_checkin)
            with self.Session() as db:
                db.query(DailySession).delete()
                db.commit()

    def test_rewrite_is_idempotent_and_leaves_no_temp_files(self) -> None:
        target = date(2025, 6, 15)
        with self.Session() as db:
            write_daily(db, target_date=target)
            path = Path(settings.vault_path) / "Diario" / "2025-06-15.md"
            first = path.read_text(encoding="utf-8")
            write_daily(db, target_date=target)
            self.assertEqual(first, path.read_text(encoding="utf-8"))
        self.assertEqual(list((Path(settings.vault_path) / "Diario").glob("*.tmp")), [])

    def test_frontmatter_newlines_are_escaped(self) -> None:
        target = date(2025, 6, 15)
        with self.Session() as db:
            db.add(Goal(id=1, title="Primary Goal", state="ACTIVE"))
            db.add(
                DailySession(
                    user_id=1,
                    day=target,
                    startup_status=STARTUP_COMPLETED,
                    retro_line="line one\nclosed: forged",
                    plan_json={"primary_goal_id": 1, "secondary_goal_ids": [], "light_task_ids": []},
                )
            )
            db.commit()
            write_daily(db, target_date=target)
        content = (Path(settings.vault_path) / "Diario" / "2025-06-15.md").read_text(encoding="utf-8")
        frontmatter = content.split("---", 2)[1]
        self.assertNotIn("closed: forged", frontmatter)


if __name__ == "__main__":
    unittest.main()
