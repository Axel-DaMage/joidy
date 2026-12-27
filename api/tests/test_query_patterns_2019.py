"""Regression tests for query-pattern bundle (#2019).

Covers all 6 items:
1. Composite index ``xp_events(event_type, created_at)`` and index ``notes(source)``
2. ``GET /goals/streak`` distinct-date SQL aggregation
3. ``GET /focus/stats`` SQL aggregation for totals, by_day, by_hour, and streaks
4. ``GET /calendar/tasks`` bounded ``limit``/``offset`` pagination + headers
5. ``GET /notes/`` default ``limit=100``
6. ``GET /tags/graph`` builds tagged edges from ``note.tags`` without an extra ``note_tags`` table scan
"""

from datetime import UTC, date, datetime, timedelta

from fastapi.testclient import TestClient
from models.calendar_task import CalendarTask
from models.focus import FOCUS_ABANDONED, FOCUS_ACTIVE, FOCUS_COMPLETED, FocusSession
from models.gamification import XPEvent
from models.goal import Goal, GoalState, GoalTemporality
from models.note import Note, NoteTag, Tag
from routers.tags import _cached_tag_graph
from services.focus_service import get_stats
from services.goal_service import get_goal_streak
from services.timezone_utils import get_local_today, get_logical_today
from sqlalchemy import event
from sqlalchemy.orm import Session


def test_item1_indexes_declared_on_models():
    xp_indexes = {idx.name: [col.name for col in idx.columns] for idx in XPEvent.__table__.indexes}
    assert xp_indexes.get("ix_xp_events_event_type_created_at") == ["event_type", "created_at"]

    note_indexes = {idx.name: [col.name for col in idx.columns] for idx in Note.__table__.indexes}
    assert note_indexes.get("ix_notes_source") == ["source"]


def test_item2_goal_streak_distinct_dates_and_runs(db_session: Session):
    today = get_local_today()
    # Two completions on today, one yesterday, a 1-day gap, then a 3-day older run.
    dates_and_times = [
        datetime(today.year, today.month, today.day, 9, 0),
        datetime(today.year, today.month, today.day, 18, 0),
        datetime.combine(today - timedelta(days=1), datetime.min.time()) + timedelta(hours=12),
        datetime.combine(today - timedelta(days=3), datetime.min.time()) + timedelta(hours=10),
        datetime.combine(today - timedelta(days=4), datetime.min.time()) + timedelta(hours=10),
        datetime.combine(today - timedelta(days=5), datetime.min.time()) + timedelta(hours=10),
    ]
    for idx, ts in enumerate(dates_and_times):
        db_session.add(
            Goal(
                title=f"Daily {idx}",
                temporality=GoalTemporality.DAILY,
                state=GoalState.COMPLETED,
                completed_at=ts,
            )
        )
    # Non-daily completed goal on the gap day must not bridge the streak.
    db_session.add(
        Goal(
            title="Weekly filler",
            temporality=GoalTemporality.WEEKLY,
            state=GoalState.COMPLETED,
            completed_at=datetime.combine(today - timedelta(days=2), datetime.min.time()) + timedelta(hours=12),
        )
    )
    # Active daily goal without completed_at must be ignored.
    db_session.add(
        Goal(
            title="Still active",
            temporality=GoalTemporality.DAILY,
            state=GoalState.ACTIVE,
            completed_at=None,
        )
    )
    db_session.commit()

    statements: list[str] = []
    engine = db_session.get_bind()

    def _capture(_conn, _cursor, statement, _params, _ctx, _executemany):
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", _capture)
    try:
        result = get_goal_streak(db_session)
    finally:
        event.remove(engine, "before_cursor_execute", _capture)

    assert result == {"current_streak": 2, "best_streak": 3}
    selects = [s for s in statements if s.lstrip().upper().startswith("SELECT")]
    assert len(selects) == 1
    assert "DISTINCT" in selects[0].upper()


def test_item3_focus_stats_sql_aggregation(db_session: Session):
    assert get_stats(db_session, user_id=999) == {
        "total_sessions": 0,
        "active_sessions": 0,
        "completed_sessions": 0,
        "abandoned_sessions": 0,
        "clean_sessions": 0,
        "total_minutes": 0.0,
        "total_distractions": 0,
        "completion_rate": 0.0,
        "current_streak": 0,
        "longest_streak": 0,
        "by_day": [],
        "by_hour": [],
    }

    today = get_logical_today()

    def _utc_at(day: date, hour: int) -> datetime:
        return datetime(day.year, day.month, day.day, hour, 0, tzinfo=UTC).replace(tzinfo=None)

    # User 1 sessions:
    # - today: 1 clean completed (1500s), 1 distracted completed (900s, 2 distractions), 1 active (1 distraction)
    # - yesterday: 1 clean completed (1800s)
    # - 3 days ago (gap on -2): 1 abandoned (600s, 1 distraction) -> does not count for streak
    # - 4, 5, 6 days ago: 3 consecutive completed days -> longest_streak = 3, current_streak = 2
    rows = [
        FocusSession(
            user_id=1,
            client_session_id="s-today-clean",
            started_at=_utc_at(today, 14),
            ended_at=_utc_at(today, 14),
            planned_minutes=25,
            elapsed_seconds=1500,
            status=FOCUS_COMPLETED,
            distraction_count=0,
        ),
        FocusSession(
            user_id=1,
            client_session_id="s-today-dist",
            started_at=_utc_at(today, 14),
            ended_at=_utc_at(today, 14),
            planned_minutes=15,
            elapsed_seconds=900,
            status=FOCUS_COMPLETED,
            distraction_count=2,
        ),
        FocusSession(
            user_id=1,
            client_session_id="s-active",
            started_at=_utc_at(today, 16),
            ended_at=None,
            planned_minutes=25,
            elapsed_seconds=120,
            status=FOCUS_ACTIVE,
            distraction_count=1,
        ),
        FocusSession(
            user_id=1,
            client_session_id="s-yday",
            started_at=_utc_at(today - timedelta(days=1), 10),
            ended_at=_utc_at(today - timedelta(days=1), 10),
            planned_minutes=30,
            elapsed_seconds=1800,
            status=FOCUS_COMPLETED,
            distraction_count=0,
        ),
        FocusSession(
            user_id=1,
            client_session_id="s-abandoned",
            started_at=_utc_at(today - timedelta(days=3), 10),
            ended_at=_utc_at(today - timedelta(days=3), 10),
            planned_minutes=25,
            elapsed_seconds=600,
            status=FOCUS_ABANDONED,
            distraction_count=1,
        ),
        *[
            FocusSession(
                user_id=1,
                client_session_id=f"s-old-{d}",
                started_at=_utc_at(today - timedelta(days=d), 10),
                ended_at=_utc_at(today - timedelta(days=d), 10),
                planned_minutes=25,
                elapsed_seconds=1500,
                status=FOCUS_COMPLETED,
                distraction_count=0,
            )
            for d in (4, 5, 6)
        ],
        # Other user's session must be excluded.
        FocusSession(
            user_id=2,
            client_session_id="s-other-user",
            started_at=_utc_at(today, 14),
            ended_at=_utc_at(today, 14),
            planned_minutes=60,
            elapsed_seconds=3600,
            status=FOCUS_COMPLETED,
            distraction_count=5,
        ),
    ]
    db_session.add_all(rows)
    db_session.commit()

    stats = get_stats(db_session, user_id=1)
    assert stats["total_sessions"] == 8
    assert stats["active_sessions"] == 1
    assert stats["completed_sessions"] == 6
    assert stats["abandoned_sessions"] == 1
    assert stats["clean_sessions"] == 5
    # Finished elapsed: 1500 + 900 + 1800 + 600 + 3*1500 = 9300s = 155.0m
    assert stats["total_minutes"] == 155.0
    # Total distractions across ALL sessions (including active): 2 + 1 + 1 = 4
    assert stats["total_distractions"] == 4
    assert stats["completion_rate"] == round(6 / 7, 3)
    assert stats["current_streak"] == 2
    assert stats["longest_streak"] == 3
    # 6 distinct finished days (today, -1, -3, -4, -5, -6), sorted ascending
    assert len(stats["by_day"]) == 6
    assert [d["day"] for d in stats["by_day"]] == sorted(d["day"] for d in stats["by_day"])
    today_bucket = next(d for d in stats["by_day"] if d["day"] == today.isoformat())
    assert today_bucket["sessions"] == 2
    assert today_bucket["minutes"] == 40
    assert today_bucket["distractions"] == 2
    # Two distinct hours (10 and 14 in UTC; shifted consistently in any tz), sorted ascending
    assert len(stats["by_hour"]) == 2
    assert [h["hour"] for h in stats["by_hour"]] == sorted(h["hour"] for h in stats["by_hour"])
    assert sum(h["sessions"] for h in stats["by_hour"]) == 7


def test_item4_calendar_tasks_pagination(client: TestClient, db_session: Session):
    for i in range(5):
        db_session.add(CalendarTask(title=f"Task {i}", date=date(2099, 8, 1 + i)))
    db_session.commit()

    # Default bounded call with no params attaches pagination headers.
    res_default = client.get("/calendar/tasks")
    assert res_default.status_code == 200
    assert len(res_default.json()) == 5
    assert res_default.headers["X-Total-Count"] == "5"
    assert res_default.headers["X-Page-Size"] == "200"
    assert res_default.headers["X-Page-Offset"] == "0"
    assert res_default.headers["X-Has-More"] == "false"

    # Explicit pagination window.
    res_page1 = client.get("/calendar/tasks", params={"limit": 2, "offset": 0})
    assert res_page1.status_code == 200
    assert len(res_page1.json()) == 2
    assert res_page1.headers["X-Total-Count"] == "5"
    assert res_page1.headers["X-Has-More"] == "true"

    res_page3 = client.get("/calendar/tasks", params={"limit": 2, "offset": 4})
    assert res_page3.status_code == 200
    assert len(res_page3.json()) == 1
    assert res_page3.headers["X-Has-More"] == "false"

    # Date-bounded range queries default to 1000 so busy calendar months aren't truncated at 200.
    res_range = client.get("/calendar/tasks", params={"start": "2099-08-01", "end": "2099-08-31"})
    assert res_range.status_code == 200
    assert len(res_range.json()) == 5
    assert res_range.headers["X-Page-Size"] == "1000"

    # Validation bounds.
    assert client.get("/calendar/tasks", params={"limit": 0}).status_code == 422
    assert client.get("/calendar/tasks", params={"limit": 1001}).status_code == 422
    assert client.get("/calendar/tasks", params={"offset": -1}).status_code == 422


def test_item5_notes_default_limit_is_100(client: TestClient, db_session: Session):
    db_session.add_all([Note(title=f"Note {i}", content="body") for i in range(105)])
    db_session.commit()

    res_default = client.get("/notes/")
    assert res_default.status_code == 200
    assert len(res_default.json()) == 100
    assert res_default.headers["X-Page-Size"] == "100"
    assert res_default.headers["X-Total-Count"] == "105"
    assert res_default.headers["X-Has-More"] == "true"

    res_explicit = client.get("/notes/", params={"limit": 105})
    assert res_explicit.status_code == 200
    assert len(res_explicit.json()) == 105
    assert res_explicit.headers["X-Has-More"] == "false"


def test_item6_tag_graph_avoids_redundant_note_tags_scan(client: TestClient, db_session: Session):
    tag = Tag(name="python")
    note = Note(title="Async IO", content="details")
    db_session.add_all([tag, note])
    db_session.flush()
    db_session.add(NoteTag(note_id=note.id, tag_id=tag.id))
    db_session.commit()

    _cached_tag_graph.cache_clear()
    statements: list[str] = []
    engine = db_session.get_bind()

    def _capture(_conn, _cursor, statement, _params, _ctx, _executemany):
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", _capture)
    try:
        res = client.get("/tags/graph")
    finally:
        event.remove(engine, "before_cursor_execute", _capture)

    assert res.status_code == 200
    data = res.json()
    tagged_edges = [e for e in data["edges"] if e["type"] == "tagged"]
    assert tagged_edges == [{"source": note.id, "target": -tag.id, "type": "tagged", "weight": 1}]

    # Only the selectinload (with WHERE note_tags.note_id IN (...)) and tag count
    # join should touch note_tags — never an unfiltered `FROM note_tags` full scan.
    full_note_tag_scans = [
        s for s in statements if "FROM note_tags" in s and "WHERE" not in s.upper() and "JOIN" not in s.upper()
    ]
    assert full_note_tag_scans == []
