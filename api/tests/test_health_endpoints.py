"""Tests for #1291 — /health and /health/ready must return fixed reason
strings instead of raw exception text (information disclosure).

#2280 follow-up: /health/ready now returns only a coarse ``status`` — the
per-component ``checks`` map leaked ai-service reachability and cache
internals to unauthenticated callers, so it is logged server-side instead.
"""

from unittest.mock import MagicMock, patch

import database
from fastapi.testclient import TestClient

_BOOM = "boom-internal-detail-9f8e7d"  # sentinel that must never leak


def _failing_engine(exc):
    fake = MagicMock()
    fake.connect.side_effect = exc
    return fake


def test_db_failure_health_returns_fixed_reason(client: TestClient):
    """A DB outage surfaces as 'db_unreachable' — never raw exception text."""
    with patch.object(database, "engine", _failing_engine(RuntimeError(_BOOM))):
        resp = client.get("/health")

    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "degraded"
    assert body["checks"]["database"] == "db_unreachable"
    assert _BOOM not in resp.text
    assert "RuntimeError" not in resp.text


def test_db_failure_health_ready_returns_coarse_status(client: TestClient):
    """A DB outage degrades /health/ready without leaking component detail."""
    with patch.object(database, "engine", _failing_engine(RuntimeError(_BOOM))):
        resp = client.get("/health/ready")

    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "degraded"
    assert "checks" not in body
    assert _BOOM not in resp.text
    assert "RuntimeError" not in resp.text


def test_health_ready_never_leaks_exception_text(client: TestClient):
    """The coarse /health/ready body carries no exception fragments (#2280)."""
    with patch.object(database, "engine", _failing_engine(ConnectionError(_BOOM))):
        resp = client.get("/health/ready")

    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "degraded"
    assert set(body.keys()) == {"status"}
    assert _BOOM not in resp.text
    assert "ConnectionError" not in resp.text
