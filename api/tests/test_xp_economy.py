"""Tests for the #1828 XP economy rework.

Covers the acceptance surface:

- the pure level curve (``services/xp_curve.py``) — monotonicity, boundary
  behaviour, the "level 90 ≈ 50% of level 100" design property, and the
  progress/next-level helpers;
- within-day effort weighting, substance floors, meaningful-action streaks,
  scaled milestones and global streak freezes in the engine;
- the ledger invariant ``sum(XPEvent.xp) == UserStats.total_xp``;
- the ``/gamification/stats`` contract fields and ``POST /gamification/streak/freeze``;
- the simulator (``scripts/xp_economy_sim.py``): its literal economy tables
  cannot drift from the engine's, and the pacing check still exits 0.
"""

import importlib.util
import json
import subprocess
import sys
import types
import unittest
from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

if "sqlite_vec" not in sys.modules:
    _stub = types.ModuleType("sqlite_vec")
    _stub.__dict__["load"] = lambda _conn: None
    sys.modules["sqlite_vec"] = _stub

import services.gamification_engine as ge
from database import Base
from models.gamification import StreakRecord, XPEvent
from services.gamification_engine import consume_streak_freeze, process_event
from services.xp_curve import (
    DEFAULT_DECAY_FACTOR,
    DEFAULT_DECAY_FREE_AFTER,
    MAX_LEVEL,
    cumulative_xp_for_level,
    level_for_xp,
    level_progress,
    weighted_xp,
    xp_for_level,
    xp_to_next_level,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
SIM_PATH = REPO_ROOT / "scripts" / "xp_economy_sim.py"


# ── Pure curve math ─────────────────────────────────────────────────────────


class CurveMathTest(unittest.TestCase):
    def test_level_one_costs_nothing(self):
        self.assertEqual(cumulative_xp_for_level(1), 0.0)
        self.assertEqual(level_for_xp(0), 1)
        self.assertEqual(level_for_xp(-5), 1)

    def test_cumulative_is_monotonic(self):
        prev = 0.0
        for level in range(2, MAX_LEVEL + 1):
            cost = cumulative_xp_for_level(level)
            self.assertGreater(cost, prev)
            prev = cost

    def test_level_for_xp_is_exact_inverse_at_boundaries(self):
        for level in (1, 2, 3, 10, 50, 90, 99, MAX_LEVEL):
            boundary = cumulative_xp_for_level(level)
            self.assertEqual(level_for_xp(boundary), level, f"boundary of level {level}")
            self.assertEqual(level_for_xp(boundary - 0.001), max(1, level - 1), f"just below level {level}")

    def test_level_ninety_is_roughly_half_the_journey(self):
        """Design property: the last 10 levels hold ~50% of the total cost."""
        ratio = cumulative_xp_for_level(90) / cumulative_xp_for_level(MAX_LEVEL)
        self.assertGreaterEqual(ratio, 0.45)
        self.assertLessEqual(ratio, 0.55)

    def test_level_capped_at_max(self):
        self.assertEqual(level_for_xp(10**9), MAX_LEVEL)

    def test_xp_to_next_level(self):
        self.assertIsNone(xp_to_next_level(10**9))  # at max level
        need = xp_to_next_level(0)
        self.assertEqual(need, int(-(-xp_for_level(1) // 1)))  # ceil(base)
        # Progress from a boundary is exactly the next level's cost.
        boundary = cumulative_xp_for_level(42)
        self.assertAlmostEqual(xp_to_next_level(boundary), int(-(-xp_for_level(42) // 1)), delta=1)

    def test_level_progress_bounds(self):
        self.assertEqual(level_progress(0), 0.0)
        self.assertEqual(level_progress(10**9), 1.0)
        for xp in (1, 25, 100, 1234, 20000):
            self.assertGreaterEqual(level_progress(xp), 0.0)
            self.assertLessEqual(level_progress(xp), 1.0)

    def test_weighted_xp_decay_and_floor(self):
        self.assertEqual(weighted_xp(10, 1), 10)
        self.assertEqual(weighted_xp(10, 2), int(10 * DEFAULT_DECAY_FACTOR + 0.5))
        self.assertEqual(weighted_xp(15, 3), int(15 * DEFAULT_DECAY_FACTOR**2 + 0.5))
        # Past ``free_after`` occurrences the type stops paying for the day.
        self.assertEqual(weighted_xp(10, DEFAULT_DECAY_FREE_AFTER + 1), 0)
        self.assertEqual(weighted_xp(0, 1), 0)
        self.assertEqual(weighted_xp(10, 1, free_after=0), 0)


# ── Engine harness ──────────────────────────────────────────────────────────


class EconomyTestBase(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(bind=self.engine)
        self.db = self.Session()
        ge._xp_table_cache = None
        ge._plant_stages_cache = None
        ge._db_config_cache = None

    def tearDown(self) -> None:
        self.db.close()
        self.engine.dispose()

    def _seed_active_today(self) -> None:
        """Suppress the first-of-day daily bonus for flat-value asserts."""
        stats = ge._get_or_create_stats(self.db)
        stats.last_activity_date = ge._today_utc()
        self.db.commit()

    def _events(self, event_type: str) -> list[XPEvent]:
        return self.db.query(XPEvent).filter(XPEvent.event_type == event_type).all()


class WeightingTest(EconomyTestBase):
    def test_second_same_type_award_decays(self):
        self._seed_active_today()
        first = process_event(self.db, "note_created")
        second = process_event(self.db, "note_created")
        self.assertEqual(first.xp_awarded, 10)
        self.assertEqual(second.xp_awarded, 7)  # round(10 * 0.65)

    def test_different_types_do_not_share_decay_budget(self):
        self._seed_active_today()
        self.assertEqual(process_event(self.db, "note_created").xp_awarded, 10)
        # A pomodoro after two notes still pays full price.
        self.assertEqual(process_event(self.db, "note_created").xp_awarded, 7)
        self.assertEqual(process_event(self.db, "pomodoro_completed").xp_awarded, 15)

    def test_exempt_events_never_decay(self):
        self._seed_active_today()
        for _ in range(2):
            result = process_event(self.db, "day_fully_planned")
            self.assertEqual(result.xp_awarded, 15)

    def test_type_stops_paying_past_free_after(self):
        self._seed_active_today()
        results = [
            process_event(self.db, "pomodoro_completed", dedup_key=f"pom:{i}").xp_awarded
            for i in range(DEFAULT_DECAY_FREE_AFTER + 1)
        ]
        self.assertGreater(results[0], 0)
        # Decay drives the payout to 0 well before ``free_after`` — and a 0-XP
        # call leaves no ledger row, so the type can never pay past the cap.
        self.assertEqual(results[-1], 0)
        paid_rows = self._events("pomodoro_completed")
        self.assertLess(len(paid_rows), len(results))
        self.assertEqual(sum(results), sum(e.xp for e in paid_rows))


class SubstanceFloorTest(EconomyTestBase):
    def test_trivial_note_mints_nothing(self):
        result = process_event(self.db, "note_created", {"note_id": 1, "content_length": 4})
        self.assertEqual(result.xp_awarded, 0)
        self.assertEqual(self.db.query(XPEvent).count(), 0)  # no ledger row
        # …and it does not count as a meaningful action: the day stays inactive.
        stats = ge._get_or_create_stats(self.db)
        self.assertIsNone(stats.last_activity_date)
        self.assertEqual(stats.current_streak, 0)
        self.assertIsNone(self.db.query(StreakRecord).first())

    def test_substantive_note_awards(self):
        self._seed_active_today()
        result = process_event(self.db, "note_created", {"note_id": 1, "content_length": 12})
        self.assertEqual(result.xp_awarded, 10)

    def test_unmeasured_content_is_not_floored(self):
        self._seed_active_today()
        result = process_event(self.db, "note_created")
        self.assertEqual(result.xp_awarded, 10)

    def test_tag_on_trivial_note_mints_nothing(self):
        self._seed_active_today()
        self.assertEqual(process_event(self.db, "tag_added", {"note_id": 1, "content_length": 2}).xp_awarded, 0)
        # tag_added from other paths carries no measurement → not floored.
        self.assertEqual(process_event(self.db, "tag_added").xp_awarded, 3)

    def test_small_edit_delta_mints_nothing(self):
        self._seed_active_today()
        self.assertEqual(process_event(self.db, "note_edited", {"note_id": 1, "delta_chars": 30}).xp_awarded, 0)
        self.assertEqual(process_event(self.db, "note_edited", {"note_id": 1, "delta_chars": 60}).xp_awarded, 5)


class MeaningfulStreakTest(EconomyTestBase):
    def test_daily_activity_ping_does_not_advance_streak(self):
        result = process_event(self.db, "daily_activity")
        self.assertEqual(result.xp_awarded, 0)
        stats = ge._get_or_create_stats(self.db)
        self.assertEqual(stats.current_streak, 0)
        self.assertIsNone(stats.last_activity_date)
        self.assertIsNone(self.db.query(StreakRecord).first())

    def test_imported_event_pays_but_is_not_meaningful(self):
        """Import-type events may carry table XP yet never keep a streak alive."""
        result = process_event(self.db, "note_imported_obsidian")
        self.assertEqual(result.xp_awarded, 2)
        stats = ge._get_or_create_stats(self.db)
        self.assertIsNone(stats.last_activity_date)
        self.assertIsNone(self.db.query(StreakRecord).first())

    def test_unknown_event_does_not_advance_streak(self):
        process_event(self.db, "totally_made_up")
        stats = ge._get_or_create_stats(self.db)
        self.assertIsNone(stats.last_activity_date)

    def test_meaningful_event_marks_day_and_pays_bonus(self):
        result = process_event(self.db, "note_created", {"note_id": 7})
        self.assertEqual(result.xp_awarded, 10 + 15)  # note + first-of-day bonus
        stats = ge._get_or_create_stats(self.db)
        self.assertEqual(stats.current_streak, 1)
        self.assertEqual(stats.last_activity_date, ge._today_utc())
        record = self.db.query(StreakRecord).one()
        self.assertEqual(record.activity_date, ge._today_utc())
        # The bonus row is attributed to the note that unlocked it (#1828) —
        # deleting the note reconciles the bonus too.
        bonus = self._events("daily_activity")
        self.assertEqual(len(bonus), 1)
        self.assertEqual(json.loads(bonus[0].metadata_json)["note_id"], 7)


class MilestoneAndFreezeTest(EconomyTestBase):
    def _prime_streak(self, streak: int, last_days_ago: int = 1, freezes: int = 0):
        stats = ge._get_or_create_stats(self.db)
        stats.current_streak = streak
        stats.longest_streak = streak
        stats.last_activity_date = ge._today_utc() - timedelta(days=last_days_ago)
        stats.streak_freezes = freezes
        self.db.commit()
        return stats

    def test_milestone_seven_pays_scaled_xp_and_stocks_freeze(self):
        self._prime_streak(6)
        result = process_event(self.db, "note_created", {"note_id": 3})
        self.assertEqual(result.milestone_reached, 7)
        self.assertEqual(result.xp_awarded, 10 + 15 + 75)  # note + bonus + scaled milestone
        stats = ge._get_or_create_stats(self.db)
        self.assertEqual(stats.streak_freezes, 1)
        self.assertEqual(stats.streak_freezes_earned, 1)
        milestone = self._events("streak_milestone_7")
        self.assertEqual(len(milestone), 1)
        self.assertEqual(json.loads(milestone[0].metadata_json)["note_id"], 3)
        grant = self._events("streak_freeze_earned")
        self.assertEqual(len(grant), 1)
        self.assertEqual(grant[0].xp, 0)
        self.assertEqual(json.loads(grant[0].metadata_json)["note_id"], 3)

    def test_freeze_stock_capped(self):
        self._prime_streak(6, freezes=3)
        process_event(self.db, "note_created")
        stats = ge._get_or_create_stats(self.db)
        self.assertEqual(stats.streak_freezes, 3)  # max stock, nothing granted
        self.assertEqual(self._events("streak_freeze_earned"), [])

    def test_freeze_auto_consumed_on_gap_beyond_grace(self):
        # last activity 4 days ago → 3 missed days, 1 covered by grace,
        # 2 covered by stocked shields — streak preserved, not grown.
        self._prime_streak(8, last_days_ago=4, freezes=2)
        result = process_event(self.db, "note_created")
        stats = ge._get_or_create_stats(self.db)
        self.assertEqual(stats.current_streak, 8)
        self.assertFalse(result.streak_changed)
        self.assertEqual(stats.streak_freezes, 0)
        self.assertEqual(stats.streak_freezes_used, 2)
        consumed = self._events("streak_freeze_consumed")
        self.assertEqual(len(consumed), 1)
        self.assertEqual(json.loads(consumed[0].metadata_json)["days_covered"], 2)

    def test_insufficient_stock_breaks_streak(self):
        self._prime_streak(8, last_days_ago=4, freezes=1)  # needs 2, has 1
        process_event(self.db, "note_created")
        stats = ge._get_or_create_stats(self.db)
        self.assertEqual(stats.current_streak, 1)
        self.assertEqual(stats.streak_freezes, 1)  # untouched — no partial cover
        self.assertEqual(self._events("streak_freeze_consumed"), [])

    def test_consume_freeze_covers_today(self):
        stats = self._prime_streak(5, last_days_ago=1, freezes=1)
        out = consume_streak_freeze(self.db)
        self.assertTrue(out["ok"])
        self.assertEqual(out["streak_freezes"], 0)
        self.db.refresh(stats)
        self.assertEqual(stats.last_activity_date, ge._today_utc())
        self.assertEqual(stats.streak_freezes_used, 1)
        self.assertEqual(stats.current_streak, 5)  # preserved, not grown
        # The covered day creates a StreakRecord so the bonus is not paid later.
        self.assertIsNotNone(self.db.query(StreakRecord).first())

    def test_consume_freeze_refuses_without_stock(self):
        self._prime_streak(5, last_days_ago=1, freezes=0)
        out = consume_streak_freeze(self.db)
        self.assertFalse(out["ok"])
        self.assertEqual(out["streak_freezes"], 0)

    def test_consume_freeze_refuses_when_day_already_active(self):
        self._seed_active_today()
        stats = ge._get_or_create_stats(self.db)
        stats.streak_freezes = 2
        self.db.commit()
        out = consume_streak_freeze(self.db)
        self.assertFalse(out["ok"])
        self.assertEqual(out["streak_freezes"], 2)


class LevelFieldsTest(EconomyTestBase):
    def test_result_carries_level_snapshot(self):
        result = process_event(self.db, "note_created")
        expected_level = level_for_xp(result.total_xp)
        self.assertEqual(result.level, expected_level)
        self.assertEqual(result.level, ge._get_or_create_stats(self.db).level)  # persisted
        self.assertIsNotNone(result.xp_to_next_level)
        self.assertGreater(result.xp_to_next_level, 0)
        self.assertGreaterEqual(result.level_progress, 0.0)
        self.assertLessEqual(result.level_progress, 1.0)
        self.assertTrue(result.level_changed)  # first award leaves level 1

    def test_level_snapshot_helper(self):
        level, to_next, progress = ge.level_snapshot(0, self.db)
        self.assertEqual((level, to_next is not None, progress), (1, True, 0.0))
        level, to_next, progress = ge.level_snapshot(10**9, self.db)
        self.assertEqual((level, to_next, progress), (MAX_LEVEL, None, 1.0))


class LedgerInvariantTest(EconomyTestBase):
    def test_ledger_sums_to_total_xp_across_award_and_reversal(self):
        """sum(XPEvent.xp) == UserStats.total_xp after every step (#1828 AC)."""
        from services.note_service import create_note, delete_note, update_note

        note, _ = create_note(
            self.db,
            title="ledger",
            content="substantive content for the ledger",
            tags=["a", "b"],
            source="joidy",
            source_path=None,
            rebuild_derived_data=False,
        )
        stats = ge._get_or_create_stats(self.db)
        self.assertEqual(sum(e.xp for e in self.db.query(XPEvent).all()), stats.total_xp)

        update_note(self.db, note.id, content="edited " + "p" * 80, rebuild_derived_data=False)
        self.db.refresh(stats)
        self.assertEqual(sum(e.xp for e in self.db.query(XPEvent).all()), stats.total_xp)

        self.assertTrue(delete_note(self.db, note.id))
        self.db.refresh(stats)
        # Create→edit→delete reconciles everything the note ever earned —
        # including the daily bonus it unlocked (note-attributed rows).
        self.assertEqual(stats.total_xp, 0)
        self.assertEqual(sum(e.xp for e in self.db.query(XPEvent).all()), 0)


# ── API contract ────────────────────────────────────────────────────────────


class TestStatsEndpointContract:
    def test_stats_exposes_level_and_freeze_fields(self, client):
        data = client.get("/gamification/stats").json()
        for key in (
            "level",
            "xp_to_next_level",
            "level_progress",
            "streak_freezes",
            "streak_freezes_earned",
            "streak_freezes_used",
        ):
            assert key in data, key
        assert data["level"] >= 1

    def test_stats_level_advances_with_xp(self, client):
        client.post("/notes/", json={"title": "n", "content": "substantive note content", "tags": []})
        data = client.get("/gamification/stats").json()
        assert data["level"] >= 2  # 25 XP crosses early levels
        assert data["xp_to_next_level"] > 0
        assert 0.0 <= data["level_progress"] < 1.0

    def test_freeze_endpoint_refuses_without_stock(self, client):
        resp = client.post("/gamification/streak/freeze")
        assert resp.status_code == 200
        body = resp.json()
        assert body["ok"] is False
        assert body["streak_freezes"] == 0


# ── Simulator ───────────────────────────────────────────────────────────────


def _load_sim():
    spec = importlib.util.spec_from_file_location("xp_economy_sim", SIM_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestSimDrift:
    """The simulator's literal tables must not drift from the engine's."""

    @pytest.fixture(scope="class")
    @classmethod
    def sim(cls):
        if not SIM_PATH.exists():
            pytest.skip("xp_economy_sim.py not in this tree")
        return _load_sim()

    def test_xp_table_matches_engine(self, sim):
        for event_type, xp in sim.XP_TABLE.items():
            assert event_type in ge.DEFAULT_XP_TABLE, event_type
            if event_type == "daily_activity":
                # The ping pays 0 on its own; the same table value is paid as
                # the first-meaningful-event bonus (DAILY_BONUS_XP).
                assert xp == 0
                assert sim.DAILY_BONUS_XP == ge.DEFAULT_XP_TABLE["daily_activity"]
            else:
                assert xp == ge.DEFAULT_XP_TABLE[event_type], event_type

    def test_milestones_match_engine(self, sim):
        for streak, xp in sim.STREAK_MILESTONE_XP.items():
            assert xp == ge.DEFAULT_XP_TABLE[f"streak_milestone_{streak}"], streak
        assert sim.GRACE_PERIOD_DAYS == ge.GRACE_PERIOD_DAYS
        assert sim.FREEZE_PER_MILESTONE == ge.DEFAULT_ECONOMY_CONFIG.freeze_per_milestone
        assert sim.FREEZE_MAX_STOCK == ge.DEFAULT_ECONOMY_CONFIG.freeze_max_stock

    def test_event_sets_are_subsets_of_engine(self, sim):
        assert sim.STREAK_ADVANCING <= ge.DEFAULT_STREAK_ADVANCING_EVENTS
        assert sim.WEIGHTING_EXEMPT <= ge.WEIGHTING_EXEMPT_EVENTS


@pytest.mark.slow
def test_simulator_pacing_check_exits_zero():
    """Full-run smoke: the pacing assertions baked into the sim must hold."""
    if not SIM_PATH.exists():
        pytest.skip("xp_economy_sim.py not in this tree")
    proc = subprocess.run(
        [sys.executable, str(SIM_PATH)],
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout


if __name__ == "__main__":
    unittest.main()
