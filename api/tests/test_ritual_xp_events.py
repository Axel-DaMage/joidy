"""Tests for daily-ritual XP events (#1816).

Rewards favour execution over planning: every ritual event is dedup-keyed
per ritual day via ``award_ritual_event()``, so retries, replays and second
devices can grant it at most once; and the planning-side XP of a day never
exceeds the execution award for completing the primary goal.
"""

import json
import sys
import types
import unittest
from datetime import date

from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

if "sqlite_vec" not in sys.modules:
    _stub = types.ModuleType("sqlite_vec")
    _stub.__dict__["load"] = lambda _conn: None
    sys.modules["sqlite_vec"] = _stub

import services.gamification_engine as ge
from database import Base
from models.gamification import XPEvent
from repositories import ConfigRepository

RITUAL_DAY = date(2025, 1, 15)


class RitualXpTest(unittest.TestCase):
    """Engine-level awards on an isolated in-memory SQLite DB."""

    def setUp(self) -> None:
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(bind=self.engine)
        self.db = self.Session()
        self._reset_caches()
        self._seed_daily_activity()

    def tearDown(self) -> None:
        self._reset_caches()
        self.db.close()
        self.engine.dispose()

    @staticmethod
    def _reset_caches() -> None:
        ge._xp_table_cache = None
        ge._plant_stages_cache = None
        ge._db_config_cache = None

    def _seed_daily_activity(self, user_id: int = 1) -> None:
        """Pre-seed today's activity so the daily_activity bonus is not
        double-counted on top of the event XP."""
        stats = ge._get_or_create_stats(self.db, user_id)
        stats.last_activity_date = ge._today_utc()
        self.db.commit()

    def _events(self, event_type: str) -> list[XPEvent]:
        return self.db.query(XPEvent).filter(XPEvent.event_type == event_type).all()

    def test_default_xp_table_values(self) -> None:
        self.assertEqual(
            {k: ge.DEFAULT_XP_TABLE[k] for k in ge.RITUAL_EVENT_TYPES},
            {
                "ritual_startup_completed": 10,
                "ritual_startup_fast": 5,
                "ritual_primary_completed": 40,
                "ritual_day_closed": 10,
                "ritual_streak_milestone_7": 100,
                "ritual_streak_milestone_30": 100,
                "ritual_streak_milestone_100": 100,
                "ritual_streak_milestone_365": 100,
            },
        )

    def test_startup_completed_awards_once_per_ritual_day(self) -> None:
        first = ge.award_ritual_event(self.db, "ritual_startup_completed", RITUAL_DAY)
        second = ge.award_ritual_event(self.db, "ritual_startup_completed", RITUAL_DAY)

        self.assertEqual(first.xp_awarded, 10)
        self.assertEqual(second.xp_awarded, 0)
        events = self._events("ritual_startup_completed")
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].dedup_key, "ritual:2025-01-15:ritual_startup_completed")

    def test_same_event_different_ritual_days_award_each(self) -> None:
        first = ge.award_ritual_event(self.db, "ritual_day_closed", date(2025, 1, 15))
        second = ge.award_ritual_event(self.db, "ritual_day_closed", date(2025, 1, 16))

        self.assertEqual(first.xp_awarded, 10)
        self.assertEqual(second.xp_awarded, 10)
        self.assertEqual(len(self._events("ritual_day_closed")), 2)

    def test_all_ritual_events_award_on_same_day(self) -> None:
        expected = dict(ge.DEFAULT_XP_TABLE)
        for event_type in ge.RITUAL_EVENT_TYPES:
            result = ge.award_ritual_event(self.db, event_type, RITUAL_DAY)
            self.assertEqual(result.xp_awarded, expected[event_type], event_type)

    def test_ritual_day_accepts_date_and_string(self) -> None:
        by_date = ge.award_ritual_event(self.db, "ritual_startup_completed", date(2025, 1, 15))
        by_str = ge.award_ritual_event(self.db, "ritual_startup_completed", "2025-01-15")

        self.assertEqual(by_date.xp_awarded, 10)
        self.assertEqual(by_str.xp_awarded, 0)
        self.assertEqual(
            ge.ritual_dedup_key("ritual_startup_completed", date(2025, 1, 15)),
            ge.ritual_dedup_key("ritual_startup_completed", "2025-01-15"),
        )

    def test_metadata_carries_ritual_day(self) -> None:
        ge.award_ritual_event(
            self.db,
            "ritual_primary_completed",
            RITUAL_DAY,
            metadata={"goal_id": 42},
        )
        event = self._events("ritual_primary_completed")[0]
        self.assertEqual(json.loads(event.metadata_json), {"goal_id": 42, "ritual_day": "2025-01-15"})

    def test_retries_with_different_metadata_still_dedup(self) -> None:
        first = ge.award_ritual_event(self.db, "ritual_day_closed", RITUAL_DAY, {"close_mode": "manual"})
        retry = ge.award_ritual_event(self.db, "ritual_day_closed", RITUAL_DAY, {"close_mode": "auto"})

        self.assertEqual(first.xp_awarded, 10)
        self.assertEqual(retry.xp_awarded, 0)
        self.assertEqual(len(self._events("ritual_day_closed")), 1)

    def test_each_streak_milestone_dedups_independently(self) -> None:
        for milestone in (
            "ritual_streak_milestone_7",
            "ritual_streak_milestone_30",
            "ritual_streak_milestone_365",
        ):
            first = ge.award_ritual_event(self.db, milestone, RITUAL_DAY)
            replay = ge.award_ritual_event(self.db, milestone, RITUAL_DAY)
            self.assertEqual(first.xp_awarded, 100, milestone)
            self.assertEqual(replay.xp_awarded, 0, milestone)
            self.assertEqual(len(self._events(milestone)), 1, milestone)

    def test_non_ritual_event_type_rejected(self) -> None:
        for bad in ("note_created", "ritual_unknown", "streak_milestone_7"):
            with self.assertRaises(ValueError, msg=bad):
                ge.award_ritual_event(self.db, bad, RITUAL_DAY)
        self.assertEqual(self.db.query(XPEvent).count(), 0)

    def test_unique_index_is_the_backstop(self) -> None:
        """A pre-seeded event row makes a racing award_ritual_event a no-op,
        and a direct duplicate insert raises IntegrityError."""
        key = ge.ritual_dedup_key("ritual_primary_completed", RITUAL_DAY)
        self.db.add(XPEvent(event_type="ritual_primary_completed", xp=40, dedup_key=key))
        self.db.commit()

        result = ge.award_ritual_event(self.db, "ritual_primary_completed", RITUAL_DAY)
        self.assertEqual(result.xp_awarded, 0)

        self.db.add(XPEvent(event_type="ritual_primary_completed", xp=40, dedup_key=key))
        with self.assertRaises(IntegrityError):
            self.db.flush()
        self.db.rollback()

    def test_system_config_overrides_ritual_xp(self) -> None:
        """xp_* keys in system_config override the defaults (#1816 AC)."""
        ConfigRepository(self.db).set("xp_ritual_primary_completed", "55")

        result = ge.award_ritual_event(self.db, "ritual_primary_completed", RITUAL_DAY)
        self.assertEqual(result.xp_awarded, 55)

    def test_planning_xp_never_exceeds_primary_execution_xp(self) -> None:
        """AC: sum of planning-side awards for a day <= ritual_primary_completed.

        Planning loop: startup (+fast) + fully-planned bonus + day close.
        If this ever fails, re-weight the table so execution pays more.
        """
        table = ge.get_xp_table(self.db)
        planning_total = sum(table[e] for e in ge.RITUAL_PLANNING_EVENT_TYPES)
        self.assertLessEqual(planning_total, table["ritual_primary_completed"])

    def test_all_ritual_event_types_have_table_entries(self) -> None:
        """The allow-list and the XP table must not drift apart."""
        for event_type in ge.RITUAL_EVENT_TYPES:
            self.assertIn(event_type, ge.DEFAULT_XP_TABLE)
        for event_type in ge.RITUAL_EVENT_TYPES:
            self.assertTrue(
                event_type.startswith("ritual_"),
                f"{event_type} should be namespaced ritual_*",
            )

    def test_dedup_keys_are_namespaced_per_day(self) -> None:
        """Keys from different events/days never collide (#1816 AC)."""
        keys = {
            ge.ritual_dedup_key(event_type, day)
            for event_type in ge.RITUAL_EVENT_TYPES
            for day in (date(2025, 1, 15), date(2025, 1, 16))
        }
        self.assertEqual(len(keys), 2 * len(ge.RITUAL_EVENT_TYPES))
        for key in keys:
            self.assertTrue(key.startswith("ritual:"), key)

    def test_dedup_key_scopes_to_user_when_given(self) -> None:
        """#2592: ``user_id`` embeds the tenant in the key; omitting it keeps
        the legacy global format for callers without user context."""
        self.assertEqual(
            ge.ritual_dedup_key("ritual_day_closed", RITUAL_DAY),
            "ritual:2025-01-15:ritual_day_closed",
        )
        self.assertEqual(
            ge.ritual_dedup_key("ritual_day_closed", RITUAL_DAY, user_id=2),
            "ritual:2:2025-01-15:ritual_day_closed",
        )

    def test_award_dedups_per_user_not_globally(self) -> None:
        """#2592 regression: two tenants completing the same ritual day each
        earn the award — a global dedup key starved all but the first."""
        # Each tenant runs an independent economy (#2593): seed user 2's
        # daily activity too, or their first event pays their own daily
        # bonus on top of the ritual award.
        self._seed_daily_activity(user_id=2)
        first = ge.award_ritual_event(self.db, "ritual_day_closed", RITUAL_DAY, user_id=1)
        second = ge.award_ritual_event(self.db, "ritual_day_closed", RITUAL_DAY, user_id=2)
        replay = ge.award_ritual_event(self.db, "ritual_day_closed", RITUAL_DAY, user_id=1)

        self.assertEqual(first.xp_awarded, 10)
        self.assertEqual(second.xp_awarded, 10)
        self.assertEqual(replay.xp_awarded, 0)
        self.assertEqual(len(self._events("ritual_day_closed")), 2)


if __name__ == "__main__":
    unittest.main()
