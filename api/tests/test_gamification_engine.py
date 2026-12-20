"""Unit tests for gamification_engine — XP awarding, daily_activity idempotency,
streak grace period, plant stages, and the max-XP cap. The engine had only e2e
tests, so XP-farming (#359) and timezone (#361) bugs went undetected."""

import json
import math
import sys
import types
import unittest
from datetime import timedelta

from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

if "sqlite_vec" not in sys.modules:
    _stub = types.ModuleType("sqlite_vec")
    _stub.load = lambda _conn: None  # type: ignore
    sys.modules["sqlite_vec"] = _stub

import services.gamification_engine as ge
from database import Base
from models.gamification import XPEvent
from services.gamification_engine import (
    DEFAULT_PLANT_STAGES,
    GRACE_PERIOD_DAYS,
    STREAK_MILESTONES,
    _compute_plant_stage,
    _compute_streak,
    process_event,
)
from services.xp_curve import MAX_LEVEL, cumulative_xp_for_level


class GamificationTestBase(unittest.TestCase):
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
        # Reset module-level caches so each test starts from defaults.
        ge._xp_table_cache = None
        ge._plant_stages_cache = None

    def tearDown(self) -> None:
        self.engine.dispose()


class XPAwardingTest(GamificationTestBase):
    def _seed_daily_activity(self, db) -> None:
        """Pre-seed today's activity so the daily_activity bonus is not
        double-counted on top of the event XP."""
        stats = ge._get_or_create_stats(db)
        stats.last_activity_date = ge._today_utc()
        from models.gamification import StreakRecord
        from repositories import StreakRecordRepository

        if not StreakRecordRepository(db).get_today():
            StreakRecordRepository(db).add(StreakRecord(activity_date=ge._today_utc(), xp_earned=0))
        db.commit()

    def test_note_created_awards_10_xp(self):
        db = self.Session()
        self._seed_daily_activity(db)
        result = process_event(db, "note_created")
        db.commit()
        self.assertEqual(result.xp_awarded, 10)
        self.assertEqual(result.total_xp, 10)
        db.close()

    def test_unknown_event_awards_zero(self):
        db = self.Session()
        self._seed_daily_activity(db)
        result = process_event(db, "nonexistent_event")
        self.assertEqual(result.xp_awarded, 0)
        db.close()

    def test_pomodoro_completed_awards_15_xp_with_metadata(self):
        db = self.Session()
        self._seed_daily_activity(db)
        result = process_event(
            db,
            "pomodoro_completed",
            {"pomodoro_id": "pom-123", "duration_minutes": 25},
        )
        db.commit()
        self.assertEqual(result.xp_awarded, 15)
        self.assertEqual(result.total_xp, 15)

        event = db.query(XPEvent).filter(XPEvent.event_type == "pomodoro_completed").one()
        self.assertEqual(event.xp, 15)
        self.assertEqual(
            json.loads(event.metadata_json),
            {"pomodoro_id": "pom-123", "duration_minutes": 25},
        )
        db.close()

    def test_multiple_pomodoros_same_day_decay(self):
        db = self.Session()
        self._seed_daily_activity(db)
        first = process_event(db, "pomodoro_completed")
        db.commit()
        second = process_event(db, "pomodoro_completed")
        db.commit()
        # Unlike daily_activity, several pomodoros per day are legitimate —
        # but repeat same-type awards decay within the day (#1828):
        # 15, then round(15 * 0.65) = 10.
        self.assertEqual(first.xp_awarded, 15)
        self.assertEqual(second.xp_awarded, 10)
        self.assertEqual(second.total_xp, 25)
        db.close()

    def test_daily_activity_ping_never_awards(self):
        """#1828: the app-open ping pays nothing on its own — the daily bonus
        only rides along with the first *meaningful* event of the day."""
        db = self.Session()
        first = process_event(db, "daily_activity")
        db.commit()
        self.assertEqual(first.xp_awarded, 0)

        second = process_event(db, "daily_activity")
        db.commit()
        self.assertEqual(second.xp_awarded, 0)
        self.assertEqual(second.total_xp, 0)
        self.assertEqual(db.query(XPEvent).count(), 0)
        db.close()


class StreakTest(GamificationTestBase):
    def test_first_activity_starts_streak_at_1(self):
        db = self.Session()
        stats = ge._get_or_create_stats(db)
        streak, changed = _compute_streak(db, stats)
        self.assertEqual(streak, 1)
        self.assertTrue(changed)
        db.close()

    def test_consecutive_day_increments_streak(self):
        db = self.Session()
        stats = ge._get_or_create_stats(db)
        stats.current_streak = 3
        stats.last_activity_date = ge._today_utc() - timedelta(days=1)
        streak, changed = _compute_streak(db, stats)
        self.assertEqual(streak, 4)
        self.assertTrue(changed)
        db.close()

    def test_grace_period_preserves_streak(self):
        db = self.Session()
        stats = ge._get_or_create_stats(db)
        stats.current_streak = 5
        # One missed day within the grace window.
        stats.last_activity_date = ge._today_utc() - timedelta(days=GRACE_PERIOD_DAYS + 1)
        streak, changed = _compute_streak(db, stats)
        self.assertEqual(streak, 5)  # unchanged, not broken
        db.close()

    def test_gap_beyond_grace_breaks_streak(self):
        db = self.Session()
        stats = ge._get_or_create_stats(db)
        stats.current_streak = 5
        stats.last_activity_date = ge._today_utc() - timedelta(days=GRACE_PERIOD_DAYS + 2)
        streak, changed = _compute_streak(db, stats)
        self.assertEqual(streak, 1)  # reset
        db.close()


class PlantStageTest(GamificationTestBase):
    def test_zero_xp_is_first_stage(self):
        idx, name = _compute_plant_stage(0)
        self.assertEqual(idx, 0)
        self.assertEqual(name, DEFAULT_PLANT_STAGES[0][1])

    def test_high_xp_reaches_last_stage(self):
        idx, name = _compute_plant_stage(DEFAULT_PLANT_STAGES[-1][0])
        self.assertEqual(idx, len(DEFAULT_PLANT_STAGES) - 1)
        self.assertEqual(name, DEFAULT_PLANT_STAGES[-1][1])

    def test_milestone_xp_awarded(self):
        db = self.Session()
        # Drive the streak to a milestone (7) by simulating consecutive days.
        stats = ge._get_or_create_stats(db)
        stats.current_streak = 6
        stats.last_activity_date = ge._today_utc() - timedelta(days=1)
        db.commit()
        result = process_event(db, "note_created")
        db.commit()
        if 7 in STREAK_MILESTONES:
            self.assertEqual(result.milestone_reached, 7)
        db.close()


class LevelCapTest(GamificationTestBase):
    """#1828: the old flat 60k cap is gone — the level-100 curve is the only
    ceiling, and only it stops further awards."""

    def test_no_xp_beyond_max_level(self):
        db = self.Session()
        stats = ge._get_or_create_stats(db)
        stats.total_xp = math.ceil(cumulative_xp_for_level(MAX_LEVEL))
        stats.level = MAX_LEVEL
        db.commit()
        result = process_event(db, "note_created")
        db.commit()
        self.assertEqual(result.xp_awarded, 0)
        self.assertIn("Nivel máximo", result.message)
        # A capped user's day is not even marked active.
        self.assertIsNone(stats.last_activity_date)
        db.close()

    def test_below_max_level_still_awards(self):
        """The old 60k wall no longer exists: progression continues smoothly
        until the level curve itself tops out at 100."""
        db = self.Session()
        stats = ge._get_or_create_stats(db)
        stats.last_activity_date = ge._today_utc()
        # One event short of the level-100 threshold — the award crosses it.
        stats.total_xp = math.ceil(cumulative_xp_for_level(MAX_LEVEL)) - 5
        db.commit()
        result = process_event(db, "note_created")
        db.commit()
        self.assertEqual(result.xp_awarded, 10)
        self.assertEqual(result.level, MAX_LEVEL)  # crossing the last threshold
        self.assertTrue(result.level_changed)
        self.assertIsNone(result.xp_to_next_level)
        db.close()


if __name__ == "__main__":
    unittest.main()
