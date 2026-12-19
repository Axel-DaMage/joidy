"""Logical-day boundary tests (#1818).

One definition of "today" across gamification (XP dedup, global streak,
``daily_activity``), personal streaks, mood entries, the ritual and the daily
note: the cutoff-aware logical day (``get_logical_today``, default 04:00).

Covers the acceptance criteria of #1818:
- activity at 02:00 counts for the previous logical day, activity at 05:00
  for the new one — for XP, streaks, mood and streak check-ins alike;
- the cutoff is configurable;
- the switch-over regression: rows written by the old midnight boundary must
  never produce a duplicate ``daily_activity`` award or a broken streak.
"""

from datetime import UTC, date, datetime, timedelta

import pytest
from config import settings
from models.gamification import StreakRecord, UserStats, XPEvent
from models.mood_entry import MoodEntry
from models.personal_streaks import StreakCheckIn
from services import gamification_engine as ge
from services.mood_service import create_or_update_mood, get_today_mood
from services.timezone_utils import get_logical_today, get_ritual_day
from sqlalchemy.orm import Session

# Fixed wall-clock moments used across the suite (all UTC).
MAR9 = date(2026, 3, 9)
MAR10 = date(2026, 3, 10)
MAR11 = date(2026, 3, 11)


@pytest.fixture
def pin_time(monkeypatch):
    """Pin ``get_local_now`` so every logical-day consumer sees a fixed moment.

    All migrated modules import ``get_logical_today``/``get_ritual_day`` from
    ``services.timezone_utils``, whose internals resolve ``get_local_now`` in
    the module globals at call time — patching it there pins XP, streaks,
    mood, check-ins and the ritual in one shot. The timezone and cutoff are
    pinned too so the tests are hermetic against xdist worker ordering.
    """
    monkeypatch.setattr(settings, "user_timezone", "UTC")
    monkeypatch.setattr(settings, "ritual_day_cutoff_hour", 4)

    def _pin(moment: datetime) -> None:
        monkeypatch.setattr("services.timezone_utils.get_local_now", lambda: moment)

    return _pin


def _at(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=UTC)


def _stats(db: Session) -> UserStats:
    stats = db.query(UserStats).first()
    assert stats is not None
    return stats


def _xp_events(db: Session, event_type: str) -> list[XPEvent]:
    return db.query(XPEvent).filter(XPEvent.event_type == event_type).all()


class TestLogicalTodayHelper:
    def test_before_cutoff_is_previous_day(self, pin_time):
        pin_time(_at(MAR10, 2, 0))
        assert get_logical_today() == MAR9

    def test_after_cutoff_is_new_day(self, pin_time):
        pin_time(_at(MAR10, 5, 0))
        assert get_logical_today() == MAR10

    def test_ritual_day_is_the_same_definition(self, pin_time):
        """The ritual day and the global logical day are one definition (#1818)."""
        pin_time(_at(MAR10, 2, 0))
        assert get_ritual_day() == get_logical_today() == MAR9
        pin_time(_at(MAR10, 5, 0))
        assert get_ritual_day() == get_logical_today() == MAR10

    def test_cutoff_configurable(self, pin_time, monkeypatch):
        monkeypatch.setattr(settings, "ritual_day_cutoff_hour", 6)
        pin_time(_at(MAR10, 5, 0))
        assert get_logical_today() == MAR9
        monkeypatch.setattr(settings, "ritual_day_cutoff_hour", 0)
        assert get_logical_today() == MAR10  # cutoff 0 = plain local midnight


class TestGamificationLogicalDay:
    def test_activity_before_cutoff_counts_for_previous_day(self, db_session, pin_time):
        pin_time(_at(MAR10, 2, 0))
        ge.process_event(db_session, "note_created")
        stats = _stats(db_session)
        assert stats.last_activity_date == MAR9
        record = db_session.query(StreakRecord).filter(StreakRecord.activity_date == MAR9).first()
        assert record is not None

    def test_activity_after_cutoff_counts_for_new_day(self, db_session, pin_time):
        pin_time(_at(MAR10, 5, 0))
        ge.process_event(db_session, "note_created")
        assert _stats(db_session).last_activity_date == MAR10

    def _expected_note_xp(self, db_session, day) -> int:
        """Weighted note_created XP the engine would award on ``day``.

        Within-day effort weighting (#1828) counts prior same-type awards in
        the logical-day window — which only contains the just-written row when
        the wall clock happens to fall inside the pinned window, so compute
        the expectation instead of assuming a flat 10.
        """
        cfg = ge.get_economy_config(db_session)
        occurrence = max(1, ge._same_type_count_today(db_session, "note_created", day))
        return ge.weighted_xp(10, occurrence, cfg.decay_factor, cfg.decay_free_after)

    def test_midnight_crossing_stays_in_same_logical_day(self, db_session, pin_time):
        """The core fix: 23:30 and 01:30 are ONE day — no duplicate daily XP."""
        pin_time(_at(MAR9, 23, 30))
        first = ge.process_event(db_session, "note_created")
        # First activity of the logical day: note XP + daily_activity bonus.
        assert first.xp_awarded == self._expected_note_xp(db_session, MAR9) + 15

        pin_time(_at(MAR10, 1, 30))  # past midnight, same logical day
        second = ge.process_event(db_session, "note_created")
        assert second.xp_awarded == self._expected_note_xp(db_session, MAR9)  # no second daily bonus
        stats = _stats(db_session)
        assert stats.current_streak == 1
        assert stats.last_activity_date == MAR9
        assert len(_xp_events(db_session, "daily_activity")) == 1

    def test_day_rolls_over_at_cutoff(self, db_session, pin_time):
        pin_time(_at(MAR9, 23, 30))
        ge.process_event(db_session, "note_created")

        pin_time(_at(MAR10, 4, 30))  # past the 04:00 cutoff → new logical day
        result = ge.process_event(db_session, "note_created")
        # Daily bonus again, exactly once; the note XP itself is what the
        # weighting engine yields for this logical day.
        assert result.xp_awarded == self._expected_note_xp(db_session, MAR10) + 15
        stats = _stats(db_session)
        assert stats.current_streak == 2  # consecutive logical days
        assert stats.last_activity_date == MAR10
        assert len(_xp_events(db_session, "daily_activity")) == 2

    def test_cutoff_configurable_in_engine(self, db_session, pin_time, monkeypatch):
        monkeypatch.setattr(settings, "ritual_day_cutoff_hour", 6)
        pin_time(_at(MAR10, 5, 0))
        ge.process_event(db_session, "note_created")
        assert _stats(db_session).last_activity_date == MAR9

    def test_cutoff_zero_is_midnight_behavior(self, db_session, pin_time, monkeypatch):
        monkeypatch.setattr(settings, "ritual_day_cutoff_hour", 0)
        pin_time(_at(MAR10, 2, 0))
        ge.process_event(db_session, "note_created")
        assert _stats(db_session).last_activity_date == MAR10


class TestSwitchoverRegression:
    """Regression tests for the #1818 acceptance criterion: no streak break or
    duplicate ``daily_activity`` XP on the day the change ships.

    Rows written before the deploy used the midnight boundary: activity at
    00:30 was stored under the NEW calendar date, which the logical day now
    sees as a future-dated row inside the 00:00–04:00 window.
    """

    def _seed_predeploy_state(self, db) -> UserStats:
        """State the old engine would have written at 00:30 on March 10."""
        stats = ge._get_or_create_stats(db)
        stats.current_streak = 4
        stats.longest_streak = 4
        stats.total_xp = 100
        stats.last_activity_date = MAR10  # midnight-boundary date
        db.add(StreakRecord(activity_date=MAR10, xp_earned=25))
        db.commit()
        return stats

    def test_no_duplicate_daily_xp_no_streak_break(self, db_session, pin_time):
        self._seed_predeploy_state(db_session)

        # Post-deploy, same night at 02:00 — the logical day is still MAR9,
        # so the stored MAR10 sits in the logical "future".
        pin_time(_at(MAR10, 2, 0))
        result = ge.process_event(db_session, "note_created")
        assert result.xp_awarded == 10  # note XP only — no second daily bonus
        stats = _stats(db_session)
        assert stats.current_streak == 4  # streak neither reset nor bumped
        assert stats.last_activity_date == MAR10  # future-dated row preserved
        assert len(_xp_events(db_session, "daily_activity")) == 0
        # No StreakRecord back-written for the logical day either.
        assert db_session.query(StreakRecord).filter(StreakRecord.activity_date == MAR9).first() is None

        # The daily_activity event itself must be a no-op in this window.
        assert ge.process_event(db_session, "daily_activity").xp_awarded == 0
        assert len(_xp_events(db_session, "daily_activity")) == 0

    def test_same_day_after_cutoff_still_no_duplicate(self, db_session, pin_time):
        self._seed_predeploy_state(db_session)
        pin_time(_at(MAR10, 5, 0))  # logical day IS MAR10 — matches the row
        assert ge.process_event(db_session, "daily_activity").xp_awarded == 0
        assert _stats(db_session).current_streak == 4

    def test_next_logical_day_resumes_normal_streak(self, db_session, pin_time):
        self._seed_predeploy_state(db_session)
        pin_time(_at(MAR11, 5, 0))  # logical MAR11 — one day after the row
        result = ge.process_event(db_session, "note_created")
        stats = _stats(db_session)
        assert stats.current_streak == 5  # consecutive — no lost streak day
        assert stats.last_activity_date == MAR11
        assert result.xp_awarded == 10 + 15  # daily bonus, exactly once
        assert len(_xp_events(db_session, "daily_activity")) == 1

    def test_normal_grace_period_unaffected(self, db_session, pin_time):
        """Outside the transition window the grace period behaves as before."""
        stats = ge._get_or_create_stats(db_session)
        stats.current_streak = 5
        stats.last_activity_date = MAR9
        db_session.commit()
        pin_time(_at(MAR11, 12, 0))  # logical MAR11 — one missed day (MAR10)
        ge.process_event(db_session, "note_created")
        assert _stats(db_session).current_streak == 5  # grace: preserved, not incremented

        stats2 = ge._get_or_create_stats(db_session)
        stats2.last_activity_date = MAR9 - timedelta(days=2)  # gap beyond grace
        db_session.commit()
        ge.process_event(db_session, "note_created")
        assert _stats(db_session).current_streak == 1  # broken as before


class TestMoodLogicalDay:
    def test_checkin_before_cutoff_belongs_to_previous_day(self, db_session, pin_time):
        pin_time(_at(MAR10, 2, 0))
        entry = create_or_update_mood(db_session, user_id=1, score=4)
        assert entry.entry_date == MAR9

    def test_checkin_after_cutoff_belongs_to_new_day(self, db_session, pin_time):
        pin_time(_at(MAR10, 5, 0))
        entry = create_or_update_mood(db_session, user_id=1, score=4)
        assert entry.entry_date == MAR10

    def test_upsert_across_midnight_same_logical_day(self, db_session, pin_time):
        """23:30 and 02:00 are the same logical day — one mood row, updated."""
        pin_time(_at(MAR9, 23, 30))
        create_or_update_mood(db_session, user_id=1, score=2, note="meh")
        pin_time(_at(MAR10, 2, 0))
        entry = create_or_update_mood(db_session, user_id=1, score=5, note="better")
        assert entry.entry_date == MAR9
        count = db_session.query(MoodEntry).filter(MoodEntry.user_id == 1).count()
        assert count == 1
        assert entry.score == 5
        assert get_today_mood(db_session, user_id=1).entry_date == MAR9

    def test_cutoff_configurable_in_mood(self, db_session, pin_time, monkeypatch):
        monkeypatch.setattr(settings, "ritual_day_cutoff_hour", 1)
        pin_time(_at(MAR10, 2, 0))
        entry = create_or_update_mood(db_session, user_id=1, score=3)
        assert entry.entry_date == MAR10  # with cutoff 01:00, 02:00 is the new day


class TestPersonalStreakLogicalDay:
    def test_checkin_defaults_to_logical_day_before_cutoff(self, client, db_session, pin_time):
        pin_time(_at(MAR10, 2, 0))
        create = client.post("/personal-streaks/", json={"name": "Night Owl"})
        streak_id = create.json()["id"]
        response = client.post(f"/personal-streaks/{streak_id}/checkin", json={"note": "late"})
        assert response.status_code == 200
        checkin = db_session.query(StreakCheckIn).filter(StreakCheckIn.streak_id == streak_id).one()
        assert checkin.check_date == MAR9

    def test_checkin_defaults_to_logical_day_after_cutoff(self, client, db_session, pin_time):
        pin_time(_at(MAR10, 5, 0))
        create = client.post("/personal-streaks/", json={"name": "Early Bird"})
        streak_id = create.json()["id"]
        response = client.post(f"/personal-streaks/{streak_id}/checkin", json={})
        assert response.status_code == 200
        checkin = db_session.query(StreakCheckIn).filter(StreakCheckIn.streak_id == streak_id).one()
        assert checkin.check_date == MAR10

    def test_undo_checkin_targets_logical_day(self, client, db_session, pin_time):
        pin_time(_at(MAR9, 23, 30))
        create = client.post("/personal-streaks/", json={"name": "Undo Me"})
        streak_id = create.json()["id"]
        client.post(f"/personal-streaks/{streak_id}/checkin", json={})
        assert db_session.query(StreakCheckIn).filter(StreakCheckIn.streak_id == streak_id).count() == 1

        # Past midnight but same logical day — undo still finds the check-in.
        pin_time(_at(MAR10, 2, 0))
        response = client.delete(f"/personal-streaks/{streak_id}/checkin")
        assert response.status_code == 200
        assert db_session.query(StreakCheckIn).filter(StreakCheckIn.streak_id == streak_id).count() == 0

    def test_streak_derivation_counts_logical_today(self, client, pin_time):
        """A check-in dated with the logical day counts as current at 02:00."""
        pin_time(_at(MAR10, 2, 0))
        create = client.post("/personal-streaks/", json={"name": "Derived"})
        streak_id = create.json()["id"]
        # Explicit browser-style dates for the last three logical days.
        for day in (MAR9, MAR9 - timedelta(days=1), MAR9 - timedelta(days=2)):
            client.post(f"/personal-streaks/{streak_id}/checkin", json={"check_date": day.isoformat()})
        data = client.get("/personal-streaks/").json()
        streak = next(s for s in data if s["id"] == streak_id)
        assert streak["current_streak"] == 3
        assert streak["today_checked"] is True  # MAR9 IS today, logically
