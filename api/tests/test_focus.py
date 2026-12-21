"""Focus Mode v2 backend tests (#1912, Phase 1).

Covers the /focus contract: idempotent session start via client_session_id,
distraction counting + best-effort nag, clean-finish XP award (once),
aggregate stats, ruleset CRUD/presets/export/import validation, and
auth/ownership isolation.
"""

import copy
import json
from datetime import UTC, datetime, timedelta
from unittest.mock import patch
from uuid import uuid4

import pytest
from database import get_db
from fastapi.testclient import TestClient
from main import app
from models.focus import FocusSession
from models.gamification import XPEvent
from services.auth_service import get_current_user, get_current_user_or_internal


def _start(client: TestClient, client_session_id: str | None = None, **kwargs) -> dict:
    body = {"client_session_id": client_session_id or f"focus-{uuid4().hex[:12]}", "planned_minutes": 25}
    body.update(kwargs)
    res = client.post("/focus/sessions", json=body)
    assert res.status_code == 200, res.text
    data: dict = res.json()
    return data


def _backdate_start(db_session, session_id: int, seconds: int) -> None:
    """Move started_at far enough back for a finish payload to be physically possible."""
    stored = db_session.query(FocusSession).filter(FocusSession.id == session_id).one()
    stored.started_at = datetime.now(UTC).replace(tzinfo=None) - timedelta(seconds=seconds + 5)
    db_session.commit()


def _focus_xp_events(db_session, session_id: int):
    events = db_session.query(XPEvent).filter(XPEvent.event_type == "focus_clean_session").all()
    return [e for e in events if json.loads(e.metadata_json or "{}").get("session_id") == session_id]


class TestSessionStart:
    def test_start_creates_active_session(self, client: TestClient):
        data = _start(client, planned_minutes=50)
        assert data["status"] == "active"
        assert data["planned_minutes"] == 50
        assert data["distraction_count"] == 0
        assert data["distraction_events"] == []
        assert data["ended_at"] is None

    def test_start_is_idempotent_by_client_session_id(self, client: TestClient, db_session):
        cid = f"focus-{uuid4().hex[:12]}"
        first = _start(client, cid)
        second = _start(client, cid)
        assert first["id"] == second["id"]
        count = db_session.query(FocusSession).filter(FocusSession.client_session_id == cid).count()
        assert count == 1

    def test_start_rejects_bad_planned_minutes(self, client: TestClient):
        res = client.post("/focus/sessions", json={"client_session_id": "x", "planned_minutes": 0})
        assert res.status_code == 422


class TestEvents:
    def test_distraction_events_increment_count(self, client: TestClient):
        session = _start(client)
        for event_type in ("blur", "nav", "idle"):
            res = client.post(f"/focus/sessions/{session['id']}/events", json={"type": event_type})
            assert res.status_code == 200, res.text
        assert res.json()["distraction_count"] == 3

    def test_return_and_heartbeat_do_not_count(self, client: TestClient):
        session = _start(client)
        for event_type in ("return", "heartbeat"):
            res = client.post(f"/focus/sessions/{session['id']}/events", json={"type": event_type})
            assert res.status_code == 200, res.text
            assert res.json()["distraction_count"] == 0

    def test_events_persisted_in_ledger(self, client: TestClient, db_session):
        session = _start(client)
        client.post(
            f"/focus/sessions/{session['id']}/events",
            json={"type": "blur", "metadata": {"route": "/graph"}},
        )
        stored = db_session.query(FocusSession).filter(FocusSession.id == session["id"]).first()
        assert stored.distraction_events[0]["type"] == "blur"
        assert stored.distraction_events[0]["metadata"] == {"route": "/graph"}

    def test_unknown_event_type_rejected(self, client: TestClient):
        session = _start(client)
        res = client.post(f"/focus/sessions/{session['id']}/events", json={"type": "bogus"})
        assert res.status_code == 422

    def test_event_on_finished_session_rejected(self, client: TestClient):
        session = _start(client)
        client.post(
            f"/focus/sessions/{session['id']}/finish",
            json={"status": "abandoned", "elapsed_seconds": 10},
        )
        res = client.post(f"/focus/sessions/{session['id']}/events", json={"type": "blur"})
        assert res.status_code == 409

    def test_nag_not_sent_when_unconfigured(self, client: TestClient):
        session = _start(client)
        res = client.post(f"/focus/sessions/{session['id']}/events", json={"type": "blur"})
        # No VAPID key / Telegram token in tests → nothing to dispatch.
        assert res.json()["nag_sent"] is False

    def test_nag_failure_does_not_fail_request(self, client: TestClient, monkeypatch):
        session = _start(client)
        monkeypatch.setattr("config.settings.vapid_private_key", "test-key")
        with patch("services.push_service.send_push_to_user", side_effect=RuntimeError("push down")):
            res = client.post(f"/focus/sessions/{session['id']}/events", json={"type": "nav"})
        assert res.status_code == 200
        assert res.json()["distraction_count"] == 1

    def test_nag_throttled_to_one_attempt_per_window(self, client: TestClient, db_session, monkeypatch):
        session = _start(client)
        monkeypatch.setattr("config.settings.vapid_private_key", "test-key")
        sent: list[str] = []

        def fake_push(_db, _user_id, _title, body):
            sent.append(body)

        with patch("services.push_service.send_push_to_user", side_effect=fake_push):
            first = client.post(f"/focus/sessions/{session['id']}/events", json={"type": "blur"})
            second = client.post(f"/focus/sessions/{session['id']}/events", json={"type": "nav"})
        assert first.json()["nag_sent"] is True
        assert second.json()["nag_sent"] is False
        assert len(sent) == 1

        stored = db_session.query(FocusSession).filter(FocusSession.id == session["id"]).first()
        # Deep-copy before mutating: the ledger dicts share identity with the
        # ORM-loaded attribute, so in-place mutation makes the reassignment
        # compare equal and SQLAlchemy emits no UPDATE.
        events = copy.deepcopy(stored.distraction_events or [])
        old_attempt = (datetime.now(UTC) - timedelta(seconds=61)).isoformat()
        for event in events:
            if "nagged_at" in event:
                event["nagged_at"] = old_attempt
        stored.distraction_events = events
        db_session.commit()

        with patch("services.push_service.send_push_to_user", side_effect=fake_push):
            third = client.post(f"/focus/sessions/{session['id']}/events", json={"type": "idle"})
        assert third.status_code == 200, third.text
        assert third.json()["nag_sent"] is True, third.json()
        assert len(sent) == 2

    def test_naive_occurred_at_is_treated_as_utc(self, client: TestClient, db_session):
        session = _start(client)
        res = client.post(
            f"/focus/sessions/{session['id']}/events",
            json={"type": "return", "occurred_at": "2025-01-02T03:04:05"},
        )
        assert res.status_code == 200
        stored = db_session.query(FocusSession).filter(FocusSession.id == session["id"]).first()
        assert stored.distraction_events[0]["occurred_at"] == "2025-01-02T03:04:05+00:00"
        assert stored.distraction_events[0]["recorded_at"].endswith("+00:00")


class TestFinish:
    def test_clean_completion_awards_xp_once(self, client: TestClient, db_session):
        session = _start(client)
        _backdate_start(db_session, session["id"], 1500)
        res = client.post(
            f"/focus/sessions/{session['id']}/finish",
            json={"status": "completed", "elapsed_seconds": 1500, "pomodoros_done": 2},
        )
        assert res.status_code == 200, res.text
        data = res.json()
        assert data["status"] == "completed"
        assert data["xp_events"] == ["focus_clean_session"]
        assert data["xp_awarded"] >= 25

        # Replay: idempotent — no second award.
        res2 = client.post(
            f"/focus/sessions/{session['id']}/finish",
            json={"status": "completed", "elapsed_seconds": 1500},
        )
        assert res2.status_code == 200
        assert res2.json()["xp_awarded"] == 0
        assert len(_focus_xp_events(db_session, session["id"])) == 1

    def test_short_clean_completion_awards_no_bonus(self, client: TestClient, db_session):
        session = _start(client)
        _backdate_start(db_session, session["id"], 60)
        res = client.post(
            f"/focus/sessions/{session['id']}/finish",
            json={"status": "completed", "elapsed_seconds": 60},
        )
        assert res.status_code == 200, res.text
        assert res.json()["xp_events"] == []
        assert res.json()["xp_awarded"] == 0
        assert _focus_xp_events(db_session, session["id"]) == []

    def test_distracted_completion_awards_no_bonus(self, client: TestClient, db_session):
        session = _start(client)
        client.post(f"/focus/sessions/{session['id']}/events", json={"type": "blur"})
        _backdate_start(db_session, session["id"], 1500)
        res = client.post(
            f"/focus/sessions/{session['id']}/finish",
            json={"status": "completed", "elapsed_seconds": 1500},
        )
        assert res.json()["xp_events"] == []
        assert _focus_xp_events(db_session, session["id"]) == []

    def test_abandoned_awards_no_bonus(self, client: TestClient, db_session):
        session = _start(client)
        _backdate_start(db_session, session["id"], 120)
        res = client.post(
            f"/focus/sessions/{session['id']}/finish",
            json={"status": "abandoned", "elapsed_seconds": 120},
        )
        assert res.status_code == 200
        assert res.json()["status"] == "abandoned"
        assert _focus_xp_events(db_session, session["id"]) == []

    def test_impossible_elapsed_rejected(self, client: TestClient):
        session = _start(client)
        res = client.post(
            f"/focus/sessions/{session['id']}/finish",
            json={"status": "completed", "elapsed_seconds": 1500},
        )
        assert res.status_code == 422
        assert "server-side session duration" in res.json()["detail"]

    def test_invalid_status_rejected(self, client: TestClient):
        session = _start(client)
        res = client.post(
            f"/focus/sessions/{session['id']}/finish",
            json={"status": "paused", "elapsed_seconds": 10},
        )
        assert res.status_code == 422


class TestHistoryAndStats:
    def test_sessions_listing_and_pagination(self, client: TestClient):
        ids = [_start(client)["id"] for _ in range(3)]
        res = client.get("/focus/sessions", params={"limit": 2, "offset": 0})
        assert res.status_code == 200
        page = res.json()
        assert len(page) == 2
        assert int(res.headers["X-Total-Count"]) >= 3
        res2 = client.get("/focus/sessions", params={"limit": 200})
        returned_ids = {s["id"] for s in res2.json()}
        assert set(ids) <= returned_ids

    def test_stats_aggregate(self, client: TestClient, db_session):
        s1 = _start(client)
        s2 = _start(client)
        client.post(f"/focus/sessions/{s1['id']}/events", json={"type": "blur"})
        _backdate_start(db_session, s1["id"], 1500)
        _backdate_start(db_session, s2["id"], 300)
        client.post(
            f"/focus/sessions/{s1['id']}/finish",
            json={"status": "completed", "elapsed_seconds": 1500},
        )
        client.post(
            f"/focus/sessions/{s2['id']}/finish",
            json={"status": "abandoned", "elapsed_seconds": 300},
        )
        stats = client.get("/focus/stats").json()
        assert stats["total_sessions"] >= 2
        assert stats["completed_sessions"] >= 1
        assert stats["abandoned_sessions"] >= 1
        assert stats["total_minutes"] >= 30
        assert stats["total_distractions"] >= 1
        assert 0 <= stats["completion_rate"] <= 1
        assert stats["current_streak"] >= 1  # a session completed today
        assert any(d["sessions"] >= 1 for d in stats["by_day"])


class TestRules:
    def test_get_rules_creates_default(self, client: TestClient):
        res = client.get("/focus/rules")
        assert res.status_code == 200
        data = res.json()
        assert data["mode"] == "blocklist"
        assert data["enabled"] is True
        assert data["rules"] == []
        assert data["preset"] == "open-work"

    def test_put_rules_valid(self, client: TestClient):
        res = client.put(
            "/focus/rules",
            json={
                "mode": "blocklist",
                "rules": [
                    {"pattern": "twitter.com", "type": "domain"},
                    {"pattern": "https://mail\\.example\\.com/.*", "type": "regex"},
                ],
                "enabled": True,
                "name": "Custom",
            },
        )
        assert res.status_code == 200, res.text
        assert res.json()["name"] == "Custom"
        assert len(res.json()["rules"]) == 2

    @pytest.mark.parametrize(
        "rules",
        [
            [{"pattern": "not a domain!!", "type": "domain"}],
            [{"pattern": "ftp://x", "type": "url_prefix"}],
            [{"pattern": "(unclosed", "type": "regex"}],
            [{"pattern": "(a+)+", "type": "regex"}],  # catastrophic backtracking
            [{"pattern": "x" * 300, "type": "regex"}],  # overlong
            [{"pattern": "a.com", "type": "domain"}, {"pattern": "a.com", "type": "domain"}],
        ],
    )
    def test_put_rules_rejects_malformed(self, client: TestClient, rules):
        res = client.put("/focus/rules", json={"mode": "blocklist", "rules": rules})
        assert res.status_code == 422

    def test_put_rules_rejects_bad_mode(self, client: TestClient):
        res = client.put("/focus/rules", json={"mode": "everything", "rules": []})
        assert res.status_code == 422

    def test_presets_are_deterministic(self, client: TestClient):
        presets = client.get("/focus/rules/presets").json()
        keys = {p["preset"] for p in presets}
        assert keys == {"deep-work", "study", "open-work"}
        study = next(p for p in presets if p["preset"] == "study")
        assert study["mode"] == "blocklist" and len(study["rules"]) > 0
        deep = next(p for p in presets if p["preset"] == "deep-work")
        assert deep["mode"] == "allowlist"

    def test_export_import_roundtrip(self, client: TestClient):
        client.put(
            "/focus/rules",
            json={
                "mode": "blocklist",
                "rules": [{"pattern": "reddit.com", "type": "domain"}],
                "enabled": False,
                "name": "Roundtrip",
            },
        )
        exported = client.get("/focus/rules/export").json()
        assert exported["version"] == 1
        assert exported["name"] == "Roundtrip"

        res = client.post("/focus/rules/import", content=json.dumps(exported))
        assert res.status_code == 200, res.text
        data = res.json()
        assert data["rules"] == [{"pattern": "reddit.com", "type": "domain"}]
        assert data["enabled"] is False

    def test_import_rejects_invalid_payload(self, client: TestClient):
        assert client.post("/focus/rules/import", content="not json").status_code == 422
        assert client.post("/focus/rules/import", content=json.dumps({"mode": "nope", "rules": []})).status_code == 422
        assert client.post("/focus/rules/import", content=json.dumps([1, 2])).status_code == 422


class TestAuthIsolation:
    def test_unauthenticated_rejected(self, client_no_auth: TestClient):
        res = client_no_auth.post("/focus/sessions", json={"client_session_id": "x", "planned_minutes": 5})
        assert res.status_code == 401
        assert client_no_auth.get("/focus/sessions").status_code == 401
        assert client_no_auth.get("/focus/stats").status_code == 401
        assert client_no_auth.get("/focus/rules").status_code == 401

    def test_other_users_session_not_found(self, client: TestClient, db_session):
        session = _start(client)

        def override_db():
            yield db_session

        def override_user():
            return 2

        original = dict(app.dependency_overrides)
        app.dependency_overrides[get_db] = override_db
        app.dependency_overrides[get_current_user] = override_user
        app.dependency_overrides[get_current_user_or_internal] = override_user
        try:
            with TestClient(app, client=("127.0.0.1", 50000)) as other:
                assert other.post(f"/focus/sessions/{session['id']}/events", json={"type": "blur"}).status_code == 404
                assert (
                    other.post(
                        f"/focus/sessions/{session['id']}/finish",
                        json={"status": "completed", "elapsed_seconds": 1},
                    ).status_code
                    == 404
                )
        finally:
            app.dependency_overrides.clear()
            app.dependency_overrides.update(original)
