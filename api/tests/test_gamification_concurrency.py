"""Concurrency regression tests for the gamification ledgers (#2138).

``process_event`` / ``consume_streak_freeze`` mutate the shared singleton
``user_stats`` row and the ``streak_records`` ledger with a
read-modify-write cycle; concurrent requests used to overwrite each
other's deltas. The mutation paths now take ``SELECT ... FOR UPDATE`` row
locks, serializing every award on the stats row.

The threaded tests need a backend that honours row locks: PostgreSQL in CI
(``DATABASE_URL``). They are skipped on the local SQLite fallback, where
the locking clause is a no-op by design.
"""

import os
import threading
from datetime import timedelta

import pytest
from models.gamification import StreakRecord, UserStats, XPEvent
from repositories import UserStatsRepository
from services.gamification_engine import consume_streak_freeze, process_event
from services.timezone_utils import get_logical_today
from sqlalchemy.orm import sessionmaker

requires_postgres = pytest.mark.skipif(
    not os.getenv("DATABASE_URL", "").startswith("postgresql"),
    reason="SELECT ... FOR UPDATE row locks need PostgreSQL (SQLite ignores the clause)",
)


def _run_parallel(fn, workers: int) -> tuple[list[BaseException], list]:
    """Run ``fn`` in ``workers`` threads released simultaneously by a barrier."""
    barrier = threading.Barrier(workers)
    errors: list[BaseException] = []
    results: list = []
    lock = threading.Lock()

    def worker() -> None:
        try:
            barrier.wait(timeout=10)
            out = fn()
            with lock:
                results.append(out)
        except BaseException as exc:  # noqa: BLE001 — collect and assert below
            with lock:
                errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(workers)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    return errors, results


def test_get_or_create_for_update_returns_row(db_session):
    """The lock flag is a no-op on SQLite, but the call path must still work."""
    stats = UserStatsRepository(db_session).get_or_create(for_update=True)
    assert stats.id is not None
    again = UserStatsRepository(db_session).get_or_create(for_update=True)
    assert again.id == stats.id


@requires_postgres
@pytest.mark.real_commit
def test_concurrent_xp_awards_sum_correctly(db_session, _db_engine):
    """Simultaneous first-of-day awards must all land in ``total_xp`` (#2138).

    The stats row is seeded up front so every worker takes the FOR UPDATE
    lock on it (the create-race on an absent row is covered separately by
    the #2139 get_or_create hardening).
    """
    db_session.add(UserStats(id=1, total_xp=0, current_streak=0))
    db_session.commit()
    make_session = sessionmaker(bind=_db_engine)

    def award() -> int:
        with make_session() as session:
            return process_event(session, "note_created", {"content_length": 80}).xp_awarded

    errors, awarded = _run_parallel(award, workers=4)
    assert errors == []
    assert all(xp > 0 for xp in awarded)

    db_session.expire_all()
    stats = db_session.query(UserStats).filter_by(id=1).one()
    assert stats.total_xp == sum(awarded)
    assert stats.current_streak == 1

    # Exactly one streak_records row for the day, and the first-of-day
    # daily bonus was paid exactly once — both dedup invariants hold under
    # the row lock. The record's ledger excludes the bonus (it is written
    # before daily_xp is folded into the award), so xp_earned is
    # total_xp minus the daily_activity award.
    today = get_logical_today()
    records = db_session.query(StreakRecord).filter_by(activity_date=today).all()
    assert len(records) == 1
    daily_rows = db_session.query(XPEvent).filter(XPEvent.event_type == "daily_activity").all()
    assert len(daily_rows) == 1
    assert records[0].xp_earned == stats.total_xp - daily_rows[0].xp


@requires_postgres
@pytest.mark.real_commit
def test_streak_freeze_cannot_be_double_spent(db_session, _db_engine):
    """Two concurrent spends of a single stocked freeze: exactly one wins."""
    today = get_logical_today()
    db_session.add(
        UserStats(
            id=1,
            total_xp=0,
            current_streak=5,
            streak_freezes=1,
            last_activity_date=today - timedelta(days=3),
        )
    )
    db_session.commit()
    make_session = sessionmaker(bind=_db_engine)

    def spend() -> bool:
        with make_session() as session:
            return bool(consume_streak_freeze(session)["ok"])

    errors, oks = _run_parallel(spend, workers=2)
    assert errors == []
    assert sorted(oks) == [False, True]

    db_session.expire_all()
    stats = db_session.query(UserStats).filter_by(id=1).one()
    assert stats.streak_freezes == 0
    assert stats.streak_freezes_used == 1
    consumed = db_session.query(XPEvent).filter(XPEvent.event_type == "streak_freeze_consumed").count()
    assert consumed == 1
