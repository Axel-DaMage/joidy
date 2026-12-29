"""Regression tests for the #2358 minor robustness bundle.

Covers the CLI-side items: ``export --out`` refusing to clobber without
``--yes`` and writing atomically via ``<out>.tmp`` + rename (B), and
transient-transport retries limited to idempotent methods (C). The
shell-side items are covered by ``scripts/test_joidy_cli.sh``: port
validation (A), the interruptible idle poll sleep (D), and ``doctor --json``
control-character escaping (E).
"""

from __future__ import annotations

from types import SimpleNamespace

import httpx
import pytest
from joidy_cli import client as client_mod
from joidy_cli import output

# ─── B: export --out atomic write + clobber guard ────────────────


def test_export_out_refuses_clobber_without_yes(invoke, api, tmp_path):
    """An existing --out target is not touched and no request is sent."""
    target = tmp_path / "existing.md"
    target.write_text("keep me", encoding="utf-8")
    result = invoke("export", "notes", "--format", "markdown", "--out", str(target))
    assert result.exit_code == output.EXIT_USAGE
    assert target.read_text(encoding="utf-8") == "keep me"
    assert api.records == []


def test_export_out_overwrites_with_yes(invoke, api, tmp_path):
    api.respond["fn"] = lambda req: httpx.Response(200, content=b"# Export\nHello")
    target = tmp_path / "existing.md"
    target.write_text("old", encoding="utf-8")
    result = invoke("export", "notes", "--format", "markdown", "--out", str(target), "--yes")
    assert result.exit_code == 0, result.output
    assert target.read_bytes() == b"# Export\nHello"
    assert not (tmp_path / "existing.md.tmp").exists()


def test_export_out_write_failure_leaves_no_tmp(invoke, api, tmp_path):
    """A failed rename (target is a directory) dies cleanly and cleans up."""
    api.respond["fn"] = lambda req: httpx.Response(200, content=b"EXPORTED")
    target = tmp_path / "adir"
    target.mkdir()
    result = invoke("export", "notes", "--format", "markdown", "--out", str(target), "--yes")
    assert result.exit_code == output.EXIT_ERROR
    assert not (tmp_path / "adir.tmp").exists()


# ─── C: transient-transport retry on idempotent methods only ─────


def _client_with(handler) -> client_mod.ApiClient:
    return client_mod.ApiClient("http://localhost:8000", "test-token", transport=httpx.MockTransport(handler))


def _no_sleep(monkeypatch) -> list[float]:
    slept: list[float] = []
    monkeypatch.setattr(client_mod, "time", SimpleNamespace(sleep=slept.append))
    return slept


def test_get_retries_transient_error_then_succeeds(monkeypatch):
    slept = _no_sleep(monkeypatch)
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise httpx.ConnectError("connection reset", request=request)
        return httpx.Response(200, json={"ok": True})

    assert _client_with(handler).request("GET", "/notes") == {"ok": True}
    assert attempts == 2
    assert slept == [0.2]


@pytest.mark.parametrize(
    "exc",
    [
        httpx.ConnectError("reset"),
        httpx.ReadError("eof"),
        httpx.RemoteProtocolError("disconnected"),
    ],
)
def test_get_gives_up_after_two_retries(monkeypatch, exc):
    _no_sleep(monkeypatch)
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        raise exc.__class__(str(exc), request=request)

    with pytest.raises(client_mod.ApiError):
        _client_with(handler).request("GET", "/notes")
    assert attempts == 3


def test_post_is_never_retried(monkeypatch):
    slept = _no_sleep(monkeypatch)
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        raise httpx.ConnectError("connection reset", request=request)

    with pytest.raises(client_mod.ApiError):
        _client_with(handler).request("POST", "/notes", body={"title": "t"})
    assert attempts == 1
    assert slept == []


def test_timeout_is_not_retried(monkeypatch):
    slept = _no_sleep(monkeypatch)
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        raise httpx.ReadTimeout("slow", request=request)

    with pytest.raises(client_mod.ApiError, match="timed out"):
        _client_with(handler).request("GET", "/notes")
    assert attempts == 1
    assert slept == []
