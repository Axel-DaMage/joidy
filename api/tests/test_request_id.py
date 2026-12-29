"""Tests for X-Request-ID validation (#1323) and propagation (#2281).

Only well-formed IDs (^[A-Za-z0-9-]{1,64}$) may be reflected into the
response, logs and upstream calls; anything else is replaced by a
server-generated UUID.
"""

import logging
import re

from middleware.correlation_id import CorrelationLogFilter

_UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


def test_absent_request_id_is_generated(client):
    resp = client.get("/notes/")
    assert _UUID_RE.match(resp.headers["X-Request-ID"])


def test_valid_request_id_is_reflected(client):
    resp = client.get("/notes/", headers={"X-Request-ID": "req-ABC-123"})
    assert resp.headers["X-Request-ID"] == "req-ABC-123"


def test_max_length_request_id_is_reflected(client):
    rid = "a" * 64
    resp = client.get("/notes/", headers={"X-Request-ID": rid})
    assert resp.headers["X-Request-ID"] == rid


def test_overlong_request_id_is_regenerated(client):
    resp = client.get("/notes/", headers={"X-Request-ID": "a" * 65})
    rid = resp.headers["X-Request-ID"]
    assert rid != "a" * 65
    assert _UUID_RE.match(rid)


def test_request_id_with_invalid_chars_is_regenerated(client):
    # Underscores/spaces are outside the allowlist; the ID must be replaced.
    resp = client.get("/notes/", headers={"X-Request-ID": "bad request_id"})
    assert _UUID_RE.match(resp.headers["X-Request-ID"])


def test_request_id_stamped_on_log_records_during_request(client, caplog, monkeypatch):
    """Middleware propagation end-to-end (#2281): the correlation ID set by
    ``RequestIdMiddleware`` must reach log records emitted while the request
    is being handled — here the error middleware's ``logger.exception`` on the
    500 path, stamped by ``CorrelationLogFilter`` at emit time."""
    caplog.handler.addFilter(CorrelationLogFilter())

    def _boom(*_args, **_kwargs):
        raise RuntimeError("forced failure for request-id propagation test")

    monkeypatch.setattr("routers.mood.get_today_mood", _boom)
    with caplog.at_level(logging.ERROR):
        resp = client.get("/mood/today", headers={"X-Request-ID": "req-log-123"})

    assert resp.status_code == 500
    # Header in → header out, even on the exception path.
    assert resp.headers["X-Request-ID"] == "req-log-123"

    error_records = [
        r for r in caplog.records if r.name == "main" and "Unhandled exception in request" in r.getMessage()
    ]
    assert error_records, "expected the error middleware to log the failure"
    assert all(getattr(r, "request_id", "") == "req-log-123" for r in error_records)


def test_generated_request_id_reaches_log_records(client, caplog, monkeypatch):
    """Without an inbound header the generated UUID is what lands on records."""
    caplog.handler.addFilter(CorrelationLogFilter())

    def _boom(*_args, **_kwargs):
        raise RuntimeError("forced failure for request-id propagation test")

    monkeypatch.setattr("routers.mood.get_today_mood", _boom)
    with caplog.at_level(logging.ERROR):
        resp = client.get("/mood/today")

    rid = resp.headers["X-Request-ID"]
    assert _UUID_RE.match(rid)
    assert any(getattr(r, "request_id", "") == rid for r in caplog.records)
