"""Check-then-insert unique races (#2139).

Every upsert path that selects-then-inserts under a unique constraint must
translate a lost insert race into re-reading/updating the winner — not an
IntegrityError surfacing as a 500.

The single-session tests simulate the race window deterministically by
monkeypatching the pre-read to return a stale "row not there yet" answer
while the real constraint-conflicting row is already committed; the insert
then hits the actual unique constraint and exercises the recovery path.
"""

from datetime import datetime, time, timedelta

import models  # noqa: F401 — register every table on Base.metadata
from models.gamification import StreakRecord, UserStats
from models.mood_entry import MoodEntry
from models.personal_streaks import PersonalStreak, StreakCheckIn
from repositories import StreakRecordRepository, UserStatsRepository
from services import mood_service, personal_streak_service
from services.gamification_engine import process_event
from services.timezone_utils import get_logical_today
from sqlalchemy.orm import Query


def _stale_first(model, misses: int = 1):
    """``Query.first`` wrapper returning ``None`` for the first ``misses``
    reads of ``model`` — the racing peer's row "wasn't committed yet"."""

    calls = {"n": 0}
    real_first = Query.first

    def stale_first(self):
        entity = self.column_descriptions[0].get("entity") if self.column_descriptions else None
        if entity is model:
            calls["n"] += 1
            if calls["n"] <= misses:
                return None
        return real_first(self)

    return stale_first


class TestUserStatsGetOrCreate:
    def test_recovers_from_insert_race(self, db_session, monkeypatch):
        """Two concurrent first-ever events: the loser re-reads the winner."""
        winner = UserStatsRepository(db_session).get_or_create()
        db_session.commit()

        monkeypatch.setattr(Query, "first", _stale_first(UserStats))
        stats = UserStatsRepository(db_session).get_or_create()

        assert stats.id == winner.id
        assert db_session.query(UserStats).count() == 1


class TestMoodUpsert:
    def test_double_submit_folds_into_winner(self, db_session, monkeypatch):
        """A raced insert under uq_mood_entry_user_date updates the winner."""
        winner = mood_service.create_or_update_mood(db_session, 1, 3, "first")

        monkeypatch.setattr(Query, "first", _stale_first(MoodEntry))
        entry = mood_service.create_or_update_mood(db_session, 1, 5, "second")

        assert entry.id == winner.id
        assert entry.score == 5
        assert entry.note == "second"
        assert db_session.query(MoodEntry).filter_by(user_id=1).count() == 1


class TestSystemStreak:
    def test_ensure_system_streak_recovers(self, db_session, monkeypatch):
        """A raced create under uq_personal_streaks_system_key re-reads."""
        winner = personal_streak_service.ensure_system_streak(
            db_session, personal_streak_service.DAILY_RITUAL_SYSTEM_KEY
        )

        monkeypatch.setattr(Query, "first", _stale_first(PersonalStreak))
        streak = personal_streak_service.ensure_system_streak(
            db_session, personal_streak_service.DAILY_RITUAL_SYSTEM_KEY
        )

        assert streak.id == winner.id
        assert db_session.query(PersonalStreak).filter_by(system_key="daily_ritual").count() == 1

    def test_record_system_checkin_folds_into_winner(self, db_session, monkeypatch):
        """A raced check-in under uq_streak_checkin_date updates the winner
        and does not double-count total_checkins."""
        key = personal_streak_service.DAILY_RITUAL_SYSTEM_KEY
        streak = personal_streak_service.ensure_system_streak(db_session, key)
        today = get_logical_today()
        personal_streak_service.record_system_checkin(db_session, key, today, note="first")

        monkeypatch.setattr(Query, "first", _stale_first(StreakCheckIn))
        result = personal_streak_service.record_system_checkin(db_session, key, today, note="second", mood=4)

        checkins = db_session.query(StreakCheckIn).filter_by(streak_id=streak.id, check_date=today).all()
        assert len(checkins) == 1
        assert checkins[0].note == "second"
        assert checkins[0].mood == 4
        assert result.total_checkins == 1

    def test_backfill_recovers_from_raced_checkin(self, db_session):
        """A check-in landing mid-backfill under uq_streak_checkin_date
        triggers the drop-and-retry path instead of a 500."""
        today = get_logical_today()
        # Pinned: between midnight and the day cutoff, now() is already the next
        # calendar day and the backfill would include the logical today.
        streak = PersonalStreak(
            name="backfill race",
            start_date=today - timedelta(days=3),
            created_at=datetime.combine(today, time(12)),
        )
        db_session.add(streak)
        db_session.commit()

        # Freeze the stale check-ins view the backfill computes from, then
        # let a "racing" row land inside the same transaction before the
        # executemany INSERT runs (autoflush writes it first).
        assert {c.check_date for c in streak.checkins} == set()
        db_session.add(StreakCheckIn(streak_id=streak.id, check_date=today - timedelta(days=2)))

        personal_streak_service.backfill_streak_history(db_session, streak)

        dates = {c.check_date for c in streak.checkins}
        assert dates == {today - timedelta(days=n) for n in (1, 2, 3)}
        assert streak.total_checkins == 3


class TestStreakRecordInsert:
    def test_process_event_recovers_from_raced_day_row(self, db_session, monkeypatch):
        """A racing peer's StreakRecord insert between our read and our
        flush: the unique activity_date constraint fires and the award
        still completes instead of 500ing."""
        today = get_logical_today()
        db_session.add(UserStats(id=1, total_xp=0, current_streak=0, last_activity_date=today - timedelta(days=1)))
        db_session.add(StreakRecord(activity_date=today, xp_earned=10))
        db_session.commit()

        calls = {"n": 0}
        real_get_today = StreakRecordRepository.get_today

        def stale_get_today(self, user_id: int = 1):
            calls["n"] += 1
            if calls["n"] == 1:
                return None  # the peer's row was not visible yet
            return real_get_today(self, user_id)

        monkeypatch.setattr(StreakRecordRepository, "get_today", stale_get_today)

        result = process_event(db_session, "note_created", {"content_length": 80})

        assert result.xp_awarded == 10  # event XP only — the bonus stays single-paid
        assert db_session.query(StreakRecord).filter_by(activity_date=today).count() == 1
