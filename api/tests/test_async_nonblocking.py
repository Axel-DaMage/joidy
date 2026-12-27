"""Regression tests for #2018: async handlers/services must not block the event loop with sync DB I/O."""

from __future__ import annotations

import asyncio
import importlib.util
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
CHECKER_PATH = REPO_ROOT / "scripts" / "check_async_blocking_db.py"


def _load_checker():
    spec = importlib.util.spec_from_file_location("check_async_blocking_db", CHECKER_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_no_sync_db_calls_in_async_handlers_or_services():
    """Static AST guard: zero direct sync DB calls inside async def across api/."""
    checker = _load_checker()
    violations = checker.scan_api(REPO_ROOT / "api")
    assert violations == [], "Sync DB call(s) found inside async def:\n" + "\n".join(violations)


def test_checker_catches_blocking_patterns(tmp_path: Path):
    """Sanity-check that the AST guard flags direct db.* and unawaited db helper calls."""
    checker = _load_checker()
    routers = tmp_path / "routers"
    routers.mkdir()
    bad_file = routers / "bad.py"
    bad_file.write_text(
        "async def handler(db):\n    rows = db.query(object).all()\n    helper(db)\n    return rows\n",
        encoding="utf-8",
    )
    violations = checker.scan_file(bad_file, tmp_path)
    assert len(violations) == 2
    assert any("db.query()" in v for v in violations)
    assert any("helper" in v for v in violations)


async def _run_with_heartbeat(coro):
    """Run ``coro`` concurrently with a 10ms event-loop heartbeat and return ``(result, ticks)``.

    If ``coro`` blocks the event loop with synchronous work, the heartbeat task
    cannot advance until ``coro`` finishes (yielding 0-1 ticks). When sync work
    is offloaded via ``asyncio.to_thread``, the heartbeat ticks freely.
    """
    ticks = 0
    stop = asyncio.Event()

    async def heartbeat():
        nonlocal ticks
        while not stop.is_set():
            await asyncio.sleep(0.01)
            ticks += 1

    hb = asyncio.create_task(heartbeat())
    try:
        result = await coro
    finally:
        stop.set()
        await hb
    return result, ticks


@pytest.mark.asyncio
async def test_analytics_dashboard_does_not_block_event_loop():
    """GET /analytics/dashboard offloads sync analytics queries via asyncio.to_thread."""
    from routers import analytics

    def slow_db_loader(db, user_id, days):
        time.sleep(0.08)
        return {
            "system": {"total_notes": 1},
            "activity": [],
            "mood": {"stats": {}, "history": []},
            "usage": {},
        }

    async def fake_ai_usage():
        return {"available": False}

    with (
        patch.object(analytics, "_load_dashboard_db", side_effect=slow_db_loader),
        patch.object(analytics, "_ai_usage", side_effect=fake_ai_usage),
    ):
        result, ticks = await _run_with_heartbeat(analytics.get_dashboard(days=30, db=MagicMock(), user_id=1))

    assert result["system"] == {"total_notes": 1}
    assert result["ai_usage"] == {"available": False}
    assert ticks >= 3, f"Event loop was blocked during analytics dashboard DB load (only {ticks} ticks)"


@pytest.mark.asyncio
async def test_notes_semantic_search_does_not_block_event_loop():
    """POST /notes/search/semantic offloads pgvector DB work via asyncio.to_thread."""
    from routers import notes

    class _FakeResp:
        def raise_for_status(self):
            return None

        def json(self):
            return {"embedding": [0.1, 0.2]}

    class _FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def post(self, *args, **kwargs):
            return _FakeResp()

    async def fake_ai_available():
        return True

    def slow_search_db(db, embedding, threshold, limit):
        time.sleep(0.08)
        return [{"note": {"id": 1, "title": "Test"}, "score": 0.9}]

    req = notes.SemanticSearchRequest(query="hello", threshold=0.5, limit=5)
    with (
        patch.object(notes, "ai_module_available", side_effect=fake_ai_available),
        patch.object(notes, "http_client", return_value=_FakeClient()),
        patch.object(notes, "_semantic_search_db", side_effect=slow_search_db),
    ):
        result, ticks = await _run_with_heartbeat(notes.semantic_search(req=req, db=MagicMock()))

    assert len(result["results"]) == 1
    assert ticks >= 3, f"Event loop was blocked during semantic search DB query (only {ticks} ticks)"


@pytest.mark.asyncio
async def test_focus_record_event_does_not_block_event_loop():
    """POST /focus/sessions/{id}/events offloads focus_service.record_event via asyncio.to_thread."""
    from routers import focus

    fake_session = SimpleNamespace(id=1, distraction_count=0)

    def slow_record_event(*args, **kwargs):
        time.sleep(0.08)
        return fake_session, False

    data = SimpleNamespace(type="window_change", occurred_at=None, metadata=None)
    with patch.object(focus.focus_service, "record_event", side_effect=slow_record_event):
        result, ticks = await _run_with_heartbeat(
            focus.record_event(session_id=1, data=data, db=MagicMock(), user_id=1)
        )

    assert result["session_id"] == 1
    assert result["nag_sent"] is False
    assert ticks >= 3, f"Event loop was blocked during focus event DB write (only {ticks} ticks)"


@pytest.mark.asyncio
async def test_google_token_service_does_not_block_event_loop():
    """google_token_service.get_valid_access_token offloads token lookup via asyncio.to_thread."""
    from datetime import UTC, datetime, timedelta

    from services import google_token_service as gts

    fake_row = SimpleNamespace(
        access_token="live-token",
        refresh_token_encrypted="enc",
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )

    def slow_get_stored_token(db):
        time.sleep(0.08)
        return fake_row

    with patch.object(gts, "get_stored_token", side_effect=slow_get_stored_token):
        token, ticks = await _run_with_heartbeat(gts.get_valid_access_token(MagicMock()))

    assert token == "live-token"
    assert ticks >= 3, f"Event loop was blocked during token DB lookup (only {ticks} ticks)"
