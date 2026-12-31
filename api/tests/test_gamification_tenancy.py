"""Per-user tenancy isolation for the gamification domain (#2593, epic #2554).

XP events, streaks, stats, skills and personal streaks are all scoped by
``user_id`` (default 1, the bootstrap admin pre-multi-user rows backfill to).
These tests drive a second user through ``dependency_overrides`` — the same
``as_user`` pattern ``test_notes_tenancy.py`` introduced for #2591 — and
assert that two accounts run fully independent economies: awards land on the
requester's stats row, dedup keys are per-user, the daily decay budget never
leaks across accounts, and personal streaks/system streaks/skills are
invisible and immutable across the owner boundary.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from typing import Any, cast
from uuid import uuid4

from database import get_db
from fastapi.testclient import TestClient
from main import app
from models.gamification import UserStats, XPEvent
from models.personal_streaks import PersonalStreak, StreakCheckIn
from models.skill import Skill
from services.auth_service import get_current_user, get_current_user_or_internal
from services.gamification_engine import process_event
from services.personal_streak_service import (
    ensure_system_streak,
    get_system_streak,
    record_system_checkin,
)
from sqlalchemy.orm import Session

NOTE_BODY = "A substantive note body that clears the minimum-length XP floor."


@contextmanager
def as_user(db_session: Session, user_id: int) -> Iterator[TestClient]:
    """Yield a TestClient authenticated as ``user_id`` sharing the test's
    SAVEPOINT session — the same helper ``test_notes_tenancy.py`` carries
    (test modules are not importable across files under this suite's
    pytest layout, so it is duplicated here rather than imported)."""

    def override_db():
        yield db_session

    def override_user():
        return user_id

    original = dict(app.dependency_overrides)
    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_current_user] = override_user
    app.dependency_overrides[get_current_user_or_internal] = override_user
    try:
        with TestClient(app, client=("127.0.0.1", 50000)) as other:
            yield other
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(original)


def _create_note(client: TestClient, title: str, tags: list[str] | None = None) -> dict[str, Any]:
    res = client.post("/notes/", json={"title": title, "content": NOTE_BODY, "tags": tags or []})
    assert res.status_code == 201, res.text
    return cast("dict[str, Any]", res.json())


def _stats(client: TestClient) -> dict[str, Any]:
    res = client.get("/gamification/stats")
    assert res.status_code == 200, res.text
    return cast("dict[str, Any]", res.json())


class TestStatsIsolation:
    def test_note_xp_lands_on_requesters_stats_only(self, client: TestClient, db_session: Session):
        _create_note(client, "Owner note")
        owner = _stats(client)
        assert owner["total_xp"] > 0

        with as_user(db_session, 2) as other:
            # A fresh account starts at zero — nothing of user 1's ledger leaks.
            theirs = _stats(other)
            assert theirs["total_xp"] == 0
            assert theirs["current_streak"] == 0

            _create_note(other, "Other note")
            assert _stats(other)["total_xp"] > 0

        # User 1's row is untouched by user 2's award.
        assert _stats(client)["total_xp"] == owner["total_xp"]

    def test_stats_row_created_per_user(self, client: TestClient, db_session: Session):
        _create_note(client, "Owner note")
        with as_user(db_session, 2) as other:
            _create_note(other, "Other note")

        by_user = {s.user_id: s for s in db_session.query(UserStats).all()}
        # Two independent rows — no shared singleton (#2593).
        assert {1, 2} <= set(by_user)
        assert by_user[1].total_xp > 0
        assert by_user[2].total_xp > 0

    def test_recent_events_and_streak_history_scoped(self, client: TestClient, db_session: Session):
        _create_note(client, "Owner note")
        assert client.get("/gamification/recent-events").json() != []
        assert client.get("/gamification/streak-history").json() != []

        with as_user(db_session, 2) as other:
            assert other.get("/gamification/recent-events").json() == []
            assert other.get("/gamification/streak-history").json() == []


class TestDedupKeyIsolation:
    def test_same_pomodoro_id_awardable_once_per_user(self, client: TestClient, db_session: Session):
        pomodoro_id = f"pom-{uuid4().hex[:8]}"
        payload = {"duration_minutes": 25, "pomodoro_id": pomodoro_id}

        first = client.post("/gamification/pomodoro", json=payload)
        assert first.json()["status"] == "awarded"

        with as_user(db_session, 2) as other:
            # The same dedup key is free for another account to consume —
            # the unique index is (user_id, event_type, dedup_key).
            theirs = other.post("/gamification/pomodoro", json=payload)
            assert theirs.status_code == 200
            assert theirs.json()["status"] == "awarded"
            assert theirs.json()["xp_awarded"] > 0

            # ...but replaying it under that account still dedups.
            replay = other.post("/gamification/pomodoro", json=payload)
            assert replay.json()["status"] == "duplicate"

        events = (
            db_session.query(XPEvent)
            .filter(XPEvent.event_type == "pomodoro_completed", XPEvent.dedup_key == f"pomodoro:{pomodoro_id}")
            .all()
        )
        assert {e.user_id for e in events} == {1, 2}


class TestDecayBudgetIsolation:
    def test_within_day_decay_does_not_cross_users(self, db_session: Session):
        """One owner's repeated same-type awards decay only their own economy."""
        base_xp = None
        decayed_xp = None
        for i in range(14):
            result = process_event(db_session, "note_created", user_id=1)
            if i == 0:
                base_xp = result.xp_awarded
            decayed_xp = result.xp_awarded
        assert base_xp and base_xp > 0
        assert decayed_xp is not None and decayed_xp < base_xp  # decay engaged

        # User 2's first award of the day still pays full price — user 1's
        # 14 prior awards never consumed their decay budget.
        other = process_event(db_session, "note_created", user_id=2)
        assert other.xp_awarded == base_xp


class TestPersonalStreakIsolation:
    def test_list_create_and_mutation_scoped(self, client: TestClient, db_session: Session):
        created = client.post("/personal-streaks/", json={"name": "Owner streak"})
        assert created.status_code == 201, created.text
        streak_id = created.json()["id"]

        with as_user(db_session, 2) as other:
            # User 2's list is empty — no daily_ritual system streak leaks
            # either (system streaks are seeded per user, on demand).
            assert [s for s in other.get("/personal-streaks/").json() if s["id"] == streak_id] == []

            # Mutating user 1's streak is a 404, not a cross-account write.
            assert other.put(f"/personal-streaks/{streak_id}", json={"name": "hijacked"}).status_code == 404
            assert other.delete(f"/personal-streaks/{streak_id}").status_code == 404
            assert other.post(f"/personal-streaks/{streak_id}/checkin").status_code == 404
            assert other.get(f"/personal-streaks/{streak_id}/history").status_code == 404

            created2 = other.post("/personal-streaks/", json={"name": "Other streak"})
            assert created2.status_code == 201, created2.text
            listed = other.get("/personal-streaks/").json()
            assert [s["name"] for s in listed] == ["Other streak"]

        owner_streak = db_session.get(PersonalStreak, streak_id)
        assert owner_streak is not None
        assert owner_streak.user_id == 1
        assert [s["name"] for s in client.get("/personal-streaks/").json()] == ["Owner streak"]

    def test_checkin_rows_carry_owner(self, client: TestClient, db_session: Session):
        created = client.post("/personal-streaks/", json={"name": "Owner streak"})
        streak_id = created.json()["id"]
        res = client.post(f"/personal-streaks/{streak_id}/checkin")
        assert res.status_code == 200, res.text
        row = db_session.query(StreakCheckIn).filter_by(streak_id=streak_id).one()
        assert row.user_id == 1

    def test_system_streak_per_user(self, db_session: Session):
        """Each account gets its own 'daily_ritual' system streak (#2593)."""
        admin = ensure_system_streak(db_session, "daily_ritual", user_id=1)
        other = ensure_system_streak(db_session, "daily_ritual", user_id=2)
        assert admin.id != other.id
        admin_streak = get_system_streak(db_session, "daily_ritual", 1)
        other_streak = get_system_streak(db_session, "daily_ritual", 2)
        assert admin_streak is not None and other_streak is not None
        assert admin_streak.id == admin.id
        assert other_streak.id == other.id

        # A check-in lands on the requester's streak only.
        record_system_checkin(db_session, "daily_ritual", date.today(), user_id=2)
        db_session.refresh(admin)
        db_session.refresh(other)
        assert [c.check_date for c in other.checkins] == [date.today()]
        assert admin.checkins == []


class TestSkillIsolation:
    def test_skills_tree_and_sync_scoped(self, client: TestClient, db_session: Session):
        tag = "skilliso"
        for i in range(3):
            _create_note(client, f"Owner note {i}", tags=[tag])

        listed = client.get("/skills/").json()
        assert [s["tag_name"] for s in listed] == [tag]
        tree = client.get("/skills/tree").json()
        assert len(tree["nodes"]) == 1

        with as_user(db_session, 2) as other:
            assert other.get("/skills/").json() == []
            assert other.get("/skills/tree").json() == {"nodes": [], "edges": []}

            # Sync for user 2 must not recompute — or wipe — user 1's skill.
            res = other.post("/skills/sync")
            assert res.status_code == 200, res.text
            assert res.json()["synced"] == 0

        skills = db_session.query(Skill).all()
        assert len(skills) == 1
        assert skills[0].user_id == 1

        # The same tag name under user 2 produces an independent skill row.
        with as_user(db_session, 2) as other:
            _create_note(other, "Other note", tags=[tag])
            _create_note(other, "Other note 2", tags=[tag])
            _create_note(other, "Other note 3", tags=[tag])
            other.post("/skills/sync")
            listed2 = other.get("/skills/").json()
            assert [s["tag_name"] for s in listed2] == [tag]

        owners = {s.user_id for s in db_session.query(Skill).all()}
        assert owners == {1, 2}


class TestFreezeIsolation:
    def test_freeze_consume_scoped_to_owner(self, client: TestClient, db_session: Session):
        stats = db_session.query(UserStats).filter_by(user_id=1).first()
        if stats is None:
            stats = UserStats(user_id=1, total_xp=0)
            db_session.add(stats)
        stats.streak_freezes = 2
        db_session.commit()

        with as_user(db_session, 2) as other:
            # User 2 sees their own (empty) freeze stock — user 1's shields
            # are neither visible nor spendable.
            assert _stats(other)["streak_freezes"] == 0
            res = other.post("/gamification/streak/freeze")
            assert res.status_code == 200, res.text
            assert res.json()["ok"] is False

        db_session.refresh(stats)
        assert stats.streak_freezes == 2
