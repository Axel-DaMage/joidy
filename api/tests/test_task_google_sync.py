"""Unit tests for the joidy → Google Calendar task mirror (#task-google-sync)."""

import asyncio
import datetime as dt

import httpx
import pytest
from models.calendar_task import CalendarTask, CalendarTaskPriority
from models.google_calendar_sync import GoogleCalendarSyncState
from services import task_google_sync as tgs


def _make_task(db_session, **kwargs):
    kwargs.setdefault("title", "Mirror me")
    kwargs.setdefault("date", dt.date(2099, 7, 20))
    task = CalendarTask(**kwargs)
    db_session.add(task)
    db_session.commit()
    return task


def _fake_token(monkeypatch, token="tok"):
    async def _token(db):
        return token

    monkeypatch.setattr(tgs, "get_valid_access_token", _token)


def test_payload_is_all_day_with_exclusive_end(db_session):
    task = _make_task(db_session)
    payload = tgs._event_payload(task)
    assert payload["start"] == {"date": "2099-07-20"}
    assert payload["end"] == {"date": "2099-07-21"}
    assert payload["summary"] == "Mirror me"
    assert payload["transparency"] == "opaque"
    assert "timeZone" not in str(payload["start"])


def test_payload_done_task_is_transparent(db_session):
    task = _make_task(db_session, done=True)
    assert tgs._event_payload(task)["transparency"] == "transparent"


def test_payload_with_times_is_a_timed_event(db_session):
    """#2483: start_time must produce a real dateTime event — the old
    all-day flattening dropped the schedule in Google."""
    task = _make_task(db_session, start_time=dt.time(9, 30), end_time=dt.time(11, 0))
    payload = tgs._event_payload(task)
    tz = tgs.get_user_tz().key
    assert payload["start"] == {"dateTime": "2099-07-20T09:30:00", "timeZone": tz}
    assert payload["end"] == {"dateTime": "2099-07-20T11:00:00", "timeZone": tz}
    # Times live in start/end now — description only carries the task's own text.
    assert "description" not in payload


def test_payload_timed_without_end_defaults_to_one_hour(db_session):
    task = _make_task(db_session, start_time=dt.time(9, 30))
    payload = tgs._event_payload(task)
    assert payload["end"]["dateTime"] == "2099-07-20T10:30:00"


def test_payload_passes_editor_fields_through(db_session):
    """#2483: description/location/attendees were silently dropped."""
    task = _make_task(
        db_session,
        description="Bring the deck",
        location="Room 4",
        attendees="a@x.com, b@y.com ,",
    )
    payload = tgs._event_payload(task)
    assert payload["description"] == "Bring the deck"
    assert payload["location"] == "Room 4"
    assert payload["attendees"] == [{"email": "a@x.com"}, {"email": "b@y.com"}]


def test_color_id_prefers_custom_color(db_session):
    task = _make_task(db_session, color="#d9534f", priority=CalendarTaskPriority.LOW)
    # #d9534f is closest to Google Tomato ("11"), not the LOW fallback.
    assert tgs.task_color_id(task) == "11"


def test_color_id_falls_back_to_priority(db_session):
    assert tgs.task_color_id(_make_task(db_session, priority=CalendarTaskPriority.URGENT)) == "11"
    assert tgs.task_color_id(_make_task(db_session, priority=CalendarTaskPriority.LOW)) == "8"
    assert tgs.task_color_id(_make_task(db_session, color="var(--accent)")) == "9"


def test_nearest_color_id_rejects_garbage():
    assert tgs.gcs.nearest_color_id("not-a-color") is None
    assert tgs.gcs.nearest_color_id("#fff") == "8"  # #ffffff → Graphite


def test_sync_creates_event_and_stores_id(db_session, monkeypatch):
    _fake_token(monkeypatch)
    seen = {}

    async def _create(token, calendar_id, payload):
        seen["calendar_id"] = calendar_id
        seen["payload"] = payload
        return {"id": "gev-1"}

    monkeypatch.setattr(tgs.gs, "create_event", _create)
    task = _make_task(db_session)
    asyncio.run(tgs._sync_async(db_session, task))
    db_session.refresh(task)
    assert task.google_event_id == "gev-1"
    assert seen["calendar_id"] == "primary"
    assert seen["payload"]["start"] == {"date": "2099-07-20"}


def test_sync_patches_existing_event(db_session, monkeypatch):
    _fake_token(monkeypatch)
    calls = {"patch": 0, "create": 0}

    async def _patch(token, calendar_id, event_id, payload):
        calls["patch"] += 1
        calls["event_id"] = event_id
        return {"id": event_id}

    async def _create(token, calendar_id, payload):
        calls["create"] += 1
        return {"id": "should-not-happen"}

    monkeypatch.setattr(tgs.gs, "patch_event", _patch)
    monkeypatch.setattr(tgs.gs, "create_event", _create)
    task = _make_task(db_session, google_event_id="gev-old")
    asyncio.run(tgs._sync_async(db_session, task))
    assert calls["patch"] == 1 and calls["create"] == 0
    assert calls["event_id"] == "gev-old"


def test_sync_recreates_on_remote_404(db_session, monkeypatch):
    _fake_token(monkeypatch)

    async def _patch(token, calendar_id, event_id, payload):
        raise httpx.HTTPStatusError(
            "gone",
            request=httpx.Request("PATCH", "https://example.com"),
            response=httpx.Response(404),
        )

    async def _create(token, calendar_id, payload):
        return {"id": "gev-new"}

    monkeypatch.setattr(tgs.gs, "patch_event", _patch)
    monkeypatch.setattr(tgs.gs, "create_event", _create)
    task = _make_task(db_session, google_event_id="gev-deleted")
    asyncio.run(tgs._sync_async(db_session, task))
    db_session.refresh(task)
    assert task.google_event_id == "gev-new"


def test_sync_unschedules_deletes_remote(db_session, monkeypatch):
    _fake_token(monkeypatch)
    deleted = []

    async def _delete(token, calendar_id, event_id):
        deleted.append(event_id)

    monkeypatch.setattr(tgs.gs, "delete_event", _delete)
    task = _make_task(db_session, date=None, google_event_id="gev-x")
    asyncio.run(tgs._sync_async(db_session, task))
    db_session.refresh(task)
    assert deleted == ["gev-x"]
    assert task.google_event_id is None


def test_sync_without_token_is_noop(db_session, monkeypatch):
    _fake_token(monkeypatch, token=None)
    called = []

    async def _create(token, calendar_id, payload):
        called.append(1)
        return {"id": "x"}

    monkeypatch.setattr(tgs.gs, "create_event", _create)
    task = _make_task(db_session)
    asyncio.run(tgs._sync_async(db_session, task))
    assert called == []


def test_sync_swallows_google_errors(db_session, monkeypatch):
    _fake_token(monkeypatch)

    async def _boom(token, calendar_id, payload):
        raise RuntimeError("google down")

    monkeypatch.setattr(tgs.gs, "create_event", _boom)
    task = _make_task(db_session)
    # Must not raise — CRUD stays intact.
    asyncio.run(tgs._sync_async(db_session, task))


@pytest.mark.parametrize(
    "priority,color,expected",
    [
        (CalendarTaskPriority.LOW, None, "8"),
        (CalendarTaskPriority.MEDIUM, None, "9"),
        (CalendarTaskPriority.HIGH, None, "6"),
        (CalendarTaskPriority.URGENT, None, "11"),
        (CalendarTaskPriority.MEDIUM, "#ff0000", "11"),  # pure red → Tomato
    ],
)
def test_task_color_id_mapping(priority, color, expected):
    task = CalendarTask(title="t", date=dt.date(2099, 1, 1), priority=priority, color=color)
    assert tgs.task_color_id(task) == expected


# ── Offline queue ─────────────────────────────────────────────────────────────


class FakeGoogle:
    """In-memory calendar; ``down`` makes every call fail like an outage."""

    def __init__(self, monkeypatch):
        self.events: dict[str, dict] = {}
        self.down = False
        self.connected = True
        self.lose_create_response = False
        monkeypatch.setattr(tgs, "get_valid_access_token", self._token)
        monkeypatch.setattr(tgs.gs, "create_event", self._create)
        monkeypatch.setattr(tgs.gs, "patch_event", self._patch)
        monkeypatch.setattr(tgs.gs, "delete_event", self._delete)

    @staticmethod
    def _error(code: int) -> httpx.HTTPStatusError:
        return httpx.HTTPStatusError(
            str(code), request=httpx.Request("POST", "https://example.com"), response=httpx.Response(code)
        )

    def _check(self):
        if self.down:
            raise self._error(503)

    async def _token(self, db):
        return "tok" if self.connected else None

    async def _create(self, token, calendar_id, payload):
        self._check()
        if payload["summary"] == "bad":
            raise self._error(400)
        event_id = payload.get("id", "generated")
        if event_id in self.events:
            raise self._error(409)
        self.events[event_id] = payload
        if self.lose_create_response:
            raise httpx.ReadTimeout("lost")
        return {"id": event_id}

    async def _patch(self, token, calendar_id, event_id, payload):
        self._check()
        if event_id not in self.events:
            raise self._error(404)
        self.events[event_id].update(payload)
        return {"id": event_id}

    async def _delete(self, token, calendar_id, event_id):
        self._check()
        if self.events.pop(event_id, None) is None:
            raise self._error(410)

    def titles(self):
        return sorted(e["summary"] for e in self.events.values())


@pytest.fixture
def google(db_session, monkeypatch):
    db_session.add(GoogleCalendarSyncState(user_id=1, calendar_id="primary"))
    db_session.commit()
    return FakeGoogle(monkeypatch)


def test_change_made_offline_is_sent_after_reconnecting(db_session, google):
    google.connected = False
    task = _make_task(db_session, title="Offline")
    tgs.sync_task(db_session, task)
    assert task.google_sync_pending is True
    assert tgs.flush_pending(db_session) == 0

    google.connected = True
    assert tgs.flush_pending(db_session) == 1
    db_session.refresh(task)
    assert task.google_sync_pending is False
    assert list(google.events) == [task.google_event_id]


def test_only_the_latest_offline_state_is_sent(db_session, google):
    task = _make_task(db_session, title="v1")
    tgs.sync_task(db_session, task)
    google.down = True
    for title in ("v2", "v3"):
        task.title = title
        db_session.commit()
        tgs.sync_task(db_session, task)
    assert google.titles() == ["v1"]

    google.down = False
    assert tgs.flush_pending(db_session) == 1
    assert google.titles() == ["v3"]


def test_offline_deletion_reaches_google(db_session, google):
    task = _make_task(db_session)
    tgs.sync_task(db_session, task)
    google.connected = False
    tgs.unpublish_task(db_session, task)
    db_session.delete(task)
    db_session.commit()
    assert len(google.events) == 1
    assert tgs.pending_count(db_session) == 1

    google.connected = True
    tgs.flush_pending(db_session)
    assert google.events == {}
    assert tgs.pending_count(db_session) == 0


def test_lost_create_response_does_not_duplicate(db_session, google):
    google.lose_create_response = True
    task = _make_task(db_session)
    tgs.sync_task(db_session, task)
    assert task.google_sync_pending is True

    google.lose_create_response = False
    tgs.flush_pending(db_session)
    db_session.refresh(task)
    assert list(google.events) == [task.google_event_id]


def test_deleting_after_a_lost_create_response_leaves_nothing_behind(db_session, google):
    google.lose_create_response = True
    task = _make_task(db_session)
    tgs.sync_task(db_session, task)
    tgs.unpublish_task(db_session, task)
    assert google.events == {}


def test_rejected_task_does_not_block_the_rest(db_session, google):
    google.connected = False
    bad = _make_task(db_session, title="bad", date=dt.date(2099, 1, 1))
    good = _make_task(db_session, title="good", date=dt.date(2099, 1, 2))
    for task in (bad, good):
        tgs.sync_task(db_session, task)

    google.connected = True
    tgs.flush_pending(db_session)
    assert google.titles() == ["good"]
    assert tgs.pending_count(db_session) == 0


def test_outage_during_flush_keeps_the_queue(db_session, google):
    google.connected = False
    tgs.sync_task(db_session, _make_task(db_session))
    google.connected = True
    google.down = True
    assert tgs.flush_pending(db_session) == 0
    assert tgs.pending_count(db_session) == 1


def test_republishing_cancels_a_queued_deletion(db_session, google):
    task = _make_task(db_session)
    tgs.sync_task(db_session, task)
    google.down = True
    tgs.unpublish_task(db_session, task)
    db_session.commit()
    google.down = False
    tgs.sync_task(db_session, task)
    tgs.flush_pending(db_session)
    assert list(google.events) == [task.google_event_id]


def test_nothing_is_queued_when_google_was_never_linked(db_session, monkeypatch):
    FakeGoogle(monkeypatch).connected = False
    task = _make_task(db_session)
    tgs.sync_task(db_session, task)
    assert task.google_sync_pending is False


# ── #2272: shared sync loop + lock-free HTTP ────────────────────────────────


def test_sync_calls_share_one_persistent_loop(db_session, google, monkeypatch):
    """#2272: sync coroutines run on a dedicated long-lived loop so the
    ``http_client`` pools bound to it survive across invocations — the old
    per-call ``asyncio.run`` spawned a throwaway loop (and a throwaway
    AsyncClient) for every mutation."""
    loops = []
    real_token = google._token

    async def _token(db):
        loops.append(asyncio.get_running_loop())
        return await real_token(db)

    monkeypatch.setattr(tgs, "get_valid_access_token", _token)

    task = _make_task(db_session)
    tgs.sync_task(db_session, task)
    tgs.sync_task(db_session, task)

    assert len(loops) == 2
    assert loops[0] is loops[1]
    assert loops[0].is_running()


def test_concurrent_edit_during_push_keeps_winner_pending(db_session, google, monkeypatch):
    """#2272: the FOR UPDATE lock is released before the Google call, so an
    edit committed mid-push wins — the write-back detects the changed row and
    leaves its ``google_sync_pending`` flag for the next flush instead of
    clobbering it."""
    task = _make_task(db_session, title="v1")
    tgs.queue_sync(db_session, task)
    db_session.commit()

    entered = asyncio.Event()
    gate = asyncio.Event()
    real_create = google._create

    async def gated_create(token, calendar_id, payload):
        entered.set()
        await gate.wait()
        return await real_create(token, calendar_id, payload)

    monkeypatch.setattr(tgs.gs, "create_event", gated_create)

    async def run():
        push = asyncio.ensure_future(tgs._push(db_session, "tok", task.id))
        await entered.wait()
        # Concurrent edit lands while the Google call is in flight.
        task.title = "v2"
        task.google_sync_pending = True
        db_session.commit()
        gate.set()
        await push

    asyncio.run(run())

    db_session.refresh(task)
    # The created event id is still recorded (the winner's re-push patches it)
    # but the winner's pending flag survives — v1 was what Google got.
    assert task.google_event_id == tgs._new_event_id(task)
    assert task.google_sync_pending is True
    assert google.events[task.google_event_id]["summary"] == "v1"

    # The next flush patches the same event with the winning state.
    assert tgs.flush_pending(db_session) == 1
    db_session.refresh(task)
    assert task.google_sync_pending is False
    assert google.events[task.google_event_id]["summary"] == "v2"
