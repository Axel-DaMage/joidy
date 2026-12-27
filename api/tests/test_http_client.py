"""Unit tests for ``services.http_client.internal_headers`` (#2043)."""

from middleware.correlation_id import correlation_id_var, set_correlation_id
from services.http_client import internal_headers


def test_internal_headers_includes_correlation_id_without_secret(monkeypatch):
    monkeypatch.setattr("services.http_client.settings.internal_secret", "")
    token = correlation_id_var.set("")
    try:
        set_correlation_id("req-abc-123")
        headers = internal_headers()
        assert headers == {"X-Request-ID": "req-abc-123"}
        assert "X-Internal-Secret" not in headers
    finally:
        correlation_id_var.reset(token)


def test_internal_headers_includes_secret_when_configured(monkeypatch):
    monkeypatch.setattr("services.http_client.settings.internal_secret", "s3cr3t-token")
    token = correlation_id_var.set("")
    try:
        set_correlation_id("req-xyz-999")
        headers = internal_headers()
        assert headers == {
            "X-Request-ID": "req-xyz-999",
            "X-Internal-Secret": "s3cr3t-token",
        }
    finally:
        correlation_id_var.reset(token)


def test_internal_headers_outside_request_context_defaults_empty_cid(monkeypatch):
    monkeypatch.setattr("services.http_client.settings.internal_secret", "")
    token = correlation_id_var.set("")
    try:
        headers = internal_headers()
        assert headers == {"X-Request-ID": ""}
    finally:
        correlation_id_var.reset(token)


def test_internal_headers_returns_fresh_dict_each_call(monkeypatch):
    monkeypatch.setattr("services.http_client.settings.internal_secret", "s3cr3t")
    token = correlation_id_var.set("cid-1")
    try:
        first = internal_headers()
        first["X-Custom"] = "mutated"
        second = internal_headers()
        assert "X-Custom" not in second
    finally:
        correlation_id_var.reset(token)
