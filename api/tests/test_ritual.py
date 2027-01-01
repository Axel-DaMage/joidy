"""Daily ritual session tests (#1808).

Covers the once-per-ritual-day invariants: lazy exactly-once creation
(unique constraint + upsert), step resume, idempotent complete/skip/close,
skipped → completed within the same ritual day, and the lazy/bulk auto-close
of stale sessions.
"""

import threading
from datetime import date, timedelta
from unittest.mock import patch

import pytest
from models.calendar_task import CalendarTask
from models.config import SystemConfig
from models.daily_session import DailySession
from models.goal import Goal, GoalState
from services import ritual_service
from services.exceptions import (
    RitualFutureDayCloseError,
    RitualPlanGoalNotFound,
    RitualPlanGoalNotPlannable,
    RitualPlanModeInvalid,
    RitualPlanPrimaryRequired,
    RitualPlanTaskNotFound,
    RitualSessionNotFound,
    RitualStartupNotCompleted,
)
from services.timezone_utils import get_ritual_day
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

USER = 1


def _today() -> date:
    return get_ritual_day()


def _seed_session(db_session, *, day: date, status: str = "completed", closed: bool = False) -> DailySession:
    """Insert a session row directly for a given ritual day."""
    from datetime import UTC, datetime

    session = DailySession(
        user_id=USER,
        day=day,
        startup_status=status,
        closed_at=datetime.now(UTC) if closed else None,
        close_mode="manual" if closed else None,
    )
    db_session.add(session)
    db_session.commit()
    return session


def _count_sessions(db_session) -> int:
    count: int = db_session.query(DailySession).filter(DailySession.user_id == USER).count()
    return count


class TestLazyCreation:
    def test_get_today_creates_pending_session(self, db_session):
        session, previous_open, ritual_day = ritual_service.get_today_state(db_session, USER)
        assert session.day == ritual_day == _today()
        assert session.startup_status == "pending"
        assert session.startup_step is None
        assert previous_open is None

    def test_get_today_is_idempotent(self, db_session):
        first, _, _ = ritual_service.get_today_state(db_session, USER)
        second, _, _ = ritual_service.get_today_state(db_session, USER)
        assert second.id == first.id
        assert _count_sessions(db_session) == 1


class TestExactlyOnce:
    @pytest.mark.real_commit
    def test_unique_constraint_blocks_duplicate_day(self, db_session):
        db_session.add(DailySession(user_id=USER, day=_today(), startup_status="pending"))
        db_session.commit()
        db_session.add(DailySession(user_id=USER, day=_today(), startup_status="pending"))
        with pytest.raises(IntegrityError):
            db_session.flush()
        db_session.rollback()

    def test_get_or_create_recovers_from_insert_race(self, db_session, monkeypatch):
        """A racing peer's insert wins between our SELECT and our flush: the
        unique constraint fires and we return the winner's row (#1808)."""
        existing = ritual_service.get_or_create_session(db_session, USER, _today())
        db_session.commit()

        calls = 0
        real_get = ritual_service._get_session

        def stale_first_read(db, user_id, day):
            nonlocal calls
            calls += 1
            if calls == 1:
                return None  # the peer's row was not visible yet
            return real_get(db, user_id, day)

        monkeypatch.setattr(ritual_service, "_get_session", stale_first_read)
        session = ritual_service.get_or_create_session(db_session, USER, _today())

        assert session.id == existing.id
        assert session.day == _today()
        assert _count_sessions(db_session) == 1

    def test_concurrent_creation_yields_one_row(self, tmp_path):
        """N devices hitting the lazy creation at once produce exactly one
        session row for the ritual day."""
        engine = create_engine(f"sqlite:///{tmp_path}/ritual.db")
        DailySession.__table__.create(engine)
        make_session = sessionmaker(bind=engine)

        barrier = threading.Barrier(4)
        errors: list[BaseException] = []
        ids: list[int] = []
        day = _today()

        def worker():
            try:
                barrier.wait(timeout=10)
                with make_session() as session:
                    row = ritual_service.get_or_create_session(session, USER, day)
                    session.commit()
                    ids.append(row.id)
            except BaseException as exc:  # noqa: BLE001 — collect and assert below
                errors.append(exc)

        threads = [threading.Thread(target=worker) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30)

        assert errors == []
        assert len(ids) == 4
        assert len(set(ids)) == 1
        with make_session() as check:
            assert check.query(DailySession).filter(DailySession.day == day).count() == 1


class TestRecordStep:
    def test_step_sets_in_progress_and_pointer(self, db_session):
        session = ritual_service.record_step(db_session, USER, "checkin")
        assert session.startup_status == "in_progress"
        assert session.startup_step == "checkin"
        assert session.startup_started_at is not None

    def test_step_resume_keeps_started_at(self, db_session):
        first = ritual_service.record_step(db_session, USER, "checkin")
        second = ritual_service.record_step(db_session, USER, "choose")
        assert second.startup_step == "choose"
        assert second.startup_started_at == first.startup_started_at

    def test_step_after_completed_is_noop(self, db_session):
        goal = Goal(title="Primary")
        db_session.add(goal)
        db_session.commit()
        ritual_service.complete_startup(db_session, USER, goal.id, [], [])
        session = ritual_service.record_step(db_session, USER, "checkin")
        assert session.startup_status == "completed"
        assert session.startup_step == "launch"

    def test_step_data_persists_checkin_payload(self, db_session):
        """The check-in step's energy rides in ``data`` → plan_json.checkin (#1809)."""
        session = ritual_service.record_step(db_session, USER, "empty", {"energy": 4})
        assert session.plan_json["checkin"] == {"energy": 4}

    def test_step_data_merges_across_calls(self, db_session):
        ritual_service.record_step(db_session, USER, "empty", {"energy": 3})
        session = ritual_service.record_step(db_session, USER, "choose", {"energy": 5})
        assert session.plan_json["checkin"]["energy"] == 5

    def test_step_without_data_leaves_checkin_untouched(self, db_session):
        ritual_service.record_step(db_session, USER, "empty", {"energy": 2})
        session = ritual_service.record_step(db_session, USER, "choose")
        assert session.plan_json["checkin"]["energy"] == 2

    def test_step_data_after_completed_is_noop(self, db_session):
        """A completed Startup is terminal — check-in data cannot land after."""
        goal = Goal(title="Primary")
        db_session.add(goal)
        db_session.commit()
        ritual_service.record_step(db_session, USER, "choose", {"energy": 3})
        ritual_service.complete_startup(db_session, USER, goal.id, [], [])
        session = ritual_service.record_step(db_session, USER, "checkin", {"energy": 5})
        assert session.plan_json["checkin"]["energy"] == 3

    def test_checkin_data_survives_completion(self, db_session):
        """complete_startup merges the plan over plan_json — the stored
        check-in payload is not wiped out (#1809 + #1814 daily note)."""
        goal = Goal(title="Primary")
        db_session.add(goal)
        db_session.commit()
        ritual_service.record_step(db_session, USER, "empty", {"energy": 4})
        session = ritual_service.complete_startup(db_session, USER, goal.id, [], [])
        assert session.plan_json["checkin"] == {"energy": 4}
        assert session.plan_json["primary_goal_id"] == goal.id


class TestSkipAndComplete:
    def _goal(self, db_session, title="G", state=GoalState.ACTIVE) -> Goal:
        goal = Goal(title=title, state=state)
        db_session.add(goal)
        db_session.commit()
        return goal

    def test_skip_marks_skipped(self, db_session):
        session = ritual_service.skip_startup(db_session, USER)
        assert session.startup_status == "skipped"
        assert session.skipped_at is not None

    def test_skip_is_idempotent(self, db_session):
        first = ritual_service.skip_startup(db_session, USER)
        second = ritual_service.skip_startup(db_session, USER)
        assert second.startup_status == "skipped"
        assert second.skipped_at == first.skipped_at

    def test_skip_then_step_resumes(self, db_session):
        ritual_service.skip_startup(db_session, USER)
        session = ritual_service.record_step(db_session, USER, "choose")
        assert session.startup_status == "in_progress"
        assert session.startup_step == "choose"
        # skipped_at is preserved — it records that the skip happened.
        assert session.skipped_at is not None

    def test_skipped_then_completed_same_day(self, db_session):
        goal = self._goal(db_session)
        ritual_service.skip_startup(db_session, USER)
        session = ritual_service.complete_startup(db_session, USER, goal.id, [], [])
        assert session.startup_status == "completed"
        assert session.startup_completed_at is not None
        assert session.plan_json["primary_goal_id"] == goal.id

    def test_complete_is_idempotent(self, db_session):
        goal = self._goal(db_session)
        first = ritual_service.complete_startup(db_session, USER, goal.id, [goal.id], [])
        assert first.plan_json["secondary_goal_ids"] == []  # primary deduped out
        # A second call — even with a different plan — leaves the day untouched.
        other = self._goal(db_session, title="Other")
        second = ritual_service.complete_startup(db_session, USER, other.id, [], [])
        assert second.startup_completed_at == first.startup_completed_at
        assert second.plan_json["primary_goal_id"] == goal.id

    def test_complete_stores_normalized_plan(self, db_session):
        p = self._goal(db_session, "P")
        s1 = self._goal(db_session, "S1")
        s2 = self._goal(db_session, "S2")
        session = ritual_service.complete_startup(db_session, USER, p.id, [s1.id, s2.id, s1.id], [])
        assert session.plan_json == {
            "plan_mode": "committed",
            "primary_goal_id": p.id,
            "secondary_goal_ids": [s1.id, s2.id],
            "light_task_ids": [],
        }

    def test_complete_rejects_missing_goal(self, db_session):
        with pytest.raises(RitualPlanGoalNotFound) as exc:
            ritual_service.complete_startup(db_session, USER, 999999, [], [])
        assert "999999" in exc.value.detail

    def test_complete_rejects_terminal_goal(self, db_session):
        goal = self._goal(db_session, "Done", state=GoalState.COMPLETED)
        with pytest.raises(RitualPlanGoalNotPlannable) as exc:
            ritual_service.complete_startup(db_session, USER, goal.id, [], [])
        assert "not plannable" in exc.value.detail

    def test_skip_after_completed_is_noop(self, db_session):
        goal = self._goal(db_session)
        ritual_service.complete_startup(db_session, USER, goal.id, [], [])
        session = ritual_service.skip_startup(db_session, USER)
        assert session.startup_status == "completed"
        assert session.skipped_at is None


class TestPlanMode:
    """``plan_mode`` — the #2510 orientation-first escape valve (epic #2514).

    ``committed`` keeps the pre-#2510 rule (primary required); ``open``
    completes the Startup without a primary, and ``commit_plan`` transitions
    the day ``open → committed`` later the same ritual day.
    """

    def _goal(self, db_session, title="G", state=GoalState.ACTIVE) -> Goal:
        goal = Goal(title=title, state=state)
        db_session.add(goal)
        db_session.commit()
        return goal

    def _light_task(self, db_session, title="T") -> CalendarTask:
        task = CalendarTask(title=title, date=_today())
        db_session.add(task)
        db_session.commit()
        return task

    # ── completing in open mode ──────────────────────────────────────────

    def test_open_mode_completes_without_primary(self, db_session):
        session = ritual_service.complete_startup(db_session, USER, None, [], [], plan_mode="open")
        assert session.startup_status == "completed"
        assert session.plan_json["plan_mode"] == "open"
        assert session.plan_json["primary_goal_id"] is None

    def test_open_mode_allows_secondaries_and_light_tasks(self, db_session):
        s1 = self._goal(db_session, "S1")
        s2 = self._goal(db_session, "S2")
        task = self._light_task(db_session)
        session = ritual_service.complete_startup(db_session, USER, None, [s1.id, s2.id], [task.id], plan_mode="open")
        assert session.plan_json["plan_mode"] == "open"
        assert session.plan_json["secondary_goal_ids"] == [s1.id, s2.id]
        assert session.plan_json["light_task_ids"] == [task.id]

    def test_open_mode_with_tentative_primary_stays_open(self, db_session):
        """A primary may ride along in open mode (e.g. the user already had
        one in mind) — the day still reports ``open`` until it is committed."""
        goal = self._goal(db_session)
        session = ritual_service.complete_startup(db_session, USER, goal.id, [], [], plan_mode="open")
        assert session.plan_json["plan_mode"] == "open"
        assert session.plan_json["primary_goal_id"] == goal.id

    def test_open_mode_still_validates_goal_refs(self, db_session):
        with pytest.raises(RitualPlanGoalNotFound):
            ritual_service.complete_startup(db_session, USER, None, [999999], [], plan_mode="open")
        terminal = self._goal(db_session, "Done", state=GoalState.COMPLETED)
        with pytest.raises(RitualPlanGoalNotPlannable):
            ritual_service.complete_startup(db_session, USER, None, [terminal.id], [], plan_mode="open")
        with pytest.raises(RitualPlanTaskNotFound):
            ritual_service.complete_startup(db_session, USER, None, [], [424242], plan_mode="open")

    # ── committed mode keeps the primary-required rule ───────────────────

    def test_committed_mode_requires_primary(self, db_session):
        with pytest.raises(RitualPlanPrimaryRequired):
            ritual_service.complete_startup(db_session, USER, None, [], [], plan_mode="committed")

    def test_default_mode_is_committed(self, db_session):
        """Omitting plan_mode keeps the original primary-required rule."""
        with pytest.raises(RitualPlanPrimaryRequired):
            ritual_service.complete_startup(db_session, USER, None, [], [])
        goal = self._goal(db_session)
        session = ritual_service.complete_startup(db_session, USER, goal.id, [], [])
        assert session.plan_json["plan_mode"] == "committed"

    def test_invalid_plan_mode_rejected(self, db_session):
        goal = self._goal(db_session)
        with pytest.raises(RitualPlanModeInvalid):
            ritual_service.complete_startup(db_session, USER, goal.id, [], [], plan_mode="decide-later")

    # ── commit_plan: the intraday open → committed transition ────────────

    def test_commit_plan_transitions_open_to_committed(self, db_session):
        ritual_service.complete_startup(db_session, USER, None, [], [], plan_mode="open")
        goal = self._goal(db_session)
        session = ritual_service.commit_plan(db_session, USER, goal.id, [], [])
        assert session.startup_status == "completed"
        assert session.plan_json["plan_mode"] == "committed"
        assert session.plan_json["primary_goal_id"] == goal.id

    def test_commit_plan_requires_primary(self, db_session):
        ritual_service.complete_startup(db_session, USER, None, [], [], plan_mode="open")
        with pytest.raises(RitualPlanPrimaryRequired):
            ritual_service.commit_plan(db_session, USER, None, [], [])

    def test_commit_plan_validates_refs(self, db_session):
        ritual_service.complete_startup(db_session, USER, None, [], [], plan_mode="open")
        with pytest.raises(RitualPlanGoalNotFound):
            ritual_service.commit_plan(db_session, USER, 999999, [], [])
        terminal = self._goal(db_session, "Done", state=GoalState.COMPLETED)
        with pytest.raises(RitualPlanGoalNotPlannable):
            ritual_service.commit_plan(db_session, USER, terminal.id, [], [])

    def test_commit_plan_before_completion_rejected(self, db_session):
        goal = self._goal(db_session)
        with pytest.raises(RitualStartupNotCompleted):
            ritual_service.commit_plan(db_session, USER, goal.id, [], [])
        ritual_service.record_step(db_session, USER, "choose")
        with pytest.raises(RitualStartupNotCompleted):
            ritual_service.commit_plan(db_session, USER, goal.id, [], [])

    def test_commit_plan_on_committed_session_is_noop(self, db_session):
        """A committed day is terminal — ``complete``-style idempotency:
        later plan calls (even with a different primary) leave it untouched."""
        first = self._goal(db_session, "First")
        ritual_service.complete_startup(db_session, USER, first.id, [], [])
        other = self._goal(db_session, "Other")
        session = ritual_service.commit_plan(db_session, USER, other.id, [], [])
        assert session.plan_json["plan_mode"] == "committed"
        assert session.plan_json["primary_goal_id"] == first.id

    def test_commit_plan_second_commit_is_noop(self, db_session):
        ritual_service.complete_startup(db_session, USER, None, [], [], plan_mode="open")
        first = self._goal(db_session, "First")
        ritual_service.commit_plan(db_session, USER, first.id, [], [])
        other = self._goal(db_session, "Other")
        session = ritual_service.commit_plan(db_session, USER, other.id, [], [])
        assert session.plan_json["primary_goal_id"] == first.id

    def test_commit_plan_preserves_checkin_data(self, db_session):
        ritual_service.record_step(db_session, USER, "empty", {"energy": 4})
        ritual_service.complete_startup(db_session, USER, None, [], [], plan_mode="open")
        goal = self._goal(db_session)
        session = ritual_service.commit_plan(db_session, USER, goal.id, [], [])
        assert session.plan_json["checkin"] == {"energy": 4}

    def test_open_completion_replay_keeps_open_mode(self, db_session):
        """A replayed ``complete`` after an open completion does not flip the
        mode — completed sessions are terminal."""
        ritual_service.complete_startup(db_session, USER, None, [], [], plan_mode="open")
        goal = self._goal(db_session)
        session = ritual_service.complete_startup(db_session, USER, goal.id, [], [], plan_mode="committed")
        assert session.plan_json["plan_mode"] == "open"
        assert session.plan_json["primary_goal_id"] is None

    # ── derived plan_mode for serialization ──────────────────────────────

    def test_session_plan_mode_none_before_plan(self, db_session):
        session = ritual_service.get_or_create_session(db_session, USER, _today())
        assert ritual_service.session_plan_mode(session) is None

    def test_session_plan_mode_legacy_row_is_committed(self, db_session):
        """Pre-#2510 rows have no plan_mode key but always required a
        primary → they derive as committed."""
        session = _seed_session(db_session, day=_today(), status="completed")
        session.plan_json = {"primary_goal_id": 1, "secondary_goal_ids": [], "light_task_ids": []}
        db_session.commit()
        assert ritual_service.session_plan_mode(session) == "committed"


class TestClose:
    def test_close_today_is_manual(self, db_session):
        session = ritual_service.close_session(db_session, USER)
        assert session.day == _today()
        assert session.closed_at is not None
        assert session.close_mode == "manual"

    def test_close_is_idempotent(self, db_session):
        first = ritual_service.close_session(db_session, USER)
        second = ritual_service.close_session(db_session, USER)
        assert second.closed_at == first.closed_at
        assert second.close_mode == "manual"

    def test_close_records_retro_and_carry_over(self, db_session):
        session = ritual_service.close_session(
            db_session,
            USER,
            retro_line="Shipped the plan",
            carry_over_goal_ids=[7, 7, 9],
            dropped_goal_ids=[3],
        )
        assert session.retro_line == "Shipped the plan"
        assert session.plan_json["carry_over_goal_ids"] == [7, 9]
        assert session.plan_json["dropped_goal_ids"] == [3]

    def test_close_past_day_is_auto(self, db_session):
        yesterday = _today() - timedelta(days=1)
        stale = _seed_session(db_session, day=yesterday, status="skipped")
        session = ritual_service.close_session(db_session, USER, day=yesterday)
        assert session.id == stale.id
        assert session.closed_at is not None
        assert session.close_mode == "auto"

    def test_close_future_day_rejected(self, db_session):
        with pytest.raises(RitualFutureDayCloseError) as exc:
            ritual_service.close_session(db_session, USER, day=_today() + timedelta(days=1))
        assert exc.value.detail == "Cannot close a future ritual day"

    def test_close_missing_past_day_404(self, db_session):
        with pytest.raises(RitualSessionNotFound) as exc:
            ritual_service.close_session(db_session, USER, day=_today() - timedelta(days=5))
        assert exc.value.detail == "No ritual session for that day"


class TestAutoClose:
    def test_stale_sessions_auto_closed_in_bulk(self, db_session):
        today = _today()
        old1 = _seed_session(db_session, day=today - timedelta(days=3), status="skipped")
        old2 = _seed_session(db_session, day=today - timedelta(days=2), status="completed")
        yesterday = _seed_session(db_session, day=today - timedelta(days=1), status="completed")

        _, previous_open, _ = ritual_service.get_today_state(db_session, USER)

        db_session.refresh(old1)
        db_session.refresh(old2)
        db_session.refresh(yesterday)
        # Older than yesterday → sealed in bulk, no prompt per missed day.
        assert old1.closed_at is not None and old1.close_mode == "auto"
        assert old2.closed_at is not None and old2.close_mode == "auto"
        # Yesterday stays open so the UI can resolve it in step 0.
        assert yesterday.closed_at is None
        assert previous_open is not None and previous_open.id == yesterday.id

    def test_closed_sessions_are_untouched(self, db_session):
        today = _today()
        already = _seed_session(db_session, day=today - timedelta(days=3), closed=True)
        original_closed_at = already.closed_at
        ritual_service.get_today_state(db_session, USER)
        db_session.refresh(already)
        assert already.closed_at == original_closed_at
        assert already.close_mode == "manual"

    def test_yesterday_open_drives_applicable_steps(self, db_session):
        today = _today()
        _seed_session(db_session, day=today - timedelta(days=1))
        _, previous_open, _ = ritual_service.get_today_state(db_session, USER)
        steps = ritual_service.applicable_steps(previous_open)
        assert steps[0] == "close_yesterday"

    def test_no_open_yesterday_drops_step_zero(self, db_session):
        ritual_service.get_today_state(db_session, USER)
        steps = ritual_service.applicable_steps(None)
        assert "close_yesterday" not in steps


class TestRouter:
    def test_get_today_shape(self, client):
        resp = client.get("/ritual/today")
        assert resp.status_code == 200
        body = resp.json()
        assert body["session"]["startup_status"] == "pending"
        assert body["ritual_day"] == _today().isoformat()
        assert body["cutoff_hour"] == 4
        assert body["yesterday_open"] is False
        assert body["previous_session"] is None
        assert "close_yesterday" not in body["steps"]

    def test_get_today_requires_auth(self, client_no_auth):
        assert client_no_auth.get("/ritual/today").status_code == 401

    def test_get_today_startup_lock_defaults_true(self, client):
        """Startup lock defaults to ON when no preference is stored (#1819)."""
        assert client.get("/ritual/today").json()["startup_lock_enabled"] is True

    def test_get_today_startup_lock_reads_stored_false(self, client, db_session):
        db_session.add(SystemConfig(key=ritual_service.STARTUP_LOCK_STORAGE_KEY, value="false"))
        db_session.commit()
        assert client.get("/ritual/today").json()["startup_lock_enabled"] is False

    def test_get_today_startup_lock_reads_stored_true(self, client, db_session):
        db_session.add(SystemConfig(key=ritual_service.STARTUP_LOCK_STORAGE_KEY, value="true"))
        db_session.commit()
        assert client.get("/ritual/today").json()["startup_lock_enabled"] is True

    @pytest.mark.parametrize("raw", ["not-json{", "0", '"yes"', "null"])
    def test_get_today_startup_lock_fails_closed(self, client, db_session, raw):
        """Malformed or non-boolean stored values resolve to the default:
        locked — a corrupt blob can never silently unlock the app (#1819)."""
        db_session.add(SystemConfig(key=ritual_service.STARTUP_LOCK_STORAGE_KEY, value=raw))
        db_session.commit()
        assert client.get("/ritual/today").json()["startup_lock_enabled"] is True

    def test_step_endpoint(self, client):
        resp = client.post("/ritual/startup/step", json={"step": "checkin"})
        assert resp.status_code == 200
        body = resp.json()
        assert body["startup_status"] == "in_progress"
        assert body["startup_step"] == "checkin"

    def test_step_endpoint_validates_slug(self, client):
        assert client.post("/ritual/startup/step", json={"step": "bad step!"}).status_code == 422
        assert client.post("/ritual/startup/step", json={"step": ""}).status_code == 422

    @pytest.mark.parametrize("pointer", ["light:checkin", "light:daily_note", "focus:checkin"])
    def test_step_endpoint_accepts_route_scoped_pointer(self, client, pointer):
        """#2683: the frontend persists the encoded resume pointer
        ``"<route>:<step>"`` — the schema must accept ``:`` and the session
        must store it verbatim so ``parseResumePointer`` can read it back."""
        resp = client.post("/ritual/startup/step", json={"step": pointer})
        assert resp.status_code == 200
        assert resp.json()["startup_step"] == pointer

    def test_step_endpoint_accepts_data_payload(self, client):
        resp = client.post("/ritual/startup/step", json={"step": "empty", "data": {"energy": 3}})
        assert resp.status_code == 200
        assert resp.json()["plan"]["checkin"]["energy"] == 3

    def test_step_endpoint_rejects_oversized_data(self, client):
        resp = client.post(
            "/ritual/startup/step",
            json={"step": "empty", "data": {"blob": "x" * 5000}},
        )
        assert resp.status_code == 422

    def test_step_endpoint_rejects_non_object_data(self, client):
        resp = client.post("/ritual/startup/step", json={"step": "empty", "data": "energy=3"})
        assert resp.status_code == 422

    def test_skip_endpoint(self, client):
        resp = client.post("/ritual/startup/skip")
        assert resp.status_code == 200
        assert resp.json()["startup_status"] == "skipped"

    def test_complete_endpoint(self, client, db_session):
        goal = Goal(title="Primary")
        db_session.add(goal)
        db_session.commit()
        with patch("services.joidy_vault_writer.write_daily", return_value=True) as mock_write:
            resp = client.post(
                "/ritual/startup/complete",
                json={"plan": {"primary_goal_id": goal.id, "secondary_goal_ids": [], "light_task_ids": []}},
            )
        assert resp.status_code == 200
        body = resp.json()
        assert body["startup_status"] == "completed"
        assert body["plan"]["primary_goal_id"] == goal.id
        mock_write.assert_called_once()

    def test_complete_endpoint_rejects_unknown_goal(self, client):
        resp = client.post("/ritual/startup/complete", json={"plan": {"primary_goal_id": 424242}})
        assert resp.status_code == 422

    def test_close_endpoint(self, client):
        resp = client.post("/ritual/close", json={"retro_line": "Good day"})
        assert resp.status_code == 200
        body = resp.json()
        assert body["closed_at"] is not None
        assert body["close_mode"] == "manual"
        assert body["retro_line"] == "Good day"

    def test_complete_endpoint_open_mode(self, client, db_session):
        """#2510: ``plan_mode="open"`` completes the Startup with no primary."""
        resp = client.post("/ritual/startup/complete", json={"plan": {"plan_mode": "open"}})
        assert resp.status_code == 200
        body = resp.json()
        assert body["startup_status"] == "completed"
        assert body["plan_mode"] == "open"
        assert body["plan"]["plan_mode"] == "open"
        assert body["plan"]["primary_goal_id"] is None

    def test_complete_endpoint_committed_requires_primary(self, client):
        """#2510 AC: committed mode without a primary still 422s as before."""
        resp = client.post("/ritual/startup/complete", json={"plan": {}})
        assert resp.status_code == 422
        resp = client.post(
            "/ritual/startup/complete",
            json={"plan": {"plan_mode": "committed", "primary_goal_id": None}},
        )
        assert resp.status_code == 422

    def test_complete_endpoint_rejects_bad_plan_mode(self, client):
        resp = client.post(
            "/ritual/startup/complete",
            json={"plan": {"plan_mode": "maybe", "primary_goal_id": 1}},
        )
        assert resp.status_code == 422

    def test_today_exposes_plan_mode(self, client):
        """#2510: GET /ritual/today derives plan_mode from plan_json."""
        assert client.get("/ritual/today").json()["session"]["plan_mode"] is None
        client.post("/ritual/startup/complete", json={"plan": {"plan_mode": "open"}})
        assert client.get("/ritual/today").json()["session"]["plan_mode"] == "open"

    def test_plan_endpoint_commits_open_session(self, client, db_session):
        goal = Goal(title="Late primary")
        db_session.add(goal)
        db_session.commit()
        client.post("/ritual/startup/complete", json={"plan": {"plan_mode": "open"}})
        resp = client.post("/ritual/startup/plan", json={"plan": {"primary_goal_id": goal.id}})
        assert resp.status_code == 200
        body = resp.json()
        assert body["plan_mode"] == "committed"
        assert body["plan"]["plan_mode"] == "committed"
        assert body["plan"]["primary_goal_id"] == goal.id

    def test_plan_endpoint_before_completion_422(self, client, db_session):
        goal = Goal(title="Early")
        db_session.add(goal)
        db_session.commit()
        resp = client.post("/ritual/startup/plan", json={"plan": {"primary_goal_id": goal.id}})
        assert resp.status_code == 422

    def test_plan_endpoint_is_idempotent(self, client, db_session):
        first = Goal(title="First")
        other = Goal(title="Other")
        db_session.add_all([first, other])
        db_session.commit()
        client.post("/ritual/startup/complete", json={"plan": {"plan_mode": "open"}})
        client.post("/ritual/startup/plan", json={"plan": {"primary_goal_id": first.id}})
        resp = client.post("/ritual/startup/plan", json={"plan": {"primary_goal_id": other.id}})
        assert resp.status_code == 200
        assert resp.json()["plan"]["primary_goal_id"] == first.id

    def test_close_endpoint_empty_body(self, client):
        resp = client.post("/ritual/close")
        assert resp.status_code == 200
        assert resp.json()["close_mode"] == "manual"

    def test_full_flow_skip_to_complete(self, client, db_session):
        goal = Goal(title="P")
        db_session.add(goal)
        db_session.commit()
        client.post("/ritual/startup/step", json={"step": "checkin"})
        assert client.post("/ritual/startup/skip").json()["startup_status"] == "skipped"
        # "Do Startup" re-entry resumes, then completes the same ritual day.
        assert client.post("/ritual/startup/step", json={"step": "choose"}).json()["startup_status"] == "in_progress"
        resp = client.post("/ritual/startup/complete", json={"plan": {"primary_goal_id": goal.id}})
        assert resp.json()["startup_status"] == "completed"
