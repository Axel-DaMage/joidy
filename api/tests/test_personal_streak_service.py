"""Unit tests for personal_streak_service — streak creation, check-in increment,
streak breaking (missed days), and grace period / every_n frequency logic.

Uses in-memory SQLite and the real repository layer to exercise
compute_streak and backfill_streak_history.
"""

import sys
import types
import unittest
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

# Stub sqlite_vec before importing app modules (matches conftest pattern).
if "sqlite_vec" not in sys.modules:
    _stub = types.ModuleType("sqlite_vec")
    _stub.__dict__["load"] = lambda _conn: None
    sys.modules["sqlite_vec"] = _stub

from config import settings
from database import Base
from models.personal_streaks import PersonalStreak, StreakCheckIn
from repositories import StreakCheckInRepository
from services.personal_streak_service import (
    MAX_BACKFILL_DAYS,
    backfill_streak_history,
    compute_streak,
)
from services.timezone_utils import get_logical_today, utc_to_logical_day
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker


class PersonalStreakTestBase(unittest.TestCase):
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

    def _today(self) -> date:
        # compute_streak derives against the logical (cutoff-aware) day since
        # #1818 — use the same definition or the suite flakes between 00:00
        # and the 04:00 cutoff.
        return get_logical_today()

    def _created_today(self) -> datetime:
        """A created_at timestamp inside the current logical day.

        Backfill fills up to ``created_at.date()``; using the logical day here
        keeps the fill window consistent no matter the wall-clock hour.
        """
        return datetime.combine(self._today(), time(12, 0))

    def _create_streak(self, db, **kwargs) -> PersonalStreak:
        defaults = {
            "name": "Test Streak",
            "frequency": "daily",
            "frequency_days": 1,
        }
        defaults.update(kwargs)
        streak = PersonalStreak(**defaults)
        db.add(streak)
        db.commit()
        return streak

    def _add_checkin(self, db, streak, check_date) -> StreakCheckIn:
        ci = StreakCheckIn(streak_id=streak.id, check_date=check_date)
        StreakCheckInRepository(db).add(ci)
        db.commit()
        return ci


class ComputeStreakDailyTest(PersonalStreakTestBase):
    def test_empty_checkins_returns_zero(self):
        current, longest = compute_streak([])
        self.assertEqual(current, 0)
        self.assertEqual(longest, 0)

    def test_single_checkin_today(self):
        today = self._today()
        current, longest = compute_streak([today])
        self.assertEqual(current, 1)
        self.assertEqual(longest, 1)

    def test_consecutive_days_increment_streak(self):
        today = self._today()
        dates = [today - timedelta(days=i) for i in range(5)]
        current, longest = compute_streak(dates)
        self.assertEqual(current, 5)
        self.assertEqual(longest, 5)

    def test_missed_today_counts_yesterday(self):
        # If today is not checked in but yesterday is, streak counts from yesterday.
        yesterday = self._today() - timedelta(days=1)
        current, longest = compute_streak([yesterday])
        self.assertEqual(current, 1)

    def test_gap_breaks_streak(self):
        today = self._today()
        # 3 consecutive then a 3-day gap then 2 consecutive.
        dates = [today - timedelta(days=i) for i in range(2)]  # today, yesterday
        dates.append(today - timedelta(days=5))
        dates.append(today - timedelta(days=6))
        dates.append(today - timedelta(days=7))
        current, longest = compute_streak(dates)
        self.assertEqual(current, 2)  # the recent run of 2
        self.assertEqual(longest, 3)  # the older run of 3

    def test_longest_run_is_max(self):
        today = self._today()
        # Run of 2, gap, run of 4.
        dates = [today - timedelta(days=i) for i in range(4)]
        dates.append(today - timedelta(days=6))
        dates.append(today - timedelta(days=7))
        current, longest = compute_streak(dates)
        self.assertEqual(current, 4)
        self.assertEqual(longest, 4)


class ComputeStreakEveryNTest(PersonalStreakTestBase):
    def test_every_n_allows_gap_within_n(self):
        today = self._today()
        # Every 3 days: today, 3 days ago, 6 days ago.
        dates = [today, today - timedelta(days=3), today - timedelta(days=6)]
        current, longest = compute_streak(dates, frequency="every_n", frequency_days=3)
        self.assertEqual(current, 3)
        self.assertEqual(longest, 3)

    def test_every_n_gap_beyond_n_breaks(self):
        today = self._today()
        # Gap of 5 days exceeds frequency_days=3.
        dates = [today, today - timedelta(days=5)]
        current, longest = compute_streak(dates, frequency="every_n", frequency_days=3)
        self.assertEqual(current, 1)

    def test_snowball_mode_never_breaks_streak_on_missed_days(self):
        today = self._today()
        # Non-consecutive dates with big gaps
        dates = [today, today - timedelta(days=5), today - timedelta(days=20)]
        current, longest = compute_streak(dates, snowball_mode=True)
        self.assertEqual(current, 3)
        self.assertEqual(longest, 3)


class BackfillStreakHistoryTest(PersonalStreakTestBase):
    def test_backfill_generates_missing_checkins(self):
        db = self.Session()
        start = self._today() - timedelta(days=5)
        streak = self._create_streak(db, start_date=start)
        # Set created_at to today so backfill covers start..yesterday.
        streak.created_at = self._created_today()
        db.commit()
        db.refresh(streak)

        backfill_streak_history(db, streak)
        db.refresh(streak)
        # Should have check-ins for start_date through yesterday (5 days).
        self.assertEqual(len(streak.checkins), 5)
        self.assertEqual(streak.total_checkins, 5)
        db.close()

    def test_backfill_no_start_date_does_nothing(self):
        db = self.Session()
        streak = self._create_streak(db)  # no start_date
        backfill_streak_history(db, streak)
        db.refresh(streak)
        self.assertEqual(len(streak.checkins), 0)
        db.close()

    def test_backfill_every_n_frequency(self):
        db = self.Session()
        start = self._today() - timedelta(days=6)
        streak = self._create_streak(db, start_date=start, frequency="every_n", frequency_days=2)
        streak.created_at = self._created_today()
        db.commit()
        db.refresh(streak)

        backfill_streak_history(db, streak)
        db.refresh(streak)
        # Every 2 days from start over 6 days: day 0, 2, 4 = 3 check-ins (excluding today).
        checkin_dates = {c.check_date for c in streak.checkins}
        expected = {start + timedelta(days=i) for i in range(0, 6, 2) if start + timedelta(days=i) < self._today()}
        self.assertEqual(checkin_dates, expected)
        db.close()

    def test_backfill_capped_at_max_backfill_days(self):
        """An absurdly old start_date must not iterate day-by-day unbounded:
        the fill window is clamped to the most recent MAX_BACKFILL_DAYS (#1321)."""
        db = self.Session()
        start = self._today() - timedelta(days=2000)
        streak = self._create_streak(db, start_date=start)
        streak.created_at = self._created_today()
        db.commit()
        db.refresh(streak)

        backfill_streak_history(db, streak)
        db.refresh(streak)
        # Exactly MAX_BACKFILL_DAYS rows, covering only the most recent window.
        self.assertEqual(len(streak.checkins), MAX_BACKFILL_DAYS)
        self.assertEqual(min(c.check_date for c in streak.checkins), self._today() - timedelta(days=MAX_BACKFILL_DAYS))
        db.close()

    def test_backfill_inserts_in_a_single_batched_flush(self):
        """Regression guard for #1526: the whole backfill must reach the DB in
        one batched INSERT, not a flush()+refresh() round trip per day."""
        from sqlalchemy import event

        db = self.Session()
        start = self._today() - timedelta(days=30)
        streak = self._create_streak(db, start_date=start)
        streak.created_at = self._created_today()
        db.commit()
        db.refresh(streak)

        insert_calls: list[str] = []

        def _count_inserts(conn, cursor, statement, parameters, context, executemany):
            if "streak_checkins" in statement and statement.lstrip().upper().startswith("INSERT"):
                insert_calls.append(statement)

        event.listen(self.engine, "before_cursor_execute", _count_inserts)
        try:
            backfill_streak_history(db, streak)
        finally:
            event.remove(self.engine, "before_cursor_execute", _count_inserts)

        db.refresh(streak)
        self.assertEqual(len(streak.checkins), 30)
        self.assertEqual(len(insert_calls), 1)

    def test_backfill_short_history_unchanged(self):
        """start_date within the cap behaves exactly as before."""
        db = self.Session()
        start = self._today() - timedelta(days=3)
        streak = self._create_streak(db, start_date=start)
        streak.created_at = self._created_today()
        db.commit()
        db.refresh(streak)

        backfill_streak_history(db, streak)
        db.refresh(streak)
        self.assertEqual(len(streak.checkins), 3)
        db.close()


class TestBackfillLogicalDay:
    """Deterministic regression tests for backfill_streak_history's logical-day
    handling across timezones, naive/aware UTC timestamps, and the cutoff window."""

    @staticmethod
    def _pin_clock(monkeypatch: pytest.MonkeyPatch, tz_name: str, utc_now: datetime, cutoff_hour: int = 4) -> None:
        monkeypatch.setattr(settings, "user_timezone", tz_name)
        monkeypatch.setattr(settings, "ritual_day_cutoff_hour", cutoff_hour)
        local_now = utc_now.astimezone(ZoneInfo(tz_name))
        monkeypatch.setattr("services.timezone_utils.get_local_now", lambda: local_now)

    @pytest.mark.parametrize("aware", [False, True], ids=["naive-utc", "aware-utc"])
    def test_utc_ahead_of_local_does_not_backfill_today(self, db_session, monkeypatch, aware: bool):
        """West of UTC after 00:00 UTC (evening local time): UTC date is tomorrow
        relative to user's logical day, so backfill must still stop at yesterday."""
        # 2026-03-09 21:30 America/Santiago (UTC-3) == 2026-03-10 00:30 UTC
        utc_now = datetime(2026, 3, 10, 0, 30, tzinfo=UTC)
        self._pin_clock(monkeypatch, "America/Santiago", utc_now)
        assert get_logical_today() == date(2026, 3, 9)

        created_at = utc_now if aware else utc_now.replace(tzinfo=None)
        streak = PersonalStreak(
            name="evening streak",
            start_date=date(2026, 3, 6),
            created_at=created_at,
        )
        db_session.add(streak)
        db_session.commit()

        backfill_streak_history(db_session, streak)
        dates = {c.check_date for c in streak.checkins}
        assert dates == {date(2026, 3, 6), date(2026, 3, 7), date(2026, 3, 8)}
        assert date(2026, 3, 9) not in dates
        assert streak.total_checkins == 3

    @pytest.mark.parametrize("tz_name", ["UTC", "America/Santiago"])
    def test_utc_and_local_same_date(self, db_session, monkeypatch, tz_name: str):
        """When UTC and local share the same calendar date past cutoff, backfill
        covers start_date .. yesterday and excludes today."""
        utc_now = datetime(2026, 3, 10, 15, 0, tzinfo=UTC)
        self._pin_clock(monkeypatch, tz_name, utc_now)
        assert get_logical_today() == date(2026, 3, 10)

        streak = PersonalStreak(
            name="midday streak",
            start_date=date(2026, 3, 7),
            created_at=utc_now.replace(tzinfo=None),
        )
        db_session.add(streak)
        db_session.commit()

        backfill_streak_history(db_session, streak)
        dates = {c.check_date for c in streak.checkins}
        assert dates == {date(2026, 3, 7), date(2026, 3, 8), date(2026, 3, 9)}
        assert streak.total_checkins == 3

    @pytest.mark.parametrize("aware", [False, True], ids=["naive-utc", "aware-utc"])
    def test_timezone_east_of_utc_includes_local_yesterday(self, db_session, monkeypatch, aware: bool):
        """East of UTC after local cutoff while UTC is still on the previous date:
        backfill must include the user's local yesterday (which equals the UTC date)."""
        # 2026-03-10 05:30 Asia/Tokyo (UTC+9) == 2026-03-09 20:30 UTC
        utc_now = datetime(2026, 3, 9, 20, 30, tzinfo=UTC)
        self._pin_clock(monkeypatch, "Asia/Tokyo", utc_now)
        assert get_logical_today() == date(2026, 3, 10)

        created_at = utc_now if aware else utc_now.replace(tzinfo=None)
        streak = PersonalStreak(
            name="tokyo morning streak",
            start_date=date(2026, 3, 7),
            created_at=created_at,
        )
        db_session.add(streak)
        db_session.commit()

        backfill_streak_history(db_session, streak)
        dates = {c.check_date for c in streak.checkins}
        assert dates == {date(2026, 3, 7), date(2026, 3, 8), date(2026, 3, 9)}
        assert date(2026, 3, 10) not in dates
        assert streak.total_checkins == 3

    @pytest.mark.parametrize(
        ("tz_name", "utc_now"),
        [
            # 02:30 UTC (< 04:00 cutoff) -> logical day is Mar 9 while UTC date is Mar 10
            ("UTC", datetime(2026, 3, 10, 2, 30, tzinfo=UTC)),
            # 02:30 America/Santiago (05:30 UTC, < 04:00 cutoff) -> logical day is Mar 9
            ("America/Santiago", datetime(2026, 3, 10, 5, 30, tzinfo=UTC)),
        ],
        ids=["utc-before-cutoff", "west-before-cutoff"],
    )
    def test_day_cutoff_window_does_not_backfill_logical_today(
        self, db_session, monkeypatch, tz_name: str, utc_now: datetime
    ):
        """Between local midnight and ritual_day_cutoff_hour, the logical day is
        still the previous calendar date; backfill must stop before logical today."""
        self._pin_clock(monkeypatch, tz_name, utc_now, cutoff_hour=4)
        assert get_logical_today() == date(2026, 3, 9)

        streak = PersonalStreak(
            name="late night streak",
            start_date=date(2026, 3, 6),
            created_at=utc_now.replace(tzinfo=None),
        )
        db_session.add(streak)
        db_session.commit()

        backfill_streak_history(db_session, streak)
        dates = {c.check_date for c in streak.checkins}
        assert dates == {date(2026, 3, 6), date(2026, 3, 7), date(2026, 3, 8)}
        assert date(2026, 3, 9) not in dates
        assert streak.total_checkins == 3

    def test_streak_created_on_earlier_day_stops_at_creation_logical_day(self, db_session, monkeypatch):
        """Preserves existing behaviour: a streak created on an earlier day only
        backfills up to the day before it was created, not up to today."""
        utc_now = datetime(2026, 3, 10, 15, 0, tzinfo=UTC)
        self._pin_clock(monkeypatch, "UTC", utc_now)
        assert get_logical_today() == date(2026, 3, 10)

        streak = PersonalStreak(
            name="older streak",
            start_date=date(2026, 3, 4),
            created_at=datetime(2026, 3, 7, 15, 0),
        )
        db_session.add(streak)
        db_session.commit()

        backfill_streak_history(db_session, streak)
        dates = {c.check_date for c in streak.checkins}
        assert dates == {date(2026, 3, 4), date(2026, 3, 5), date(2026, 3, 6)}
        assert streak.total_checkins == 3

    def test_future_created_at_never_exceeds_logical_today(self, db_session, monkeypatch):
        """Even if created_at is ahead of the current logical day (clock skew or
        cutoff increase), backfill must never insert a check-in for logical today."""
        utc_now = datetime(2026, 3, 10, 0, 30, tzinfo=UTC)
        self._pin_clock(monkeypatch, "America/Santiago", utc_now)
        assert get_logical_today() == date(2026, 3, 9)

        streak = PersonalStreak(
            name="skewed streak",
            start_date=date(2026, 3, 6),
            created_at=datetime(2026, 3, 12, 12, 0),
        )
        db_session.add(streak)
        db_session.commit()

        backfill_streak_history(db_session, streak)
        dates = {c.check_date for c in streak.checkins}
        assert dates == {date(2026, 3, 6), date(2026, 3, 7), date(2026, 3, 8)}
        assert streak.total_checkins == 3

    def test_utc_to_logical_day_handles_naive_and_aware_offsets(self, monkeypatch):
        """Helper treats naive datetimes as UTC and respects non-UTC aware offsets."""
        monkeypatch.setattr(settings, "user_timezone", "America/Santiago")
        monkeypatch.setattr(settings, "ritual_day_cutoff_hour", 4)

        naive_utc = datetime(2026, 3, 10, 0, 30)
        aware_utc = datetime(2026, 3, 10, 0, 30, tzinfo=UTC)
        aware_local = datetime(2026, 3, 9, 21, 30, tzinfo=ZoneInfo("America/Santiago"))

        assert utc_to_logical_day(naive_utc) == date(2026, 3, 9)
        assert utc_to_logical_day(aware_utc) == date(2026, 3, 9)
        assert utc_to_logical_day(aware_local) == date(2026, 3, 9)


if __name__ == "__main__":
    unittest.main()
