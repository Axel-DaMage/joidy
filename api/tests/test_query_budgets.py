"""SQL query-count regression budgets for hot API endpoints (#2124).

Covers every hot path optimized in #2016, #2017, #2018 (#2160), and #2019
(#2162). Budgets are measured directly against PostgreSQL 16 (and verified
against the SQLite fallback) — never guessed.

For list and aggregate endpoints we also assert O(1) query scaling: growing
the seeded dataset must not increase the number of SQL statements executed,
which is what catches N+1 / eager-load regressions.
"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from config import settings
from models.calendar_task import CalendarTask, CalendarTaskPriority
from models.client_sync import SyncTombstone
from models.focus import FOCUS_COMPLETED, FocusSession
from models.gamification import StreakRecord, UserStats, XPEvent
from models.goal import Goal, GoalState, GoalTemporality
from models.mood_entry import MoodEntry
from models.note import Note, NoteLink, NoteTag, Tag
from models.personal_streaks import PersonalStreak, StreakCheckIn
from models.skill import Skill
from models.sync_state import SyncState
from models.usage_event import UsageEvent
from services import gamification_engine
from services.inbox_service import DEFAULT_INBOX_FOLDER, INBOX_TAG
from services.note_service import sync_note_links
from services.response_cache import clear_api_caches
from services.timezone_utils import get_logical_today
from sqlalchemy import text
from sqlalchemy.orm import Session

from tests.query_counter import QueryBudgetExceededError

# Explicit, measured SQL statement budgets per endpoint (excluding
# transaction-control SAVEPOINT/RELEASE statements from conftest.db_session).
# Update a budget only when an intentional query change is justified in review.
QUERY_BUDGETS: dict[str, int] = {
    # #2017 — Personal streaks (projected check-in queries, no selectinload)
    "GET /personal-streaks/": 4,
    "GET /personal-streaks/stats": 2,
    # #2016 — write_daily + callers + indexed xp_events.note_id deletion
    # #2571 — +1: get_user_locale resolves the tenant's synced ui-preferences
    # blob (one IN lookup over the namespaced + legacy system_config keys).
    "POST /vault/write-daily": 8,
    # #2571 — +1: pomodoro completion calls write_daily, whose get_user_locale
    # performs the same per-tenant ui-preferences lookup as write-daily.
    "POST /gamification/pomodoro": 27,
    # #2571 — +1: completing a task triggers write_daily, whose get_user_locale
    # performs the same per-tenant ui-preferences IN lookup as write-daily.
    "POST /calendar/tasks/{id}/done": 33,
    # #2793 — +1: every note delete now also inserts a sync_tombstones row so
    # offline clients learn about removals via GET /sync/tombstones.
    "DELETE /notes/{id}": 18,
    # #2793 — +1: bulk delete writes one executemany tombstone batch.
    "POST /notes/bulk-delete": 20,
    # #2018 (#2160) — Analytics (sync DB work offloaded via asyncio.to_thread)
    "GET /analytics/dashboard": 18,
    "GET /analytics/overview": 14,
    # #2594 — +1 vs the pre-tenancy count: resolve_github_token performs one
    # indexed integration_tokens point lookup for the caller's stored OAuth
    # grant before the live-API attempt (O(1), independent of data size).
    "GET /analytics/github": 3,
    # #2019 (#2162) — Query-pattern fixes (DISTINCT, SQL aggregates, bounded lists, graph, indexes)
    "GET /goals/streak": 1,
    "GET /focus/stats": 5,
    "GET /calendar/tasks": 1,
    "GET /notes/": 4,
    "GET /tags/graph": 6,
    "GET /sync/status": 3,
    # #2793 — count + one page of tombstone rows.
    "GET /sync/tombstones": 2,
    # #2275 — Inbox owner map, mood window scan, conflict LIMIT, vault batch
    "GET /inbox": 9,
    "GET /mood/stats": 2,
    "GET /sync/conflicts": 1,
    "POST /vault/write-objectives": 2,
    # #2571 — +1: same per-tenant get_user_locale settings lookup as
    # write-daily (localized skills.md generation).
    "POST /vault/write-skills": 3,
    # #2335 — hot write paths and reads the harness did not cover.
    # Gamified writes are measured in the steady state seeded by
    # ``_seed_warm_gamification`` (one ``SELECT system_config`` per run is
    # included: ``gamification_engine._db_config_cache`` is reset before each
    # measured call so the 30s TTL cache cannot hide it nondeterministically).
    "POST /notes/": 35,
    "PUT /notes/{id}": 32,
    "GET /goals/": 1,
    "POST /goals/": 8,
    "POST /personal-streaks/{id}/checkin": 9,
    "GET /mood/history": 1,
    "POST /sync/resolve/{id}": 3,
    # #2716 — Learning Paths reads: each endpoint loads its scope in a fixed
    # number of queries (paths, concepts, edges, per-user progress) and
    # computes states in memory — O(1) in catalog size.
    "GET /learn/paths": 4,
    "GET /learn/paths/{slug}": 4,
    "GET /learn/paths/{slug}/graph": 4,
    "GET /learn/graph": 4,
    "GET /learn/next": 4,
}


# ---------------------------------------------------------------------------
# Seeding helpers
# ---------------------------------------------------------------------------


def _seed_streaks(db: Session, *, count: int, checkins_per_streak: int, offset: int = 0) -> None:
    today = date.today()
    for i in range(offset, offset + count):
        streak = PersonalStreak(name=f"Budget Streak {i}", category="habito")
        db.add(streak)
        db.flush()
        for day_idx in range(checkins_per_streak):
            db.add(
                StreakCheckIn(
                    streak_id=streak.id,
                    check_date=today - timedelta(days=day_idx),
                    note=f"day {day_idx}",
                    mood=4,
                )
            )
    db.commit()


def _seed_notes_with_tags_and_links(db: Session, *, count: int, prefix: str = "budget") -> list[Note]:
    tags = [Tag(name=f"{prefix}-tag-{i}") for i in range(min(5, count))]
    db.add_all(tags)
    db.flush()
    notes: list[Note] = []
    for i in range(count):
        note = Note(
            title=f"{prefix}-note-{i}",
            content=f"Substantial content for {prefix} note {i}. " * 10,
            source="obsidian" if i % 2 == 0 else "joidy",
        )
        db.add(note)
        db.flush()
        notes.append(note)
        db.add(NoteTag(note_id=note.id, tag_id=tags[i % len(tags)].id))
    for i in range(len(notes) - 1):
        db.add(NoteLink(source_note_id=notes[i].id, target_note_id=notes[i + 1].id))
    db.commit()
    return notes


def _seed_completed_daily_goals(db: Session, *, count: int, day_offset: int = 0) -> None:
    now = datetime.now(UTC)
    for i in range(day_offset, day_offset + count):
        db.add(
            Goal(
                title=f"Daily Goal {i}",
                temporality=GoalTemporality.DAILY,
                state=GoalState.COMPLETED,
                completed_at=now - timedelta(days=i),
            )
        )
    db.commit()


def _seed_focus_sessions(db: Session, *, count: int, offset: int = 0) -> None:
    now = datetime.now(UTC).replace(tzinfo=None)
    for i in range(offset, offset + count):
        db.add(
            FocusSession(
                user_id=1,
                client_session_id=f"budget-focus-{i}",
                started_at=now - timedelta(hours=i + 1),
                ended_at=now - timedelta(hours=i),
                planned_minutes=25,
                elapsed_seconds=1500,
                pomodoros_done=1,
                status=FOCUS_COMPLETED,
                distraction_count=i % 2,
            )
        )
    db.commit()


def _seed_calendar_tasks(db: Session, *, count: int, offset: int = 0) -> list[CalendarTask]:
    today = date.today()
    tasks: list[CalendarTask] = []
    for i in range(offset, offset + count):
        task = CalendarTask(
            title=f"Budget Task {i}",
            date=today,
            priority=CalendarTaskPriority.MEDIUM,
            done=False,
        )
        db.add(task)
        tasks.append(task)
    db.commit()
    return tasks


def _seed_analytics_rows(db: Session, *, count: int, offset: int = 0) -> None:
    today = date.today()
    now = datetime.now(UTC).replace(tzinfo=None)
    _seed_notes_with_tags_and_links(db, count=count, prefix=f"analytics-{offset}")
    for i in range(offset, offset + count):
        db.add(MoodEntry(user_id=1, entry_date=today - timedelta(days=i), score=(i % 5) + 1))
        db.add(UsageEvent(user_id=1, event_type="page_view", created_at=now - timedelta(hours=i)))
    db.commit()


def _seed_inbox_vault_files(db: Session, vault_root: str, *, file_count: int, note_count: int, offset: int = 0) -> None:
    """Drop stray ``.md`` files + inbox-tagged owner notes in the managed folder."""
    inbox_dir = Path(vault_root) / DEFAULT_INBOX_FOLDER
    inbox_dir.mkdir(parents=True, exist_ok=True)
    for i in range(offset, offset + file_count):
        (inbox_dir / f"budget-file-{i}.md").write_text(f"# Budget file {i}\n", encoding="utf-8")
    tag = db.query(Tag).filter(Tag.name == INBOX_TAG).first()
    if tag is None:
        tag = Tag(name=INBOX_TAG)
        db.add(tag)
        db.flush()
    for i in range(offset, offset + note_count):
        (inbox_dir / f"budget-owned-{i}.md").write_text(f"# Owned {i}\n", encoding="utf-8")
        note = Note(
            title=f"budget-owned-{i}",
            content=f"owned {i}",
            source="obsidian",
            source_path=f"{vault_root}/{DEFAULT_INBOX_FOLDER}/budget-owned-{i}.md",
        )
        db.add(note)
        db.flush()
        db.add(NoteTag(note_id=note.id, tag_id=tag.id))
    db.commit()


def _seed_conflicts(db: Session, *, count: int, offset: int = 0) -> None:
    for i in range(offset, offset + count):
        note = Note(
            title=f"budget-conflict-{i}",
            content="x",
            source="obsidian",
            source_path=f"/vault/conflict-{i}.md",
        )
        db.add(note)
        db.flush()
        db.add(SyncState(note_id=note.id, conflict=True))
    db.commit()


def _seed_objective_goals(db: Session, *, count: int, offset: int = 0) -> None:
    for i in range(offset, offset + count):
        db.add(Goal(title=f"Budget Objective {i}", description="d", state=GoalState.ACTIVE))
    db.commit()


def _seed_skills_and_tags(db: Session, *, count: int, offset: int = 0) -> None:
    for i in range(offset, offset + count):
        tag = Tag(name=f"budget-skill-{i}")
        db.add(tag)
        db.flush()
        db.add(Skill(tag_id=tag.id, note_count=i + 1, level="journeyman"))
    db.commit()


def _seed_goals(db: Session, *, count: int, offset: int = 0) -> list[Goal]:
    goals = [Goal(title=f"Budget Goal {i}") for i in range(offset, offset + count)]
    db.add_all(goals)
    db.commit()
    return goals


def _seed_mood_entries(db: Session, *, count: int, offset: int = 0) -> None:
    today = date.today()
    for i in range(offset, offset + count):
        db.add(MoodEntry(user_id=1, entry_date=today - timedelta(days=i), score=(i % 5) + 1))
    db.commit()


def _seed_warm_gamification(db: Session) -> None:
    """Steady-state gamification rows so measured writes take the warm path.

    ``total_xp``/``level``/``plant_stage`` are consistent under the default XP
    curve (level_for_xp(500) = 40, stage 2) so the first measured event does
    not emit a one-time correcting ``UPDATE user_stats``; ``last_activity_date``
    and today's ``StreakRecord`` keep the daily-streak branch on its
    already-active shape. Resetting ``_db_config_cache`` forces exactly one
    ``SELECT system_config`` per measured call — otherwise the 30s TTL cache
    makes that statement appear or vanish depending on earlier tests' timing.
    """
    today = date.today()
    db.add(
        UserStats(
            id=1,
            total_xp=500,
            level=40,
            plant_stage=2,
            current_streak=1,
            longest_streak=1,
            last_activity_date=today,
        )
    )
    db.add(StreakRecord(activity_date=today, xp_earned=15))
    db.commit()
    gamification_engine._db_config_cache = None


def _seed_streak_past_checkins(db: Session, *, name: str, count: int) -> PersonalStreak:
    """Streak whose check-ins cover today-1 .. today-count (never today), so a
    fresh check-in for today takes the INSERT path and extends the run."""
    today = date.today()
    streak = PersonalStreak(name=name, category="habito")
    db.add(streak)
    db.flush()
    for i in range(1, count + 1):
        db.add(
            StreakCheckIn(
                streak_id=streak.id,
                check_date=today - timedelta(days=i),
                note=f"day {i}",
                mood=4,
            )
        )
    db.commit()
    return streak


def _seed_conflicted_note(db: Session, *, title: str = "Conflicted Note") -> int:
    """Note + ``SyncState(conflict=True)`` pair for the sync-resolve budget."""
    note = Note(title=title, content="local content", source="obsidian", source_path="/vault/conflicted.md")
    db.add(note)
    db.flush()
    db.add(
        SyncState(
            note_id=note.id,
            conflict=True,
            local_mtime=datetime.now(UTC),
            remote_mtime=datetime.now(UTC),
        )
    )
    db.commit()
    return note.id


# ---------------------------------------------------------------------------
# Harness self-tests
# ---------------------------------------------------------------------------


class TestQueryCounterHarness:
    """Verify the harness itself fails loudly and captures worker-thread SQL."""

    def test_exceeding_budget_fails_with_readable_statement_listing(self, db_session, assert_num_queries):
        with pytest.raises(QueryBudgetExceededError) as exc_info:
            with assert_num_queries(2, label="GET /example-over-budget"):
                db_session.execute(text("SELECT 1"))
                db_session.execute(text("SELECT 2"))
                db_session.execute(text("SELECT 3"))

        msg = str(exc_info.value)
        assert isinstance(exc_info.value, AssertionError)
        assert "GET /example-over-budget" in msg
        assert "executed 3 statement(s), budget is 2 (over by 1)" in msg
        assert "1. SELECT 1" in msg
        assert "2. SELECT 2" in msg
        assert "3. SELECT 3" in msg

    def test_captures_queries_executed_in_asyncio_to_thread_worker(self, _db_engine, assert_num_queries):
        def _worker_queries() -> None:
            with _db_engine.connect() as conn:
                conn.execute(text("SELECT 101"))
                conn.execute(text("SELECT 102"))

        with assert_num_queries(2, label="asyncio.to_thread worker") as counter:
            asyncio.run(asyncio.to_thread(_worker_queries))

        assert counter.count == 2
        assert len(counter.worker_thread_queries) == 2
        assert any("SELECT 101" in s for s in counter.statements)
        assert any("SELECT 102" in s for s in counter.statements)

        with pytest.raises(QueryBudgetExceededError) as exc_info:
            with assert_num_queries(1, label="asyncio.to_thread over budget"):
                asyncio.run(asyncio.to_thread(_worker_queries))

        msg = str(exc_info.value)
        assert "executed 2 statement(s), budget is 1 (over by 1)" in msg
        assert "[worker:" in msg
        assert "SELECT 101" in msg
        assert "SELECT 102" in msg

    def test_savepoints_excluded_by_default_and_optional(self, db_session, query_counter):
        with query_counter() as default_counter:
            db_session.execute(text("SELECT 1"))
            db_session.commit()

        assert default_counter.count == 1

        with query_counter(include_transaction_control=True) as raw_counter:
            db_session.execute(text("SELECT 1"))
            db_session.commit()

        assert raw_counter.count > 1

    def test_inner_exception_is_not_masked_by_budget_assertion(self, db_session, assert_num_queries):
        with pytest.raises(RuntimeError, match="boom"):
            with assert_num_queries(0, label="inner error"):
                db_session.execute(text("SELECT 1"))
                raise RuntimeError("boom")


# ---------------------------------------------------------------------------
# #2017 — Personal Streaks
# ---------------------------------------------------------------------------


class TestPersonalStreakQueryBudgets:
    def test_list_personal_streaks_budget_and_constant_scaling(self, client, db_session, assert_num_queries):
        label = "GET /personal-streaks/"
        budget = QUERY_BUDGETS[label]

        _seed_streaks(db_session, count=3, checkins_per_streak=5, offset=0)
        with assert_num_queries(budget, label=label) as small:
            resp = client.get("/personal-streaks/")
        assert resp.status_code == 200
        assert len(resp.json()) == 3

        _seed_streaks(db_session, count=9, checkins_per_streak=20, offset=3)
        clear_api_caches()
        with assert_num_queries(budget, label=label) as large:
            resp = client.get("/personal-streaks/")
        assert resp.status_code == 200
        assert len(resp.json()) == 12
        assert large.count == small.count, (
            f"{label} query count grew with rows ({small.count} -> {large.count}):\n{large.format_statements()}"
        )

    def test_personal_streaks_stats_budget_and_constant_scaling(self, client, db_session, assert_num_queries):
        label = "GET /personal-streaks/stats"
        budget = QUERY_BUDGETS[label]

        _seed_streaks(db_session, count=3, checkins_per_streak=5, offset=0)
        with assert_num_queries(budget, label=label) as small:
            resp = client.get("/personal-streaks/stats")
        assert resp.status_code == 200

        _seed_streaks(db_session, count=9, checkins_per_streak=20, offset=3)
        clear_api_caches()
        with assert_num_queries(budget, label=label) as large:
            resp = client.get("/personal-streaks/stats")
        assert resp.status_code == 200
        assert large.count == small.count


# ---------------------------------------------------------------------------
# #2016 — write_daily paths & note deletion
# ---------------------------------------------------------------------------


class TestWriteDailyAndNoteDeleteQueryBudgets:
    def test_write_daily_budget_and_constant_scaling(self, client, db_session, assert_num_queries):
        label = "POST /vault/write-daily"
        budget = QUERY_BUDGETS[label]
        now = datetime.now(UTC).replace(tzinfo=None)

        for i in range(3):
            db_session.add(
                XPEvent(
                    event_type="pomodoro_completed",
                    xp=15,
                    metadata_json=json.dumps({"duration_minutes": 25}),
                    created_at=now - timedelta(days=i),
                )
            )
        _seed_calendar_tasks(db_session, count=3, offset=0)

        with assert_num_queries(budget, label=label) as small:
            resp = client.post("/vault/write-daily")
        assert resp.status_code == 200

        for i in range(3, 20):
            db_session.add(
                XPEvent(
                    event_type="pomodoro_completed",
                    xp=15,
                    metadata_json=json.dumps({"duration_minutes": 25}),
                    created_at=now - timedelta(days=i),
                )
            )
        _seed_calendar_tasks(db_session, count=15, offset=3)

        with assert_num_queries(budget, label=label) as large:
            resp = client.post("/vault/write-daily")
        assert resp.status_code == 200
        assert large.count == small.count

    def test_pomodoro_complete_with_write_daily_budget(self, client, db_session, assert_num_queries):
        label = "POST /gamification/pomodoro"
        budget = QUERY_BUDGETS[label]
        now = datetime.now(UTC).replace(tzinfo=None)

        for i in range(10):
            db_session.add(
                XPEvent(
                    event_type="pomodoro_completed",
                    xp=15,
                    metadata_json=json.dumps({"duration_minutes": 25}),
                    created_at=now - timedelta(days=i + 1),
                )
            )
        db_session.commit()

        with assert_num_queries(budget, label=label):
            resp = client.post(
                "/gamification/pomodoro",
                json={"pomodoro_id": "budget-pomo-1", "duration_minutes": 25},
            )
        assert resp.status_code == 200
        assert resp.json()["status"] == "awarded"

    def test_calendar_task_done_toggle_with_write_daily_budget(self, client, db_session, assert_num_queries):
        label = "POST /calendar/tasks/{id}/done"
        budget = QUERY_BUDGETS[label]
        tasks = _seed_calendar_tasks(db_session, count=5)
        task_id = tasks[0].id

        with assert_num_queries(budget, label=label):
            resp = client.post(f"/calendar/tasks/{task_id}/done")
        assert resp.status_code == 200
        assert resp.json()["done"] is True

    def test_delete_note_budget_and_constant_scaling_with_xp_history(self, client, db_session, assert_num_queries):
        label = "DELETE /notes/{id}"
        budget = QUERY_BUDGETS[label]

        notes = _seed_notes_with_tags_and_links(db_session, count=4, prefix="del-single")
        first_id, second_id = notes[0].id, notes[1].id
        db_session.add(UserStats(id=1, total_xp=500, level=5))
        for note_id in (first_id, second_id):
            db_session.add(
                XPEvent(
                    event_type="note_created",
                    xp=10,
                    metadata_json=json.dumps({"note_id": note_id}),
                )
            )
        for i in range(3):
            db_session.add(
                XPEvent(
                    event_type="note_created",
                    xp=10,
                    metadata_json=json.dumps({"note_id": 90_000 + i}),
                )
            )
        db_session.commit()

        with assert_num_queries(budget, label=label) as small:
            resp = client.delete(f"/notes/{first_id}")
        assert resp.status_code == 204

        for i in range(3, 25):
            db_session.add(
                XPEvent(
                    event_type="note_created",
                    xp=10,
                    metadata_json=json.dumps({"note_id": 90_000 + i}),
                )
            )
        db_session.commit()

        with assert_num_queries(budget, label=label) as large:
            resp = client.delete(f"/notes/{second_id}")
        assert resp.status_code == 204
        assert large.count == small.count

    def test_bulk_delete_notes_budget_and_constant_scaling(self, client, db_session, assert_num_queries):
        from tests.conftest import _USE_POSTGRES

        label = "POST /notes/bulk-delete"
        budget = QUERY_BUDGETS[label]

        db_session.add(UserStats(id=1, total_xp=1000, level=8))
        batch_small = _seed_notes_with_tags_and_links(db_session, count=3, prefix="bulk-small")
        small_ids = [n.id for n in batch_small]
        for note_id in small_ids:
            db_session.add(
                XPEvent(
                    event_type="note_created",
                    xp=10,
                    metadata_json=json.dumps({"note_id": note_id}),
                )
            )
        db_session.commit()

        # PostgreSQL batches the ``note_deleted`` XPEvent inserts via
        # insertmanyvalues (1 statement regardless of batch size); SQLite
        # emits one INSERT ... RETURNING per row.
        small_budget = budget if _USE_POSTGRES else budget + len(small_ids) - 1
        with assert_num_queries(small_budget, label=label) as small:
            resp = client.post("/notes/bulk-delete", json={"ids": small_ids})
        assert resp.status_code == 200
        assert resp.json()["deleted"] == 3

        batch_large = _seed_notes_with_tags_and_links(db_session, count=15, prefix="bulk-large")
        large_ids = [n.id for n in batch_large]
        for note_id in large_ids:
            db_session.add(
                XPEvent(
                    event_type="note_created",
                    xp=10,
                    metadata_json=json.dumps({"note_id": note_id}),
                )
            )
        db_session.commit()

        large_budget = budget if _USE_POSTGRES else budget + len(large_ids) - 1
        with assert_num_queries(large_budget, label=label) as large:
            resp = client.post("/notes/bulk-delete", json={"ids": large_ids})
        assert resp.status_code == 200
        assert resp.json()["deleted"] == 15
        if _USE_POSTGRES:
            assert large.count == small.count


# ---------------------------------------------------------------------------
# #2018 (#2160) — Analytics (worker-thread asyncio.to_thread paths)
# ---------------------------------------------------------------------------


class TestAnalyticsQueryBudgets:
    def test_analytics_dashboard_budget_worker_thread_and_scaling(self, client, db_session, assert_num_queries):
        label = "GET /analytics/dashboard"
        budget = QUERY_BUDGETS[label]

        _seed_analytics_rows(db_session, count=3, offset=0)
        with assert_num_queries(budget, label=label) as small:
            resp = client.get("/analytics/dashboard?days=30")
        assert resp.status_code == 200
        # All DB aggregations in /analytics/dashboard run inside asyncio.to_thread (#2160).
        assert len(small.worker_thread_queries) == small.count

        _seed_analytics_rows(db_session, count=12, offset=3)
        clear_api_caches()
        with assert_num_queries(budget, label=label) as large:
            resp = client.get("/analytics/dashboard?days=30")
        assert resp.status_code == 200
        assert len(large.worker_thread_queries) == large.count
        assert large.count == small.count

    def test_analytics_overview_budget_and_constant_scaling(self, client, db_session, assert_num_queries):
        label = "GET /analytics/overview"
        budget = QUERY_BUDGETS[label]

        _seed_analytics_rows(db_session, count=3, offset=0)
        with assert_num_queries(budget, label=label) as small:
            resp = client.get("/analytics/overview?days=90")
        assert resp.status_code == 200

        _seed_analytics_rows(db_session, count=12, offset=3)
        clear_api_caches()
        with assert_num_queries(budget, label=label) as large:
            resp = client.get("/analytics/overview?days=90")
        assert resp.status_code == 200
        assert large.count == small.count

    def test_analytics_github_fallback_budget_and_worker_thread(self, client, assert_num_queries):
        label = "GET /analytics/github"
        budget = QUERY_BUDGETS[label]

        with assert_num_queries(budget, label=label) as counter:
            resp = client.get("/analytics/github")
        assert resp.status_code == 200
        assert len(counter.worker_thread_queries) == counter.count


# ---------------------------------------------------------------------------
# #2019 (#2162) — Goals streak, Focus stats, Calendar tasks, Notes list,
#                 Tags graph, Sync status
# ---------------------------------------------------------------------------


class TestIssue2019QueryBudgets:
    def test_goals_streak_budget_and_constant_scaling(self, client, db_session, assert_num_queries):
        label = "GET /goals/streak"
        budget = QUERY_BUDGETS[label]

        _seed_completed_daily_goals(db_session, count=3, day_offset=0)
        with assert_num_queries(budget, label=label) as small:
            resp = client.get("/goals/streak")
        assert resp.status_code == 200

        _seed_completed_daily_goals(db_session, count=17, day_offset=3)
        with assert_num_queries(budget, label=label) as large:
            resp = client.get("/goals/streak")
        assert resp.status_code == 200
        assert large.count == small.count

    def test_focus_stats_budget_and_constant_scaling(self, client, db_session, assert_num_queries):
        label = "GET /focus/stats"
        budget = QUERY_BUDGETS[label]

        _seed_focus_sessions(db_session, count=3, offset=0)
        with assert_num_queries(budget, label=label) as small:
            resp = client.get("/focus/stats")
        assert resp.status_code == 200

        _seed_focus_sessions(db_session, count=17, offset=3)
        with assert_num_queries(budget, label=label) as large:
            resp = client.get("/focus/stats")
        assert resp.status_code == 200
        assert large.count == small.count

    def test_calendar_tasks_list_budget_and_constant_scaling(self, client, db_session, assert_num_queries):
        label = "GET /calendar/tasks"
        budget = QUERY_BUDGETS[label]

        _seed_calendar_tasks(db_session, count=3, offset=0)
        with assert_num_queries(budget, label=label) as small:
            resp = client.get("/calendar/tasks")
        assert resp.status_code == 200
        assert len(resp.json()) == 3

        _seed_calendar_tasks(db_session, count=17, offset=3)
        with assert_num_queries(budget, label=label) as large:
            resp = client.get("/calendar/tasks")
        assert resp.status_code == 200
        assert len(resp.json()) == 20
        assert large.count == small.count

    def test_notes_list_budget_and_constant_scaling(self, client, db_session, assert_num_queries):
        label = "GET /notes/"
        budget = QUERY_BUDGETS[label]

        _seed_notes_with_tags_and_links(db_session, count=3, prefix="list-small")
        with assert_num_queries(budget, label=label) as small:
            resp = client.get("/notes/")
        assert resp.status_code == 200
        assert len(resp.json()) == 3

        _seed_notes_with_tags_and_links(db_session, count=17, prefix="list-large")
        with assert_num_queries(budget, label=label) as large:
            resp = client.get("/notes/")
        assert resp.status_code == 200
        assert len(resp.json()) == 20
        assert large.count == small.count

    def test_tags_graph_budget_and_constant_scaling(self, client, db_session, assert_num_queries):
        label = "GET /tags/graph"
        budget = QUERY_BUDGETS[label]

        _seed_notes_with_tags_and_links(db_session, count=3, prefix="graph-small")
        clear_api_caches()
        with assert_num_queries(budget, label=label) as small:
            resp = client.get("/tags/graph")
        assert resp.status_code == 200

        _seed_notes_with_tags_and_links(db_session, count=12, prefix="graph-large")
        clear_api_caches()
        with assert_num_queries(budget, label=label) as large:
            resp = client.get("/tags/graph")
        assert resp.status_code == 200
        assert large.count == small.count

    def test_sync_status_budget_and_constant_scaling(self, client, db_session, assert_num_queries):
        label = "GET /sync/status"
        budget = QUERY_BUDGETS[label]

        _seed_notes_with_tags_and_links(db_session, count=3, prefix="sync-small")
        with assert_num_queries(budget, label=label) as small:
            resp = client.get("/sync/status")
        assert resp.status_code == 200

        _seed_notes_with_tags_and_links(db_session, count=17, prefix="sync-large")
        with assert_num_queries(budget, label=label) as large:
            resp = client.get("/sync/status")
        assert resp.status_code == 200
        assert large.count == small.count


# ---------------------------------------------------------------------------
# #2275 — Inbox resolved-path map, bounded wikilink IN(), mood/conflict
#         bounds, vault writer batching
# ---------------------------------------------------------------------------


class TestIssue2275QueryBudgets:
    def test_inbox_budget_constant_in_vault_file_count(self, client, db_session, assert_num_queries):
        """GET /inbox must be O(1) in managed-folder file count: the owner
        map is one query per request, not one scan per walked file."""
        label = "GET /inbox"
        budget = QUERY_BUDGETS[label]
        vault = settings.vault_path

        _seed_inbox_vault_files(db_session, vault, file_count=4, note_count=2)
        with assert_num_queries(budget, label=label) as small:
            resp = client.get("/inbox")
        assert resp.status_code == 200

        _seed_inbox_vault_files(db_session, vault, file_count=16, note_count=8, offset=4)
        with assert_num_queries(budget, label=label) as large:
            resp = client.get("/inbox")
        assert resp.status_code == 200
        assert large.count == small.count, (
            f"{label} query count grew with vault file count ({small.count} -> {large.count}):\n"
            f"{large.format_statements()}"
        )

    def test_mood_stats_budget_bounded_streak_window(self, client, db_session, assert_num_queries):
        """GET /mood/stats stays at agg + one window query: the streak scan
        stops at the first gap instead of hydrating all entry_dates."""
        label = "GET /mood/stats"
        budget = QUERY_BUDGETS[label]
        today = get_logical_today()

        # 30-day active streak + sparse far-back history behind a gap.
        for i in range(30):
            db_session.add(MoodEntry(user_id=1, entry_date=today - timedelta(days=i), score=3))
        for i in range(60, 120, 3):
            db_session.add(MoodEntry(user_id=1, entry_date=today - timedelta(days=i), score=4))
        db_session.commit()

        with assert_num_queries(budget, label=label) as small:
            resp = client.get("/mood/stats")
        assert resp.status_code == 200
        assert resp.json()["streak"] == 30

        # More far-back history still costs one window: the gap stops the scan.
        for i in range(400, 600, 7):
            db_session.add(MoodEntry(user_id=1, entry_date=today - timedelta(days=i), score=2))
        db_session.commit()
        with assert_num_queries(budget, label=label) as large:
            resp = client.get("/mood/stats")
        assert resp.status_code == 200
        assert large.count == small.count

    def test_sync_conflicts_budget_and_constant_scaling(self, client, db_session, assert_num_queries):
        label = "GET /sync/conflicts"
        budget = QUERY_BUDGETS[label]

        _seed_conflicts(db_session, count=3)
        with assert_num_queries(budget, label=label) as small:
            resp = client.get("/sync/conflicts")
        assert resp.status_code == 200
        assert resp.json()["count"] == 3

        _seed_conflicts(db_session, count=17, offset=3)
        with assert_num_queries(budget, label=label) as large:
            resp = client.get("/sync/conflicts")
        assert resp.status_code == 200
        assert resp.json()["count"] == 20
        assert large.count == small.count

    def test_write_objectives_budget_and_constant_scaling(self, client, db_session, assert_num_queries):
        label = "POST /vault/write-objectives"
        budget = QUERY_BUDGETS[label]

        _seed_objective_goals(db_session, count=3)
        with assert_num_queries(budget, label=label) as small:
            resp = client.post("/vault/write-objectives")
        assert resp.status_code == 200
        assert resp.json()["status"] == "ok"

        _seed_objective_goals(db_session, count=17, offset=3)
        with assert_num_queries(budget, label=label) as large:
            resp = client.post("/vault/write-objectives")
        assert resp.status_code == 200
        assert large.count == small.count

    def test_write_skills_budget_and_constant_scaling(self, client, db_session, assert_num_queries):
        label = "POST /vault/write-skills"
        budget = QUERY_BUDGETS[label]

        _seed_skills_and_tags(db_session, count=3)
        with assert_num_queries(budget, label=label) as small:
            resp = client.post("/vault/write-skills")
        assert resp.status_code == 200
        assert resp.json()["status"] == "ok"

        _seed_skills_and_tags(db_session, count=17, offset=3)
        with assert_num_queries(budget, label=label) as large:
            resp = client.post("/vault/write-skills")
        assert resp.status_code == 200
        assert large.count == small.count

    def test_sync_note_links_constant_in_wikilink_count(self, db_session, query_counter):
        """A note stuffed with [[wikilinks]] issues the same bounded
        DELETE + SELECT as a few links — the clause count is no longer
        content-controlled."""
        source = Note(title="link-source", content="", source="joidy")
        db_session.add(source)
        db_session.commit()

        with query_counter() as small:
            sync_note_links(db_session, source.id, " ".join(f"[[missing-{i}]]" for i in range(20)))
        with query_counter() as large:
            sync_note_links(db_session, source.id, " ".join(f"[[missing-{i}]]" for i in range(2000)))
        # Bounded shape regardless of the wikilink count: bulk-delete sync
        # SELECT + DELETE + one IN() SELECT at most (the sync SELECT drops
        # away once the session already expired the link collection).
        assert small.count <= 3
        assert large.count <= 3, f"sync_note_links issued unbounded queries at 2000 wikilinks ({large.count})"


# ---------------------------------------------------------------------------
# #2335 — previously unbudgeted hot paths: note create/update, goal
#         list/create, streak check-in, mood history, sync resolve
# ---------------------------------------------------------------------------


class TestIssue2335QueryBudgets:
    def test_note_create_budget_and_constant_scaling(self, client, db_session, assert_num_queries):
        label = "POST /notes/"
        budget = QUERY_BUDGETS[label]

        _seed_warm_gamification(db_session)
        _seed_notes_with_tags_and_links(db_session, count=3, prefix="create-small")
        with assert_num_queries(budget, label=label) as small:
            resp = client.post(
                "/notes/",
                json={
                    "title": "Budget Create",
                    "content": "Substantial measured create content.",
                    "tags": ["create-budget-small"],
                },
            )
        assert resp.status_code == 201

        # See _seed_warm_gamification: the TTL cache must be re-armed before
        # each measured call or the second run would skip SELECT system_config.
        gamification_engine._db_config_cache = None
        _seed_notes_with_tags_and_links(db_session, count=17, prefix="create-large")
        clear_api_caches()
        with assert_num_queries(budget, label=label) as large:
            resp = client.post(
                "/notes/",
                json={
                    "title": "Budget Create 2",
                    "content": "Substantial measured create content, again.",
                    "tags": ["create-budget-large"],
                },
            )
        assert resp.status_code == 201
        assert large.count == small.count, (
            f"{label} query count grew with rows ({small.count} -> {large.count}):\n{large.format_statements()}"
        )

    def test_note_update_budget_and_constant_scaling(self, client, db_session, assert_num_queries):
        label = "PUT /notes/{id}"
        budget = QUERY_BUDGETS[label]

        _seed_warm_gamification(db_session)
        notes_small = _seed_notes_with_tags_and_links(db_session, count=3, prefix="update-small")
        # Seeded objects are expired by the seeder's commit — resolve ids before
        # the measured block so the refresh SELECT is not counted.
        small_id = notes_small[0].id
        with assert_num_queries(budget, label=label) as small:
            resp = client.put(
                f"/notes/{small_id}",
                json={
                    "title": "Updated Small",
                    "content": "A clearly different update body, well past the edit-delta floor.",
                    "tags": ["update-budget-small"],
                },
            )
        assert resp.status_code == 200

        gamification_engine._db_config_cache = None
        notes_large = _seed_notes_with_tags_and_links(db_session, count=17, prefix="update-large")
        clear_api_caches()
        large_id = notes_large[0].id
        with assert_num_queries(budget, label=label) as large:
            resp = client.put(
                f"/notes/{large_id}",
                json={
                    "title": "Updated Large",
                    "content": "Another clearly different update body, also past the edit-delta floor.",
                    "tags": ["update-budget-large"],
                },
            )
        assert resp.status_code == 200
        assert large.count == small.count, (
            f"{label} query count grew with rows ({small.count} -> {large.count}):\n{large.format_statements()}"
        )

    def test_goals_list_budget_and_constant_scaling(self, client, db_session, assert_num_queries):
        label = "GET /goals/"
        budget = QUERY_BUDGETS[label]

        _seed_goals(db_session, count=3, offset=0)
        with assert_num_queries(budget, label=label) as small:
            resp = client.get("/goals/")
        assert resp.status_code == 200
        assert len(resp.json()) == 3

        _seed_goals(db_session, count=17, offset=3)
        clear_api_caches()
        with assert_num_queries(budget, label=label) as large:
            resp = client.get("/goals/")
        assert resp.status_code == 200
        assert len(resp.json()) == 20
        assert large.count == small.count

    def test_goal_create_budget_and_constant_scaling(self, client, db_session, assert_num_queries):
        label = "POST /goals/"
        budget = QUERY_BUDGETS[label]

        _seed_goals(db_session, count=3, offset=0)
        with assert_num_queries(budget, label=label) as small:
            resp = client.post(
                "/goals/",
                json={"title": "Budget Goal A", "temporality": "DAILY", "target_value": 1},
            )
        assert resp.status_code == 201

        _seed_goals(db_session, count=17, offset=3)
        clear_api_caches()
        with assert_num_queries(budget, label=label) as large:
            resp = client.post(
                "/goals/",
                json={"title": "Budget Goal B", "temporality": "DAILY", "target_value": 1},
            )
        assert resp.status_code == 201
        assert large.count == small.count

    def test_streak_checkin_budget_and_constant_scaling(self, client, db_session, assert_num_queries):
        label = "POST /personal-streaks/{id}/checkin"
        budget = QUERY_BUDGETS[label]

        streak_small = _seed_streak_past_checkins(db_session, name="Checkin Small", count=3)
        small_id = streak_small.id
        with assert_num_queries(budget, label=label) as small:
            resp = client.post(
                f"/personal-streaks/{small_id}/checkin",
                json={"note": "budget check-in", "mood": 4},
            )
        assert resp.status_code == 200

        streak_large = _seed_streak_past_checkins(db_session, name="Checkin Large", count=30)
        clear_api_caches()
        large_id = streak_large.id
        with assert_num_queries(budget, label=label) as large:
            resp = client.post(
                f"/personal-streaks/{large_id}/checkin",
                json={"note": "budget check-in", "mood": 4},
            )
        assert resp.status_code == 200
        assert large.count == small.count, (
            f"{label} query count grew with check-in rows "
            f"({small.count} -> {large.count}):\n{large.format_statements()}"
        )

    def test_mood_history_budget_and_constant_scaling(self, client, db_session, assert_num_queries):
        label = "GET /mood/history"
        budget = QUERY_BUDGETS[label]

        _seed_mood_entries(db_session, count=3, offset=0)
        with assert_num_queries(budget, label=label) as small:
            resp = client.get("/mood/history?days=30")
        assert resp.status_code == 200

        _seed_mood_entries(db_session, count=27, offset=3)
        clear_api_caches()
        with assert_num_queries(budget, label=label) as large:
            resp = client.get("/mood/history?days=30")
        assert resp.status_code == 200
        assert large.count == small.count

    def test_sync_resolve_keep_local_budget(self, client, db_session, assert_num_queries):
        label = "POST /sync/resolve/{id}"
        budget = QUERY_BUDGETS[label]
        note_id = _seed_conflicted_note(db_session)

        with assert_num_queries(budget, label=label):
            resp = client.post(f"/sync/resolve/{note_id}", json={"resolution": "keep_local"})
        assert resp.status_code == 200
        assert resp.json()["status"] == "ok"


# ---------------------------------------------------------------------------
# #2716 — Learning Paths
# ---------------------------------------------------------------------------


def _seed_learn_path(db: Session, *, slug: str, concepts: int, offset: int = 0, user_id: int = 1) -> tuple:
    """One path with a linear A→B→C prerequisite chain + progress on the leaf."""
    from models.learn import Concept, ConceptProgress, LearningPath

    path = LearningPath(slug=slug, title=f"Budget Path {slug}", is_system=True, sort_order=offset)
    db.add(path)
    db.flush()
    chain: list[Concept] = []
    for i in range(concepts):
        concept = Concept(
            path_id=path.id,
            slug=f"{slug}-c{i}",
            title=f"Concept {i}",
            study_items=[f"item-{i}"],
            sort_order=i,
            is_system=True,
        )
        if chain:
            concept.prerequisites.append(chain[-1])
        db.add(concept)
        db.flush()
        chain.append(concept)
    db.add(ConceptProgress(user_id=user_id, concept_id=chain[0].id, state="mastered", done_items=[0]))
    db.commit()
    db.refresh(path)  # keep slug/id loaded — commit expires them for the caller
    return path, chain


class TestLearnQueryBudgets:
    """Every learn read endpoint must stay O(1) as the catalog grows."""

    def test_list_paths_budget_and_constant_scaling(self, client, db_session, assert_num_queries):
        label = "GET /learn/paths"
        budget = QUERY_BUDGETS[label]

        _seed_learn_path(db_session, slug="p-small", concepts=3)
        with assert_num_queries(budget, label=label) as small:
            resp = client.get("/learn/paths")
        assert resp.status_code == 200
        assert len(resp.json()) == 1

        for i in range(3):
            _seed_learn_path(db_session, slug=f"p-large-{i}", concepts=6, offset=i + 1)
        clear_api_caches()
        with assert_num_queries(budget, label=label) as large:
            resp = client.get("/learn/paths")
        assert resp.status_code == 200
        assert len(resp.json()) == 4
        assert large.count == small.count, (
            f"{label} query count grew with rows ({small.count} -> {large.count}):\n{large.format_statements()}"
        )

    def test_path_detail_budget_and_constant_scaling(self, client, db_session, assert_num_queries):
        label = "GET /learn/paths/{slug}"
        budget = QUERY_BUDGETS[label]

        path, _ = _seed_learn_path(db_session, slug="p-detail", concepts=4)
        slug = path.slug  # capture outside the measured block — commits expire ORM attrs
        with assert_num_queries(budget, label=label) as small:
            resp = client.get(f"/learn/paths/{slug}")
        assert resp.status_code == 200
        assert len(resp.json()["concepts"]) == 4

        _seed_learn_path(db_session, slug="p-detail-2", concepts=12, offset=1)
        clear_api_caches()
        with assert_num_queries(budget, label=label) as large:
            resp = client.get(f"/learn/paths/{slug}")
        assert resp.status_code == 200
        assert large.count == small.count

    def test_path_graph_budget(self, client, db_session, assert_num_queries):
        label = "GET /learn/paths/{slug}/graph"
        budget = QUERY_BUDGETS[label]

        path, _ = _seed_learn_path(db_session, slug="p-graph", concepts=6)
        slug = path.slug
        with assert_num_queries(budget, label=label):
            resp = client.get(f"/learn/paths/{slug}/graph")
        assert resp.status_code == 200
        assert len(resp.json()["nodes"]) == 6
        assert len(resp.json()["edges"]) == 5

    def test_global_graph_budget_and_constant_scaling(self, client, db_session, assert_num_queries):
        label = "GET /learn/graph"
        budget = QUERY_BUDGETS[label]

        _seed_learn_path(db_session, slug="p-glob", concepts=3)
        with assert_num_queries(budget, label=label) as small:
            resp = client.get("/learn/graph")
        assert resp.status_code == 200

        for i in range(3):
            _seed_learn_path(db_session, slug=f"p-glob-{i}", concepts=6, offset=i + 1)
        clear_api_caches()
        with assert_num_queries(budget, label=label) as large:
            resp = client.get("/learn/graph")
        assert resp.status_code == 200
        assert large.count == small.count

    def test_next_frontier_budget_and_constant_scaling(self, client, db_session, assert_num_queries):
        label = "GET /learn/next"
        budget = QUERY_BUDGETS[label]

        _seed_learn_path(db_session, slug="p-next", concepts=3)
        with assert_num_queries(budget, label=label) as small:
            resp = client.get("/learn/next")
        assert resp.status_code == 200
        assert len(resp.json()) == 1  # only the newly-unlocked second concept

        for i in range(3):
            _seed_learn_path(db_session, slug=f"p-next-{i}", concepts=6, offset=i + 1)
        clear_api_caches()
        with assert_num_queries(budget, label=label) as large:
            resp = client.get("/learn/next")
        assert resp.status_code == 200
        assert large.count == small.count


# ---------------------------------------------------------------------------
# #2793 — client sync tombstones pull
# ---------------------------------------------------------------------------


def _seed_tombstones(db: Session, *, count: int, offset: int = 0, user_id: int = 1) -> None:
    for i in range(offset, offset + count):
        db.add(
            SyncTombstone(
                entity_type="note",
                entity_id=10_000 + i,
                user_id=user_id,
                deleted_by="api",
            )
        )
    db.commit()


class TestIssue2793QueryBudgets:
    def test_sync_tombstones_budget_and_constant_scaling(self, client, db_session, assert_num_queries):
        label = "GET /sync/tombstones"
        budget = QUERY_BUDGETS[label]

        _seed_tombstones(db_session, count=3)
        with assert_num_queries(budget, label=label) as small:
            resp = client.get("/sync/tombstones")
        assert resp.status_code == 200
        assert len(resp.json()) == 3

        _seed_tombstones(db_session, count=17, offset=3)
        with assert_num_queries(budget, label=label) as large:
            resp = client.get("/sync/tombstones")
        assert resp.status_code == 200
        assert len(resp.json()) == 20
        assert large.count == small.count
