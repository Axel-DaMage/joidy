"""System streaks (#1815): seeded ``daily_ritual`` row, mutation guards,
strict reset semantics, and the migration that introduces them.

Covers:
- ``ensure_system_streak`` / ``record_system_checkin`` service contract.
- Strict ``current_streak`` derivation (a missed day resets to 0 while
  ``best_streak`` / ``total_checkins`` are never reset).
- HTTP guards: DELETE / archive / locked PUT fields / manual checkin /
  undo_checkin / freeze are all rejected for ``is_system`` rows while
  cosmetic updates stay allowed.
- The Alembic migration itself: adds both columns, seeds exactly one
  ``daily_ritual`` row on a fresh and on a populated database, and the seed
  statement is idempotent.
"""

import importlib.util
from datetime import timedelta
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from fastapi.testclient import TestClient
from models.personal_streaks import PersonalStreak, StreakCheckIn
from services.personal_streak_service import (
    DAILY_RITUAL_SYSTEM_KEY,
    compute_system_streak,
    ensure_system_streak,
    record_system_checkin,
)
from services.timezone_utils import get_logical_today
from sqlalchemy import create_engine, inspect, text

MIGRATION_PATH = Path(__file__).resolve().parents[1] / "alembic" / "versions" / "j1k2l3m4n5o6_add_system_streaks.py"


def _load_migration():
    spec = importlib.util.spec_from_file_location("j1k2l3m4n5o6_add_system_streaks", MIGRATION_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ── Service layer ─────────────────────────────────────────────────────────────


def test_ensure_system_streak_creates_and_is_idempotent(db_session):
    streak = ensure_system_streak(db_session, DAILY_RITUAL_SYSTEM_KEY)
    assert streak.is_system is True
    assert streak.system_key == DAILY_RITUAL_SYSTEM_KEY
    assert streak.frequency == "daily"

    again = ensure_system_streak(db_session, DAILY_RITUAL_SYSTEM_KEY)
    assert again.id == streak.id
    assert db_session.query(PersonalStreak).filter_by(system_key=DAILY_RITUAL_SYSTEM_KEY).count() == 1


def test_record_system_checkin_creates_checkin(db_session):
    today = get_logical_today()
    streak = record_system_checkin(db_session, DAILY_RITUAL_SYSTEM_KEY, today)

    checkins = db_session.query(StreakCheckIn).filter_by(streak_id=streak.id).all()
    assert len(checkins) == 1
    assert checkins[0].check_date == today
    assert streak.total_checkins == 1
    assert streak.best_streak == 1


def test_record_system_checkin_idempotent_same_day(db_session):
    today = get_logical_today()
    streak = record_system_checkin(db_session, DAILY_RITUAL_SYSTEM_KEY, today, note="first")
    streak = record_system_checkin(db_session, DAILY_RITUAL_SYSTEM_KEY, today, note="second")

    checkins = db_session.query(StreakCheckIn).filter_by(streak_id=streak.id).all()
    assert len(checkins) == 1
    assert checkins[0].note == "second"
    assert streak.total_checkins == 1


def test_record_system_checkin_accumulates_and_tracks_best(db_session):
    today = get_logical_today()
    for i in range(3):
        streak = record_system_checkin(db_session, DAILY_RITUAL_SYSTEM_KEY, today - timedelta(days=i))
    assert streak.total_checkins == 3
    assert streak.best_streak == 3


def test_compute_system_streak_reset_on_missed_day():
    today = get_logical_today()
    # Run of 3 days ending the day before yesterday → today's run is dead.
    dates = [today - timedelta(days=d) for d in (2, 3, 4)]
    current, longest = compute_system_streak(dates, today=today)
    assert current == 0
    assert longest == 3

    # Same run ending yesterday: still alive until today's cutoff passes.
    dates = [today - timedelta(days=d) for d in (1, 2, 3)]
    current, _ = compute_system_streak(dates, today=today)
    assert current == 3

    # Run ending today.
    dates = [today - timedelta(days=d) for d in (0, 1, 2)]
    current, _ = compute_system_streak(dates, today=today)
    assert current == 3

    assert compute_system_streak([], today=today) == (0, 0)


def test_reset_never_touches_best_or_total(db_session):
    today = get_logical_today()
    # 5-day run ending 2 days ago → the counter is now broken.
    for i in range(2, 7):
        record_system_checkin(db_session, DAILY_RITUAL_SYSTEM_KEY, today - timedelta(days=i))
    streak = ensure_system_streak(db_session, DAILY_RITUAL_SYSTEM_KEY)
    assert streak.best_streak == 5
    assert streak.total_checkins == 5

    # A fresh check-in after the break starts a new run at 1; history stays.
    streak = record_system_checkin(db_session, DAILY_RITUAL_SYSTEM_KEY, today)
    current, longest = compute_system_streak([c.check_date for c in streak.checkins])
    assert current == 1
    assert longest == 5
    assert streak.best_streak == 5
    assert streak.total_checkins == 6


# ── HTTP guards ───────────────────────────────────────────────────────────────


@pytest.fixture
def system_streak_id(client: TestClient, db_session) -> int:
    return int(ensure_system_streak(db_session, DAILY_RITUAL_SYSTEM_KEY).id)


def test_list_exposes_system_flags_and_pins_first(client: TestClient, system_streak_id):
    client.post("/personal-streaks/", json={"name": "Regular A"})
    client.post("/personal-streaks/", json={"name": "Regular B"})

    resp = client.get("/personal-streaks/")
    assert resp.status_code == 200
    streaks = resp.json()

    first = streaks[0]
    assert first["id"] == system_streak_id
    assert first["is_system"] is True
    assert first["system_key"] == DAILY_RITUAL_SYSTEM_KEY
    for s in streaks[1:]:
        assert s["is_system"] is False
        assert s["system_key"] is None


def test_delete_system_streak_forbidden(client: TestClient, system_streak_id, db_session):
    resp = client.delete(f"/personal-streaks/{system_streak_id}")
    assert resp.status_code == 403
    assert db_session.get(PersonalStreak, system_streak_id) is not None


def test_archive_system_streak_forbidden(client: TestClient, system_streak_id):
    resp = client.put(f"/personal-streaks/{system_streak_id}", json={"is_archived": True})
    assert resp.status_code == 403
    assert client.get("/personal-streaks/").json()[0]["is_archived"] is False


def test_update_system_streak_rejects_locked_fields(client: TestClient, system_streak_id):
    locked_payloads = [
        {"name": "New Name"},
        {"category": "fitness"},
        {"frequency": "weekly"},
        {"frequency_days": 5},
        {"snowball_mode": True},
        {"offset": 10},
        {"start_date": "2000-01-01"},
        {"target_date": "2030-01-01"},
        {"freeze_count": 3},
    ]
    for payload in locked_payloads:
        resp = client.put(f"/personal-streaks/{system_streak_id}", json=payload)
        assert resp.status_code == 403, f"{payload} should be rejected, got {resp.status_code}"


def test_update_system_streak_allows_cosmetic_fields(client: TestClient, system_streak_id):
    resp = client.put(
        f"/personal-streaks/{system_streak_id}",
        json={
            "emoji": "🔥",
            "icon": "Sunrise",
            "color": "#123456",
            "theme": "minimal",
            "description": "Custom note",
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["emoji"] == "🔥"
    assert data["icon"] == "Sunrise"
    assert data["color"] == "#123456"
    assert data["theme"] == "minimal"
    assert data["description"] == "Custom note"


def test_update_system_streak_allows_unchanged_locked_fields(client: TestClient, system_streak_id):
    """The edit form re-sends the whole payload — identical locked values
    must not be rejected."""
    current = next(s for s in client.get("/personal-streaks/").json() if s["id"] == system_streak_id)
    resp = client.put(
        f"/personal-streaks/{system_streak_id}",
        json={
            "name": current["name"],
            "category": current["category"],
            "frequency": current["frequency"],
            "frequency_days": current["frequency_days"],
            "snowball_mode": current["snowball_mode"],
            "offset": current["offset"],
            "is_archived": False,
            "emoji": "🌙",
        },
    )
    assert resp.status_code == 200
    assert resp.json()["emoji"] == "🌙"


def test_checkin_system_streak_forbidden(client: TestClient, system_streak_id, db_session):
    resp = client.post(
        f"/personal-streaks/{system_streak_id}/checkin",
        json={"check_date": get_logical_today().isoformat()},
    )
    assert resp.status_code == 403
    assert db_session.query(StreakCheckIn).filter_by(streak_id=system_streak_id).count() == 0


def test_undo_checkin_system_streak_forbidden(client: TestClient, system_streak_id, db_session):
    # Even with a real check-in present, undo stays forbidden.
    record_system_checkin(db_session, DAILY_RITUAL_SYSTEM_KEY, get_logical_today())
    resp = client.delete(f"/personal-streaks/{system_streak_id}/checkin")
    assert resp.status_code == 403
    assert db_session.query(StreakCheckIn).filter_by(streak_id=system_streak_id).count() == 1


def test_freeze_system_streak_forbidden(client: TestClient, system_streak_id):
    resp = client.post(f"/personal-streaks/{system_streak_id}/freeze")
    assert resp.status_code == 403


def test_system_streak_current_resets_in_response(client: TestClient, system_streak_id, db_session):
    """A run that ended before yesterday must surface current_streak=0."""
    today = get_logical_today()
    for i in range(2, 5):
        record_system_checkin(db_session, DAILY_RITUAL_SYSTEM_KEY, today - timedelta(days=i))

    data = next(s for s in client.get("/personal-streaks/").json() if s["id"] == system_streak_id)
    assert data["current_streak"] == 0
    assert data["best_streak"] == 3
    assert data["total_checkins"] == 3


def test_normal_streak_unaffected_by_guards(client: TestClient):
    """Regular streaks keep full mutation rights (regression check)."""
    resp = client.post("/personal-streaks/", json={"name": "Normal", "freeze_count": 1})
    assert resp.status_code == 201
    streak_id = resp.json()["id"]
    assert resp.json()["is_system"] is False

    assert client.put(f"/personal-streaks/{streak_id}", json={"name": "Renamed"}).status_code == 200
    assert (
        client.post(
            f"/personal-streaks/{streak_id}/checkin",
            json={"check_date": get_logical_today().isoformat()},
        ).status_code
        == 200
    )
    assert client.delete(f"/personal-streaks/{streak_id}/checkin").status_code == 200
    assert client.post(f"/personal-streaks/{streak_id}/freeze").status_code == 200
    assert client.delete(f"/personal-streaks/{streak_id}").status_code == 204


# ── Migration ─────────────────────────────────────────────────────────────────

_PRE_MIGRATION_DDL = """
CREATE TABLE personal_streaks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name VARCHAR NOT NULL,
    emoji VARCHAR,
    icon VARCHAR,
    description VARCHAR,
    color VARCHAR,
    theme VARCHAR,
    category VARCHAR,
    start_date DATE,
    target_date DATE,
    offset INTEGER,
    frequency VARCHAR,
    frequency_days INTEGER,
    snowball_mode BOOLEAN,
    is_archived BOOLEAN,
    best_streak INTEGER,
    total_checkins INTEGER,
    freeze_count INTEGER,
    freeze_used INTEGER,
    created_at DATETIME
)
"""


def _run_migration(engine):
    """Execute the real migration's upgrade() against ``engine``."""
    mig = _load_migration()
    with engine.connect() as conn:
        ctx = MigrationContext.configure(conn)
        with Operations.context(ctx):
            mig.upgrade()
        conn.commit()
    return mig


def _ritual_rows(engine):
    with engine.connect() as conn:
        return conn.execute(text("SELECT * FROM personal_streaks WHERE system_key = 'daily_ritual'")).fetchall()


def test_migration_adds_columns_and_seeds_on_fresh_db():
    engine = create_engine("sqlite:///:memory:")
    with engine.connect() as conn:
        conn.execute(text(_PRE_MIGRATION_DDL))
        conn.commit()

    mig = _run_migration(engine)

    with engine.connect() as conn:
        cols = {c["name"] for c in inspect(conn).get_columns("personal_streaks")}
    assert {"is_system", "system_key"} <= cols

    rows = _ritual_rows(engine)
    assert len(rows) == 1
    seeded = rows[0]._mapping
    assert seeded["is_system"] in (True, 1)
    assert seeded["name"] == "Ritual Diario"
    assert seeded["frequency"] == "daily"

    # Re-running the seed statement must not duplicate the row.
    with engine.connect() as conn:
        conn.execute(text(mig._SEED_SQL))
        conn.commit()
    assert len(_ritual_rows(engine)) == 1


def test_migration_seeds_on_existing_db_without_touching_user_rows():
    engine = create_engine("sqlite:///:memory:")
    with engine.connect() as conn:
        conn.execute(text(_PRE_MIGRATION_DDL))
        conn.execute(
            text(
                "INSERT INTO personal_streaks (name, emoji, category, frequency) "
                "VALUES ('User Streak', '💧', 'salud', 'daily')"
            )
        )
        conn.commit()

    _run_migration(engine)

    with engine.connect() as conn:
        user_row = conn.execute(
            text("SELECT is_system, system_key FROM personal_streaks WHERE name = 'User Streak'")
        ).one()
        total = conn.execute(text("SELECT COUNT(*) FROM personal_streaks")).scalar()

    # Existing rows backfill to is_system=false / NULL system_key.
    assert user_row[0] in (False, 0)
    assert user_row[1] is None
    assert total == 2
    assert len(_ritual_rows(engine)) == 1
