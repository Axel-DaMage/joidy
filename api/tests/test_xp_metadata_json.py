"""xp_events.metadata_json overflow (#2141).

The column was VARCHAR(500) while callers serialize arbitrary metadata into it
— a max-length (500-char) CalendarTask.title plus JSON keys/escaping lands
above 500 chars, so Postgres raised StringDataRightTruncation (DataError) at
flush and the task-completion request 500ed. The column is now TEXT.

The column-type assertion pins the fix on every dialect; the end-to-end award
test only overflows on Postgres (SQLite does not enforce VARCHAR length).
"""

import datetime as dt
import json

import models  # noqa: F401 — register every table on Base.metadata
from models.calendar_task import CalendarTask
from models.gamification import XPEvent
from sqlalchemy import Text


def test_metadata_json_column_is_text():
    """The 500-char bound is gone — pin the Text type so it cannot regress."""
    assert isinstance(XPEvent.__table__.c.metadata_json.type, Text)


def test_completing_task_with_max_length_title_succeeds(db_session):
    """Acceptance: completing a task with a 500-char title succeeds.

    json.dumps of {"task_id", "title", "date"} with a 500-char title is
    ~550 chars — over the old VARCHAR(500) bound.
    """
    from routers.calendar_tasks import _award_task_xp

    long_title = "x" * 500
    task = CalendarTask(title=long_title, date=dt.date(2099, 7, 20))
    db_session.add(task)
    db_session.commit()

    _award_task_xp(db_session, task)
    db_session.commit()

    event = db_session.query(XPEvent).filter(XPEvent.dedup_key == f"calendar_task:{task.id}").one()
    stored = json.loads(event.metadata_json)
    assert stored["title"] == long_title
    assert len(event.metadata_json) > 500


def test_process_event_stores_oversized_metadata(db_session):
    """Direct engine path: metadata larger than the old bound round-trips."""
    from services.gamification_engine import process_event

    result = process_event(
        db_session,
        "note_created",
        {"content_length": 100, "note_id": 1, "blob": "y" * 600},
    )

    assert result.xp_awarded > 0
    event = db_session.query(XPEvent).filter(XPEvent.event_type == "note_created").one()
    assert json.loads(event.metadata_json)["blob"] == "y" * 600
