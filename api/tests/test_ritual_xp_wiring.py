"""Ritual XP + streak wiring tests (#1816 wiring, epic #1807).

Covers the endpoint/service-side wiring on top of ``award_ritual_event()``:
once-per-ritual-day dedup, the <10min ``ritual_startup_fast`` bonus, no XP
on skip, ``ritual_day_closed`` on manual close only, primary-goal completion
XP, and streak-milestone awards (exercised through stubbed #1815 helpers —
the real ``record_system_checkin`` is a guarded import until that PR lands).
"""

from datetime import UTC, datetime, timedelta

from models.daily_session import DailySession
from models.gamification import XPEvent
from models.goal import Goal, GoalState
from services import ritual_service
from services.timezone_utils import get_ritual_day

USER = 1


def _today():
    return get_ritual_day()


def _goal(db_session, title="G", state=GoalState.ACTIVE) -> Goal:
    goal = Goal(title=title, state=state)
    db_session.add(goal)
    db_session.commit()
    return goal


def _xp_events(db_session, event_type: str) -> list[XPEvent]:
    events: list[XPEvent] = db_session.query(XPEvent).filter(XPEvent.event_type == event_type).all()
    return events


def _xp_count(db_session, event_type: str) -> int:
    return len(_xp_events(db_session, event_type))


def _start_session_at(db_session, started_at: datetime) -> DailySession:
    """Seed today's session mid-startup, as if record_step ran at started_at."""
    session = ritual_service.get_or_create_session(db_session, USER, _today())
    session.startup_status = "in_progress"
    session.startup_started_at = started_at
    db_session.commit()
    return session


class TestStartupCompletedXp:
    def test_complete_awards_startup_xp(self, db_session):
        goal = _goal(db_session)
        ritual_service.complete_startup(db_session, USER, goal.id, [], [])
        events = _xp_events(db_session, "ritual_startup_completed")
        assert len(events) == 1
        assert events[0].xp == 10
        assert events[0].dedup_key == f"ritual:{USER}:{_today().isoformat()}:ritual_startup_completed"

    def test_complete_is_deduped_per_day(self, db_session):
        goal = _goal(db_session)
        ritual_service.complete_startup(db_session, USER, goal.id, [], [])
        other = _goal(db_session, title="Other")
        ritual_service.complete_startup(db_session, USER, other.id, [], [])
        assert _xp_count(db_session, "ritual_startup_completed") == 1

    def test_fast_bonus_under_threshold(self, db_session):
        _start_session_at(db_session, datetime.now(UTC) - timedelta(minutes=5))
        goal = _goal(db_session)
        ritual_service.complete_startup(db_session, USER, goal.id, [], [])
        assert _xp_count(db_session, "ritual_startup_fast") == 1
        assert _xp_events(db_session, "ritual_startup_fast")[0].xp == 5

    def test_fast_bonus_boundary_exact_threshold_not_awarded(self, db_session):
        # Boundary: elapsed == 10min is NOT "under 10 minutes".
        _start_session_at(db_session, datetime.now(UTC) - timedelta(minutes=10, seconds=1))
        goal = _goal(db_session)
        ritual_service.complete_startup(db_session, USER, goal.id, [], [])
        assert _xp_count(db_session, "ritual_startup_completed") == 1
        assert _xp_count(db_session, "ritual_startup_fast") == 0

    def test_fast_bonus_over_threshold_not_awarded(self, db_session):
        _start_session_at(db_session, datetime.now(UTC) - timedelta(minutes=30))
        goal = _goal(db_session)
        ritual_service.complete_startup(db_session, USER, goal.id, [], [])
        assert _xp_count(db_session, "ritual_startup_completed") == 1
        assert _xp_count(db_session, "ritual_startup_fast") == 0

    def test_skip_then_complete_still_awards_xp(self, db_session):
        goal = _goal(db_session)
        ritual_service.skip_startup(db_session, USER)
        ritual_service.complete_startup(db_session, USER, goal.id, [], [])
        assert _xp_count(db_session, "ritual_startup_completed") == 1


class TestSkipNoXp:
    def test_skip_awards_nothing(self, db_session):
        ritual_service.skip_startup(db_session, USER)
        ritual_events = db_session.query(XPEvent).filter(XPEvent.event_type.like("ritual_%")).all()
        assert ritual_events == []

    def test_skip_does_not_checkin(self, db_session, monkeypatch):
        calls = []

        def fake_checkin(db, system_key, day, **kwargs):
            calls.append((system_key, day))

        monkeypatch.setattr(ritual_service, "record_system_checkin", fake_checkin)
        ritual_service.skip_startup(db_session, USER)
        assert calls == []


class TestCloseXp:
    def test_manual_close_awards_day_closed(self, db_session):
        ritual_service.close_session(db_session, USER)
        events = _xp_events(db_session, "ritual_day_closed")
        assert len(events) == 1
        assert events[0].xp == 10

    def test_close_is_deduped_per_day(self, db_session):
        ritual_service.close_session(db_session, USER)
        ritual_service.close_session(db_session, USER, retro_line="again")
        assert _xp_count(db_session, "ritual_day_closed") == 1

    def test_auto_close_of_past_day_awards_nothing(self, db_session):
        past_day = _today() - timedelta(days=1)
        session = DailySession(user_id=USER, day=past_day, startup_status="completed")
        db_session.add(session)
        db_session.commit()
        ritual_service.close_session(db_session, USER, day=past_day)
        assert _xp_count(db_session, "ritual_day_closed") == 0


class TestPrimaryCompletionXp:
    def _completed_session_with_primary(self, db_session) -> Goal:
        primary = _goal(db_session, title="Primary")
        ritual_service.complete_startup(db_session, USER, primary.id, [], [])
        return primary

    def test_primary_goal_completion_awards_xp(self, db_session):
        primary = self._completed_session_with_primary(db_session)
        ritual_service.award_primary_completion(db_session, goal_id=primary.id)
        events = _xp_events(db_session, "ritual_primary_completed")
        assert len(events) == 1
        assert events[0].xp == 40

    def test_primary_award_is_deduped(self, db_session):
        primary = self._completed_session_with_primary(db_session)
        ritual_service.award_primary_completion(db_session, goal_id=primary.id)
        ritual_service.award_primary_completion(db_session, goal_id=primary.id)
        assert _xp_count(db_session, "ritual_primary_completed") == 1

    def test_non_primary_goal_awards_nothing(self, db_session):
        self._completed_session_with_primary(db_session)
        other = _goal(db_session, title="Other")
        ritual_service.award_primary_completion(db_session, goal_id=other.id)
        assert _xp_count(db_session, "ritual_primary_completed") == 0

    def test_no_completed_startup_awards_nothing(self, db_session):
        goal = _goal(db_session)
        ritual_service.award_primary_completion(db_session, goal_id=goal.id)
        assert _xp_count(db_session, "ritual_primary_completed") == 0

    def test_complete_goal_endpoint_wires_primary_xp(self, client, db_session):
        primary = self._completed_session_with_primary(db_session)
        resp = client.post(f"/goals/{primary.id}/complete")
        assert resp.status_code == 200
        assert _xp_count(db_session, "ritual_primary_completed") == 1


class TestPlanModeXp:
    """#2510: open-mode startups pay the same completion XP; the primary
    award only exists once a real plan is committed."""

    def _open_session(self, db_session) -> None:
        ritual_service.complete_startup(db_session, USER, None, [], [], plan_mode="open")

    def test_open_completion_awards_startup_xp(self, db_session):
        self._open_session(db_session)
        assert _xp_count(db_session, "ritual_startup_completed") == 1

    def test_open_completion_pays_fast_bonus(self, db_session):
        _start_session_at(db_session, datetime.now(UTC) - timedelta(minutes=3))
        self._open_session(db_session)
        assert _xp_count(db_session, "ritual_startup_fast") == 1

    def test_open_session_without_primary_never_pays_primary_xp(self, db_session):
        self._open_session(db_session)
        goal = _goal(db_session)
        ritual_service.award_primary_completion(db_session, goal_id=goal.id)
        assert _xp_count(db_session, "ritual_primary_completed") == 0

    def test_primary_xp_fires_after_commit(self, db_session):
        self._open_session(db_session)
        primary = _goal(db_session, title="Late primary")
        ritual_service.commit_plan(db_session, USER, primary.id, [], [])
        ritual_service.award_primary_completion(db_session, goal_id=primary.id)
        events = _xp_events(db_session, "ritual_primary_completed")
        assert len(events) == 1
        assert events[0].xp == 40

    def test_commit_plan_itself_pays_nothing(self, db_session):
        """Economy (#1828): no new planning-side award — the day's planning
        XP is already saturated at ritual_primary_completed's value."""
        self._open_session(db_session)
        before = db_session.query(XPEvent).filter(XPEvent.event_type.like("ritual_%")).count()
        primary = _goal(db_session, title="Primary")
        ritual_service.commit_plan(db_session, USER, primary.id, [], [])
        after = db_session.query(XPEvent).filter(XPEvent.event_type.like("ritual_%")).count()
        assert after == before

    def test_startup_xp_deduped_across_open_and_commit(self, db_session):
        """Dedup keys are per ritual day regardless of mode: open completion,
        plan commit and replays collapse the startup awards to one each."""
        self._open_session(db_session)
        primary = _goal(db_session)
        ritual_service.commit_plan(db_session, USER, primary.id, [], [])
        ritual_service.commit_plan(db_session, USER, primary.id, [], [])
        assert _xp_count(db_session, "ritual_startup_completed") == 1


class TestStreakMilestones:
    """Milestones ride on the #1815 system streak; until it merges the
    helper imports are guarded — stub them to exercise the wiring."""

    def _stub_checkin(self, monkeypatch, current_streak: int):
        class _FakeStreak:
            checkins: list = []

        monkeypatch.setattr(
            ritual_service,
            "record_system_checkin",
            lambda db, key, day, **_kw: _FakeStreak(),
        )
        monkeypatch.setattr(
            ritual_service,
            "compute_system_streak",
            lambda dates: (current_streak, current_streak),
        )

    def test_milestone_7_awarded(self, db_session, monkeypatch):
        self._stub_checkin(monkeypatch, 7)
        goal = _goal(db_session)
        ritual_service.complete_startup(db_session, USER, goal.id, [], [])
        assert _xp_count(db_session, "ritual_streak_milestone_7") == 1
        assert _xp_events(db_session, "ritual_streak_milestone_7")[0].xp == 100

    def test_all_reached_milestones_awarded(self, db_session, monkeypatch):
        self._stub_checkin(monkeypatch, 30)
        goal = _goal(db_session)
        ritual_service.complete_startup(db_session, USER, goal.id, [], [])
        assert _xp_count(db_session, "ritual_streak_milestone_7") == 1
        assert _xp_count(db_session, "ritual_streak_milestone_30") == 1
        assert _xp_count(db_session, "ritual_streak_milestone_100") == 0

    def test_below_milestone_awards_nothing(self, db_session, monkeypatch):
        self._stub_checkin(monkeypatch, 6)
        goal = _goal(db_session)
        ritual_service.complete_startup(db_session, USER, goal.id, [], [])
        milestone_events = db_session.query(XPEvent).filter(XPEvent.event_type.like("ritual_streak_milestone_%")).all()
        assert milestone_events == []

    def test_milestone_365_awarded_without_crash(self, db_session, monkeypatch):
        """Day 365 must not 500: the event type and XP entry exist (#1807)."""
        self._stub_checkin(monkeypatch, 365)
        goal = _goal(db_session)
        ritual_service.complete_startup(db_session, USER, goal.id, [], [])
        for milestone in (7, 30, 100, 365):
            events = _xp_events(db_session, f"ritual_streak_milestone_{milestone}")
            assert len(events) == 1, milestone
            assert events[0].xp == 100

    def test_milestone_pays_once_across_days(self, db_session, monkeypatch):
        """A streak sitting at/above a milestone pays it on the crossing day
        only — not again every following day (#1807)."""
        self._stub_checkin(monkeypatch, 30)
        today = _today()
        ritual_service._checkin_ritual_streak(db_session, USER, today)
        ritual_service._checkin_ritual_streak(db_session, USER, today + timedelta(days=1))
        ritual_service._checkin_ritual_streak(db_session, USER, today + timedelta(days=2))
        assert _xp_count(db_session, "ritual_streak_milestone_7") == 1
        assert _xp_count(db_session, "ritual_streak_milestone_30") == 1

    def test_milestone_already_in_ledger_is_not_repaid(self, db_session, monkeypatch):
        """A milestone already present in xp_events (paid on an earlier day,
        possibly before this logic shipped) is never granted again."""
        db_session.add(
            XPEvent(
                event_type="ritual_streak_milestone_7",
                xp=100,
                dedup_key="ritual:2020-01-01:ritual_streak_milestone_7",
            )
        )
        db_session.commit()
        self._stub_checkin(monkeypatch, 30)
        ritual_service._checkin_ritual_streak(db_session, USER, _today())
        assert _xp_count(db_session, "ritual_streak_milestone_7") == 1
        # Milestones not yet in the ledger still pay once.
        assert _xp_count(db_session, "ritual_streak_milestone_30") == 1

    def test_checkin_called_with_ritual_day_and_key(self, db_session, monkeypatch):
        calls = []

        class _FakeStreak:
            checkins: list = []

        def fake_checkin(db, system_key, day, **_kw):
            calls.append((system_key, day))
            return _FakeStreak()

        monkeypatch.setattr(ritual_service, "record_system_checkin", fake_checkin)
        monkeypatch.setattr(ritual_service, "compute_system_streak", lambda dates: (1, 1))
        goal = _goal(db_session)
        ritual_service.complete_startup(db_session, USER, goal.id, [], [])
        assert calls == [(ritual_service.DAILY_RITUAL_SYSTEM_KEY, _today())]

    def test_without_1815_helpers_checkin_is_noop(self, db_session, monkeypatch):
        """Pre-#1815 fallback: no streak helpers → no crash, XP still awards."""
        monkeypatch.setattr(ritual_service, "record_system_checkin", None)
        monkeypatch.setattr(ritual_service, "compute_system_streak", None)
        goal = _goal(db_session)
        ritual_service.complete_startup(db_session, USER, goal.id, [], [])
        assert _xp_count(db_session, "ritual_startup_completed") == 1
