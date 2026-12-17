"""Endpoint tests for the Google Calendar sync router (#1134).

Uses the shared ``client`` fixture (auth mocked to user 1). Google HTTP
traffic is mocked at the service boundary.
"""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

from models.google_calendar_event import GoogleCalendarEvent
from models.google_calendar_sync import GoogleCalendarSyncState
from services import google_token_service as gts


def test_calendar_status_empty(client):
    resp = client.get("/integrations/google/calendar/status")
    assert resp.status_code == 200
    body = resp.json()
    assert body["connected"] is False
    assert body["calendars"] == 0
    assert body["cached_events"] == 0
    assert body["last_synced_at"] is None


def test_calendar_status_false_when_expired_grant_cannot_refresh(client, db_session, monkeypatch):
    """Calendar status must reflect whether the stored Google grant still
    works, not merely whether ciphertext exists in the database."""
    monkeypatch.setattr("config.settings.secret_key", "test-secret")
    gts.store_tokens(
        db_session,
        access_token="EXPIRED_ACCESS",
        refresh_token="REVOKED_REFRESH",
        expires_in=-100,
        token_type="Bearer",
        scope="calendar",
    )

    with patch("services.google_token_service.refresh_access_token", new=AsyncMock(return_value=None)):
        resp = client.get("/integrations/google/calendar/status")

    assert resp.status_code == 200
    assert resp.json()["connected"] is False


def test_calendar_sync_not_connected_returns_401(client):
    with patch("services.google_calendar_service.get_valid_access_token", new=AsyncMock(return_value=None)):
        resp = client.post("/integrations/google/calendar/sync")
    assert resp.status_code == 401


def test_calendar_sync_returns_summary(client):
    summary = {
        "synced_at": datetime.now(UTC).isoformat(),
        "calendars": [{"calendar_id": "primary", "synced": 3, "deleted": 1, "incremental": False}],
    }
    with (
        patch("services.google_calendar_service.get_valid_access_token", new=AsyncMock(return_value="tok")),
        patch(
            "services.google_calendar_service.gs.list_calendars",
            new=AsyncMock(return_value=[{"id": "primary", "primary": True}]),
        ),
        patch("services.google_calendar_service.sync_calendar", new=AsyncMock(return_value=summary["calendars"][0])),
    ):
        resp = client.post("/integrations/google/calendar/sync")
    assert resp.status_code == 200
    body = resp.json()
    assert body["synced_at"]
    assert body["calendars"][0]["calendar_id"] == "primary"
    assert body["calendars"][0]["synced"] == 3


def test_calendar_events_returns_cached(client, db_session):
    now = datetime.now(UTC)
    db_session.add(
        GoogleCalendarEvent(
            user_id=1,
            calendar_id="primary",
            google_id="ev-1",
            summary="Reunión",
            all_day=False,
            status="confirmed",
            start_at=now + timedelta(days=1),
            end_at=now + timedelta(days=1, hours=1),
        )
    )
    db_session.commit()

    resp = client.get("/integrations/google/calendar/events")
    assert resp.status_code == 200
    events = resp.json()
    assert len(events) == 1
    assert events[0]["google_id"] == "ev-1"
    assert events[0]["summary"] == "Reunión"
    assert events[0]["calendar_id"] == "primary"
    assert events[0]["all_day"] is False


def test_calendar_events_filters_by_range(client, db_session):
    now = datetime.now(UTC)
    for gid, days in (("past", -5), ("soon", 1), ("far", 60)):
        db_session.add(
            GoogleCalendarEvent(
                user_id=1,
                calendar_id="primary",
                google_id=gid,
                status="confirmed",
                start_at=now + timedelta(days=days),
            )
        )
    db_session.commit()

    start = now + timedelta(days=-1)
    end = now + timedelta(days=7)
    resp = client.get(
        "/integrations/google/calendar/events",
        params={"start": start.isoformat(), "end": end.isoformat()},
    )
    assert resp.status_code == 200
    assert [e["google_id"] for e in resp.json()] == ["soon"]


def test_calendar_events_resolves_color(client, db_session):
    now = datetime.now(UTC)
    db_session.add(GoogleCalendarSyncState(user_id=1, calendar_id="primary", background_color="#123456"))
    db_session.add(
        GoogleCalendarEvent(
            user_id=1,
            calendar_id="primary",
            google_id="ev-cal",
            status="confirmed",
            start_at=now + timedelta(days=1),
        )
    )
    db_session.add(
        GoogleCalendarEvent(
            user_id=1,
            calendar_id="primary",
            google_id="ev-own",
            status="confirmed",
            start_at=now + timedelta(days=1),
            color_id="9",
        )
    )
    db_session.commit()

    resp = client.get("/integrations/google/calendar/events")
    assert resp.status_code == 200
    by_gid = {e["google_id"]: e for e in resp.json()}
    # No event colorId → inherits the calendar backgroundColor.
    assert by_gid["ev-cal"]["color"] == "#123456"
    # Event colorId wins over the calendar color (Blueberry palette entry).
    assert by_gid["ev-own"]["color"] == "#5484ed"


def test_calendar_events_requires_auth(client_no_auth):
    resp = client_no_auth.get("/integrations/google/calendar/events")
    assert resp.status_code in (401, 403)


def test_calendar_delete_event_success_clears_cache(client, db_session):
    now = datetime.now(UTC)
    db_session.add(
        GoogleCalendarEvent(
            user_id=1,
            calendar_id="primary",
            google_id="ev-delete",
            status="confirmed",
            start_at=now + timedelta(days=1),
        )
    )
    db_session.commit()

    with (
        patch("routers.integrations.google._access_token", new=AsyncMock(return_value="tok")),
        patch("services.google_calendar_service.gs.delete_event", new=AsyncMock(return_value=None)),
    ):
        resp = client.delete("/integrations/google/calendar/events/ev-delete?calendar_id=primary")

    assert resp.status_code == 200
    assert resp.json()["status"] == "deleted"
    assert db_session.query(GoogleCalendarEvent).filter(GoogleCalendarEvent.google_id == "ev-delete").count() == 0


def test_calendar_delete_event_remote_404_still_clears_cache(client, db_session):
    import httpx

    now = datetime.now(UTC)
    db_session.add(
        GoogleCalendarEvent(
            user_id=1,
            calendar_id="primary",
            google_id="ev-stale",
            status="confirmed",
            start_at=now + timedelta(days=1),
        )
    )
    db_session.commit()
    request = httpx.Request("DELETE", "https://example.invalid/event")
    response = httpx.Response(404, request=request)

    def raise_404(*_args, **_kwargs):
        raise httpx.HTTPStatusError("missing", request=request, response=response)

    with (
        patch("routers.integrations.google._access_token", new=AsyncMock(return_value="tok")),
        patch("services.google_calendar_service.gs.delete_event", new=AsyncMock(side_effect=raise_404)),
    ):
        resp = client.delete("/integrations/google/calendar/events/ev-stale?calendar_id=primary")

    assert resp.status_code == 200
    assert resp.json()["status"] == "deleted"
    assert db_session.query(GoogleCalendarEvent).filter(GoogleCalendarEvent.google_id == "ev-stale").count() == 0


def test_calendar_delete_event_remote_410_still_clears_cache(client, db_session):
    """410 Gone is Google's tombstone for already-deleted events — deleting
    one must be idempotent (drop the stale cache row), not a hard error."""
    import httpx

    now = datetime.now(UTC)
    db_session.add(
        GoogleCalendarEvent(
            user_id=1,
            calendar_id="primary",
            google_id="ev-tombstone",
            status="confirmed",
            start_at=now + timedelta(days=1),
        )
    )
    db_session.commit()
    request = httpx.Request("DELETE", "https://example.invalid/event")
    response = httpx.Response(410, request=request)

    def raise_410(*_args, **_kwargs):
        raise httpx.HTTPStatusError("gone", request=request, response=response)

    with (
        patch("routers.integrations.google._access_token", new=AsyncMock(return_value="tok")),
        patch("services.google_calendar_service.gs.delete_event", new=AsyncMock(side_effect=raise_410)),
    ):
        resp = client.delete("/integrations/google/calendar/events/ev-tombstone?calendar_id=primary")

    assert resp.status_code == 200
    assert resp.json()["status"] == "deleted"
    assert db_session.query(GoogleCalendarEvent).filter(GoogleCalendarEvent.google_id == "ev-tombstone").count() == 0
