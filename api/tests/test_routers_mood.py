"""Router-level tests for the mood GET endpoints (#2281).

``test_mood_service.py`` covers the service layer only (zero ``client.``
calls); the only HTTP-level mood coverage was incidental ``POST /mood/``
inside ``test_routers_personal_streaks.py``. These tests exercise the real
route surface of ``routers/mood.py`` — ``GET /mood/today``, ``/mood/history``
and ``/mood/stats``: serialization, query bounds and auth.
"""

from datetime import timedelta

from fastapi.testclient import TestClient
from models.mood_entry import MoodEntry
from services.timezone_utils import get_logical_today


def _seed(db_session, days_ago: int, score: int, note: str | None = None) -> MoodEntry:
    """Insert a mood entry ``days_ago`` days before the logical today (#1818).

    The conftest ``client`` fixture authenticates as user_id=1.
    """
    entry = MoodEntry(
        user_id=1,
        score=score,
        note=note,
        entry_date=get_logical_today() - timedelta(days=days_ago),
    )
    db_session.add(entry)
    db_session.commit()
    return entry


# ── GET /mood/today ───────────────────────────────────────────────────────────


def test_today_returns_null_when_no_entry(client: TestClient):
    resp = client.get("/mood/today")
    assert resp.status_code == 200
    assert resp.json() is None


def test_today_returns_serialized_entry(client: TestClient):
    create = client.post("/mood/", json={"score": 4, "note": "Solid day"})
    assert create.status_code == 200

    resp = client.get("/mood/today")
    assert resp.status_code == 200
    data = resp.json()
    assert data["score"] == 4
    assert data["note"] == "Solid day"
    assert data["user_id"] == 1
    assert data["entry_date"] == get_logical_today().isoformat()
    assert {"id", "created_at", "updated_at"} <= data.keys()
    assert data["created_at"] is not None


# ── GET /mood/history ─────────────────────────────────────────────────────────


def test_history_empty_returns_empty_list(client: TestClient):
    resp = client.get("/mood/history")
    assert resp.status_code == 200
    assert resp.json() == []


def test_history_returns_entries_oldest_first(client: TestClient, db_session):
    today = get_logical_today()
    _seed(db_session, days_ago=2, score=2)
    _seed(db_session, days_ago=0, score=5, note="today")
    _seed(db_session, days_ago=1, score=3)

    resp = client.get("/mood/history")
    assert resp.status_code == 200
    entries = resp.json()
    assert [e["entry_date"] for e in entries] == [
        (today - timedelta(days=2)).isoformat(),
        (today - timedelta(days=1)).isoformat(),
        today.isoformat(),
    ]
    assert [e["score"] for e in entries] == [2, 3, 5]


def test_history_days_window_excludes_older_entries(client: TestClient, db_session):
    _seed(db_session, days_ago=10, score=1)
    recent = _seed(db_session, days_ago=2, score=4)

    resp = client.get("/mood/history?days=5")
    assert resp.status_code == 200
    assert [e["id"] for e in resp.json()] == [recent.id]


def test_history_days_query_bounds(client: TestClient):
    # ``days`` is bound to 1..366 at the router (Query(ge=1, le=366), #1321).
    assert client.get("/mood/history?days=0").status_code == 422
    assert client.get("/mood/history?days=367").status_code == 422
    assert client.get("/mood/history?days=1").status_code == 200
    assert client.get("/mood/history?days=366").status_code == 200


# ── GET /mood/stats ───────────────────────────────────────────────────────────


def test_stats_empty_returns_zeroes(client: TestClient):
    resp = client.get("/mood/stats")
    assert resp.status_code == 200
    assert resp.json() == {
        "average": 0.0,
        "streak": 0,
        "total_entries": 0,
        "notes_correlation": 0.0,
    }


def test_stats_with_entries(client: TestClient, db_session):
    _seed(db_session, days_ago=0, score=4, note="noted")
    _seed(db_session, days_ago=1, score=2)
    _seed(db_session, days_ago=2, score=3)

    resp = client.get("/mood/stats")
    assert resp.status_code == 200
    data = resp.json()
    assert data["average"] == 3.0
    assert data["streak"] == 3
    assert data["total_entries"] == 3
    assert data["notes_correlation"] == 0.33


def test_stats_streak_allows_today_gap_but_breaks_on_older_gap(client: TestClient, db_session):
    """The streak counts consecutive days ending today *or* yesterday."""
    _seed(db_session, days_ago=1, score=3)
    _seed(db_session, days_ago=2, score=3)
    _seed(db_session, days_ago=4, score=5)  # gap at day-3 breaks the streak

    data = client.get("/mood/stats").json()
    assert data["streak"] == 2
    assert data["total_entries"] == 3


# ── Auth ──────────────────────────────────────────────────────────────────────


def test_get_endpoints_require_auth(client_no_auth):
    for path in ("/mood/today", "/mood/history", "/mood/stats"):
        resp = client_no_auth.get(path)
        assert resp.status_code == 401, path
