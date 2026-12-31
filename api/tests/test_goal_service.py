"""Unit tests for goal_service — goal parsing, sync, failure handling, streaks."""

import sys
import types
import unittest
import unittest.mock
from datetime import UTC, datetime, timedelta

from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

# Stub sqlite_vec before importing any app modules
if "sqlite_vec" not in sys.modules:
    _stub = types.ModuleType("sqlite_vec")
    _stub.__dict__["load"] = lambda _conn: None
    sys.modules["sqlite_vec"] = _stub

from database import Base
from models.goal import (
    Goal,
    GoalFailConfig,
    GoalMeasurement,
    GoalState,
    GoalTemporality,
)
from models.note import Note
from services.goal_service import (
    get_goal_streak,
    parse_goals_from_content,
    resolve_pending_removal,
    sync_goals_from_note,
)


class GoalServiceTestBase(unittest.TestCase):
    def setUp(self) -> None:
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
        self.engine.dispose()


class TestParseGoalsFromContent(unittest.TestCase):
    def test_parses_simple_goal(self) -> None:
        content = "# Objetivo: Leer 5 páginas @diario"
        goals = parse_goals_from_content(content)
        self.assertEqual(len(goals), 1)
        self.assertEqual(goals[0]["title"], "Leer 5 páginas")
        self.assertEqual(goals[0]["temporality"], GoalTemporality.DAILY)
        self.assertAlmostEqual(goals[0]["target_value"], 5.0)
        self.assertEqual(goals[0]["measurement_type"], GoalMeasurement.COUNT)

    def test_parses_weekly_with_fail_config(self) -> None:
        content = "# Objetivo: Escribir 3 artículos @semanal %rollover"
        goals = parse_goals_from_content(content)
        self.assertEqual(len(goals), 1)
        self.assertEqual(goals[0]["temporality"], GoalTemporality.WEEKLY)
        self.assertEqual(goals[0]["fail_config"], GoalFailConfig.ROLLOVER)

    def test_parses_boolean_goal(self) -> None:
        content = "# Objetivo: Meditar @diario"
        goals = parse_goals_from_content(content)
        self.assertEqual(len(goals), 1)
        self.assertAlmostEqual(goals[0]["target_value"], 1.0)
        self.assertEqual(goals[0]["measurement_type"], GoalMeasurement.BOOLEAN)

    def test_parses_multiple_goals(self) -> None:
        content = """
# Objetivo: Correr 5 km @diario
# Objetivo: Leer 2 libros @mensual
Some other text here
# Objetivo: Aprender guitarra @semanal
        """
        goals = parse_goals_from_content(content)
        self.assertEqual(len(goals), 3)

    def test_no_goals_in_content(self) -> None:
        content = "Just a regular note without goals."
        goals = parse_goals_from_content(content)
        self.assertEqual(len(goals), 0)

    def test_default_temporality(self) -> None:
        content = "# Objetivo: Hacer ejercicio"
        goals = parse_goals_from_content(content)
        self.assertEqual(len(goals), 1)
        self.assertEqual(goals[0]["temporality"], GoalTemporality.ONEOFF)

    def test_edge_cases_and_adversarial_redos(self) -> None:
        import time

        # Case-insensitive prefix, extra spaces, fail-mode without period, empty title
        content = "\n".join(
            [
                "#   objetivo:   Escribir 4 páginas   %snowball",
                "#Objetivo:   ",
                "- # Objetivo: 2 sesiones @semanal %rollover",
            ]
        )
        goals = parse_goals_from_content(content)
        self.assertEqual(len(goals), 3)
        self.assertEqual(goals[0]["title"], "Escribir 4 páginas")
        self.assertEqual(goals[0]["fail_config"], GoalFailConfig.SNOWBALL)
        self.assertFalse(goals[0]["has_explicit_temporality"])
        self.assertEqual(goals[1]["title"], "Unnamed Goal")
        self.assertEqual(goals[2]["title"], "2 sesiones")
        self.assertEqual(goals[2]["temporality"], GoalTemporality.WEEKLY)
        self.assertEqual(goals[2]["fail_config"], GoalFailConfig.ROLLOVER)

        # Adversarial ReDoS payload that triggered polynomial backtracking on the old regex
        adversarial = "#objetivo:" + " " * 100_000 + "!"
        t0 = time.perf_counter()
        parsed = parse_goals_from_content(adversarial)
        elapsed = time.perf_counter() - t0
        self.assertLess(elapsed, 0.5, f"Goal parser took too long ({elapsed:.3f}s)")
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]["title"], "!")

        # Trailing hard-break spaces preserve exact legacy title matching
        hard_break = parse_goals_from_content("# Objetivo: Meditar @diario  ")
        self.assertEqual(hard_break[0]["title"], "Meditar @diario")
        self.assertFalse(hard_break[0]["has_explicit_temporality"])


class TestSyncGoalsFromNote(GoalServiceTestBase):
    def test_creates_goals_from_note_content(self) -> None:
        with self.Session() as db:
            note = Note(title="Goals", content="# Objetivo: Test 3 items @diario", source="joidy")
            db.add(note)
            db.flush()

            sync_goals_from_note(db, note.id, note.content)
            db.commit()

            goals = db.query(Goal).filter(Goal.note_id == note.id).all()
            self.assertEqual(len(goals), 1)
            self.assertEqual(goals[0].title, "Test 3 items")

    def test_marks_removed_goals_as_pending(self) -> None:
        with self.Session() as db:
            note = Note(title="Goals", content="", source="joidy")
            db.add(note)
            db.flush()

            goal = Goal(
                title="Old Goal",
                note_id=note.id,
                state=GoalState.ACTIVE,
                temporality=GoalTemporality.DAILY,
            )
            db.add(goal)
            db.flush()

            # Sync with content that doesn't contain the goal
            sync_goals_from_note(db, note.id, "No goals here")
            db.commit()

            db.refresh(goal)
            self.assertTrue(goal.pending_removal)

    def test_updates_existing_goal(self) -> None:
        with self.Session() as db:
            note = Note(title="G", content="", source="joidy")
            db.add(note)
            db.flush()

            goal = Goal(
                title="Leer 5 páginas",
                note_id=note.id,
                state=GoalState.ACTIVE,
                temporality=GoalTemporality.DAILY,
                target_value=5.0,
            )
            db.add(goal)
            db.flush()

            new_content = "# Objetivo: Leer 5 páginas @semanal"
            sync_goals_from_note(db, note.id, new_content)
            db.commit()

            db.refresh(goal)
            self.assertEqual(goal.temporality, GoalTemporality.WEEKLY)

    def test_goal_file_frontmatter_skips_sync(self) -> None:
        # joidy-managed goal files carry the `# Objetivo:` template inside
        # their own content (create_goal seeds the linked note with it and
        # write_goal_file copies it into Objetivos/). The note a goal file
        # indexes is not the note the goal is linked to, so syncing used to
        # spawn a ghost goal with all-defaults on every vault (re)import or
        # file move.
        content = (
            "---\ngoal_id: 42\njoidy_managed: true\ntemporality: ONEOFF\n---\n"
            "\n# Some goal\n\n# Objetivo: Some goal\n\nEscribe aquí tus estrategias.\n"
        )
        with self.Session() as db:
            note = Note(
                title="42 Some Goal", content=content, source="obsidian", source_path="/vault/Objetivos/42_some-goal.md"
            )
            db.add(note)
            db.flush()

            sync_goals_from_note(db, note.id, content)
            db.commit()

            self.assertEqual(db.query(Goal).count(), 0)

    def test_unmanaged_note_with_frontmatter_still_syncs(self) -> None:
        # The guard keys on `joidy_managed: true` only — ordinary vault notes
        # with unrelated frontmatter must keep syncing goals.
        content = "---\ntags: [lectura]\n---\n\n# Objetivo: Leer 5 páginas @diario"
        with self.Session() as db:
            note = Note(title="Reading", content=content, source="obsidian")
            db.add(note)
            db.flush()

            sync_goals_from_note(db, note.id, content)
            db.commit()

            goals = db.query(Goal).filter(Goal.note_id == note.id).all()
            self.assertEqual(len(goals), 1)
            self.assertEqual(goals[0].title, "Leer 5 páginas")


class TestResolveRemoval(GoalServiceTestBase):
    def _create_pending_goal(self, db):
        goal = Goal(
            title="Pending",
            state=GoalState.ACTIVE,
            temporality=GoalTemporality.DAILY,
            pending_removal=True,
        )
        db.add(goal)
        db.flush()
        return goal

    def test_delete_action(self) -> None:
        with self.Session() as db:
            goal = self._create_pending_goal(db)
            goal_id = goal.id
            result = resolve_pending_removal(db, goal_id, "delete")
            db.commit()
            self.assertIsNone(result)
            self.assertIsNone(db.query(Goal).filter(Goal.id == goal_id).first())

    def test_cancel_action(self) -> None:
        with self.Session() as db:
            goal = self._create_pending_goal(db)
            result = resolve_pending_removal(db, goal.id, "cancel")
            assert result is not None
            db.commit()
            self.assertEqual(result.state, GoalState.CANCELLED)
            self.assertFalse(result.pending_removal)

    def test_manual_action_unlinks_note(self) -> None:
        with self.Session() as db:
            note = Note(title="N", content="", source="joidy")
            db.add(note)
            db.flush()

            goal = Goal(
                title="Manual",
                state=GoalState.ACTIVE,
                temporality=GoalTemporality.DAILY,
                pending_removal=True,
                note_id=note.id,
            )
            db.add(goal)
            db.flush()

            result = resolve_pending_removal(db, goal.id, "manual")
            assert result is not None
            db.commit()
            self.assertIsNone(result.note_id)


class TestGetGoalStreak(GoalServiceTestBase):
    def test_empty_streak(self) -> None:
        with self.Session() as db:
            result = get_goal_streak(db)
            self.assertEqual(result["current_streak"], 0)
            self.assertEqual(result["best_streak"], 0)

    def test_consecutive_days(self) -> None:
        with self.Session() as db:
            today = datetime.now(UTC)
            for i in range(3):
                g = Goal(
                    title=f"G{i}",
                    state=GoalState.COMPLETED,
                    temporality=GoalTemporality.DAILY,
                    is_completed=True,
                    completed_at=today - timedelta(days=i),
                )
                db.add(g)
            db.commit()

            result = get_goal_streak(db)
            self.assertEqual(result["current_streak"], 3)
            self.assertEqual(result["best_streak"], 3)


class TestEvaluateONEOFFGoals(GoalServiceTestBase):
    def test_oneoff_goal_completion(self) -> None:
        with self.Session() as db:
            goal = Goal(
                title="One-off Goal",
                temporality=GoalTemporality.ONEOFF,
                state=GoalState.ACTIVE,
                target_value=5.0,
                current_value=5.0,
            )
            db.add(goal)
            db.commit()

            from services.goal_service import evaluate_active_goals

            evaluate_active_goals(db)
            db.refresh(goal)

            self.assertEqual(goal.state, GoalState.COMPLETED)
            self.assertTrue(goal.is_completed)
            self.assertIsNotNone(goal.completed_at)


class TestGoalCreationNoDuplicates(GoalServiceTestBase):
    def test_create_goal_does_not_duplicate_entries(self) -> None:
        with self.Session() as db:
            from routers.goals import GoalCreate, create_goal

            data = GoalCreate(title="Single Goal Test", temporality=GoalTemporality.DAILY)
            result = create_goal(data, user_id=1, db=db)

            goals = db.query(Goal).filter(Goal.title == "Single Goal Test").all()
            self.assertEqual(len(goals), 1)
            self.assertEqual(goals[0].id, result["id"])


class TestSnowballPriorityCarryOver(GoalServiceTestBase):
    def test_snowball_recreate_keeps_priority(self) -> None:
        from services.goal_service import evaluate_active_goals

        with self.Session() as db:
            goal = Goal(
                title="Snowball Goal",
                temporality=GoalTemporality.DAILY,
                state=GoalState.ACTIVE,
                fail_config=GoalFailConfig.SNOWBALL,
                target_value=5.0,
                current_value=0.0,
                priority=4,
                created_at=datetime.now(UTC) - timedelta(days=1),
            )
            db.add(goal)
            db.commit()

            with unittest.mock.patch("services.joidy_vault_writer.get_objectives_dir", return_value=None):
                evaluate_active_goals(db)

            spawned = db.query(Goal).filter(Goal.title == "Snowball Goal", Goal.id != goal.id).one()
            self.assertEqual(spawned.state, GoalState.ACTIVE)
            self.assertEqual(spawned.priority, 4)


if __name__ == "__main__":
    unittest.main()
