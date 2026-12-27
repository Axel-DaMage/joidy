"""Regression tests for issue #2016: xp_events hot-path indexing and queries.

Verifies:
1. ``XPEvent.note_id`` is populated at write time for note-scoped events
   (including follow-on ``daily_activity``, ``streak_milestone_*``, and
   ``streak_freeze_earned`` rows) and for ``note_deleted`` reversals.
2. Note deletion XP reversal and freeze revocation query ``xp_events.note_id``
   directly (no ``metadata_json LIKE`` scan).
3. Alembic migration ``p8q9r0s1t2u3`` adds ``note_id``, backfills valid integer
   ``note_id`` values from ``metadata_json`` while ignoring malformed/non-int
   rows, creates ``ix_xp_events_note_id`` and ``ix_xp_events_type_created_at``,
   and downgrades cleanly.
"""

import importlib.util
from datetime import timedelta
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations
from models.gamification import UserStats, XPEvent
from services.gamification_engine import process_event
from services.note_service import (
    _note_xp_awards_by_note,
    _revoke_freeze_grants_by_note,
    bulk_delete_notes,
    create_note,
    delete_note,
    update_note,
)
from services.timezone_utils import get_logical_today
from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.orm import Session

MIGRATION_PATH = (
    Path(__file__).resolve().parents[1] / "alembic" / "versions" / "p8q9r0s1t2u3_add_xp_event_note_id_and_indexes.py"
)


def _load_migration():
    spec = importlib.util.spec_from_file_location("mig_xp_events_note_id", MIGRATION_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_process_event_populates_note_id_column(db_session: Session):
    """Note-scoped events and their follow-on rows populate xp_events.note_id."""
    yesterday = get_logical_today() - timedelta(days=1)
    # Seed streak=6 yesterday so today's first note hits the 7-day milestone + freeze grant.
    db_session.add(UserStats(id=1, total_xp=0, current_streak=6, longest_streak=6, last_activity_date=yesterday))
    db_session.commit()

    process_event(db_session, "note_created", {"note_id": 42, "content_length": 50})
    process_event(db_session, "pomodoro_completed", {"duration_minutes": 25})
    process_event(db_session, "note_edited", {"note_id": True, "delta_chars": 100})  # bool must not map to 1

    note_rows = db_session.query(XPEvent).filter(XPEvent.note_id == 42).all()
    types = {row.event_type for row in note_rows}
    assert {"note_created", "daily_activity", "streak_milestone_7", "streak_freeze_earned"}.issubset(types)

    pomo = db_session.query(XPEvent).filter(XPEvent.event_type == "pomodoro_completed").one()
    assert pomo.note_id is None

    bool_edit = db_session.query(XPEvent).filter(XPEvent.event_type == "note_edited").one()
    assert bool_edit.note_id is None


def test_delete_note_xp_reversal_uses_indexed_note_id_not_json_like(db_session: Session, _db_engine):
    """Single and bulk note deletion revert exact XP + freezes without LIKE on metadata_json."""
    yesterday = get_logical_today() - timedelta(days=1)
    db_session.add(UserStats(id=1, total_xp=0, current_streak=6, longest_streak=6, last_activity_date=yesterday))
    db_session.commit()

    note, _ = create_note(
        db_session,
        title="Indexed Reversal",
        content="Substantive content long enough to earn XP",
        tags=["perf"],
        source="joidy",
        source_path=None,
        rebuild_derived_data=False,
    )
    update_note(
        db_session,
        note.id,
        title="Indexed Reversal",
        content="Substantive content long enough to earn XP plus a significant edit that exceeds the delta threshold",
        tags=["perf"],
        from_vault=False,
    )

    stats_before = db_session.query(UserStats).filter(UserStats.id == 1).one()
    assert stats_before.total_xp > 0
    assert stats_before.streak_freezes > 0

    xp_queries: list[str] = []

    def _capture(conn, cursor, statement, parameters, context, executemany):
        if "xp_events" in statement and statement.lstrip().upper().startswith("SELECT"):
            xp_queries.append(statement)

    event.listen(_db_engine, "before_cursor_execute", _capture)
    try:
        assert delete_note(db_session, note.id) is True
    finally:
        event.remove(_db_engine, "before_cursor_execute", _capture)

    stats_after = db_session.query(UserStats).filter(UserStats.id == 1).one()
    assert stats_after.total_xp == 0
    assert stats_after.streak_freezes == 0

    deleted_row = db_session.query(XPEvent).filter(XPEvent.event_type == "note_deleted").one()
    assert deleted_row.note_id == note.id

    assert xp_queries, "Expected SELECT queries against xp_events during delete_note"
    for sql in xp_queries:
        assert "metadata_json LIKE" not in sql
        assert "note_id" in sql


def test_bulk_delete_reverts_only_matching_note_ids(db_session: Session):
    """Bulk deletion aggregates per-note XP via note_id and leaves other notes untouched."""
    today = get_logical_today()
    db_session.add(UserStats(id=1, total_xp=0, current_streak=1, longest_streak=1, last_activity_date=today))
    db_session.commit()

    n1, _ = create_note(
        db_session,
        title="Keep",
        content="Substantive content for kept note",
        tags=[],
        source="joidy",
        source_path=None,
        rebuild_derived_data=False,
    )
    n2, _ = create_note(
        db_session,
        title="Drop A",
        content="Substantive content for dropped note A",
        tags=[],
        source="joidy",
        source_path=None,
        rebuild_derived_data=False,
    )
    n3, _ = create_note(
        db_session,
        title="Drop B",
        content="Substantive content for dropped note B",
        tags=[],
        source="joidy",
        source_path=None,
        rebuild_derived_data=False,
    )
    keep_xp = _note_xp_awards_by_note(db_session, {n1.id})[n1.id]
    drop_ids = [n2.id, n3.id]

    assert bulk_delete_notes(db_session, drop_ids) == 2

    stats = db_session.query(UserStats).filter(UserStats.id == 1).one()
    assert stats.total_xp == keep_xp
    deleted_rows = db_session.query(XPEvent).filter(XPEvent.event_type == "note_deleted").all()
    assert {r.note_id for r in deleted_rows} == set(drop_ids)
    assert _revoke_freeze_grants_by_note(db_session, {n1.id}) == 0


def test_migration_backfills_note_id_creates_indexes_and_downgrades():
    """Migration p8q9r0s1t2u3 backfills integer note_id safely and is reversible."""
    engine = create_engine("sqlite:///:memory:")
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                CREATE TABLE xp_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_type VARCHAR(100) NOT NULL,
                    xp INTEGER NOT NULL,
                    metadata_json VARCHAR(500),
                    dedup_key VARCHAR(200),
                    created_at DATETIME
                )
                """
            )
        )
        conn.execute(
            text(
                """
                INSERT INTO xp_events (id, event_type, xp, metadata_json) VALUES
                    (1, 'note_created', 10, '{"note_id": 42, "content_length": 50}'),
                    (2, 'streak_freeze_earned', 0, '{"granted": 1, "note_id": 7}'),
                    (3, 'pomodoro_completed', 15, '{"duration_minutes": 25}'),
                    (4, 'note_edited', 5, '{"note_id": "not-an-int"}'),
                    (5, 'note_edited', 5, '{"note_id": true}'),
                    (6, 'pomodoro_completed', 15, 'not-json'),
                    (7, 'daily_activity', 15, NULL)
                """
            )
        )

    mig = _load_migration()
    with engine.begin() as conn:
        ctx = MigrationContext.configure(conn)
        with Operations.context(ctx):
            mig.upgrade()

    with engine.connect() as conn:
        inspector = inspect(conn)
        cols = {c["name"] for c in inspector.get_columns("xp_events")}
        assert "note_id" in cols
        indexes = {idx["name"] for idx in inspector.get_indexes("xp_events")}
        assert "ix_xp_events_note_id" in indexes
        assert "ix_xp_events_type_created_at" in indexes

        rows = dict(conn.execute(text("SELECT id, note_id FROM xp_events ORDER BY id")).fetchall())
        assert rows == {1: 42, 2: 7, 3: None, 4: None, 5: None, 6: None, 7: None}

    with engine.begin() as conn:
        ctx = MigrationContext.configure(conn)
        with Operations.context(ctx):
            mig.downgrade()

    with engine.connect() as conn:
        inspector = inspect(conn)
        cols = {c["name"] for c in inspector.get_columns("xp_events")}
        assert "note_id" not in cols
        indexes = {idx["name"] for idx in inspector.get_indexes("xp_events")}
        assert "ix_xp_events_note_id" not in indexes
        assert "ix_xp_events_type_created_at" not in indexes
