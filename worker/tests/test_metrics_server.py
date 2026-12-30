"""Regression tests for the worker metrics/health HTTP server (#2306).

Covers the bundled hardening items that live in ``metrics_server.py``:
- C: the server is threaded, so a long manual git op cannot stall /health.
- D: malformed Content-Length is a 400 (was an uncaught ValueError crash)
  and declared body size is capped before rfile.read() trusts it.
- E: _dispatch_git takes a coroutine *factory* so a coroutine is only
  constructed when the main loop can actually run it (no 'never awaited'
  leaks).
- F: /health reports the task-recorded activity age so a stalled task is
  visible instead of hidden behind a free-running heartbeat.
"""

import asyncio
import inspect
import json
import os
import socket
import socketserver
import sys
import threading
import time
import unittest
import urllib.request
from types import SimpleNamespace
from unittest.mock import patch

# Make worker sources importable from repo root during CI.
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import metrics_server  # noqa: E402
import task_status  # noqa: E402
from metrics_server import _MetricsHandler  # noqa: E402
from watchers import git_sync_watcher  # noqa: E402


def _serve() -> tuple[metrics_server.ThreadingHTTPServer, threading.Thread, int]:
    server = metrics_server.ThreadingHTTPServer(("127.0.0.1", 0), _MetricsHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread, server.server_address[1]


def _stop(server: metrics_server.ThreadingHTTPServer, thread: threading.Thread) -> None:
    server.shutdown()
    server.server_close()
    thread.join(timeout=5)


def _raw_post(port: int, path: str, headers: dict[str, str], body: bytes = b"") -> bytes:
    """Send a raw POST so malformed headers reach the handler verbatim."""
    with socket.create_connection(("127.0.0.1", port), timeout=5) as sock:
        request = f"POST {path} HTTP/1.0\r\n".encode()
        request += b"".join(f"{k}: {v}\r\n".encode() for k, v in headers.items())
        request += b"\r\n" + body
        sock.sendall(request)
        chunks = []
        while True:
            data = sock.recv(4096)
            if not data:
                break
            chunks.append(data)
        return b"".join(chunks)


class _CapturingHandler(_MetricsHandler):
    """Handler that captures _json replies — skips the socket plumbing in
    BaseHTTPRequestHandler.__init__ so tests can drive _dispatch_git
    directly."""

    captured: list[tuple[int, dict]]

    def __init__(self) -> None:
        self.captured = []

    def _json(self, code: int, payload: dict) -> None:
        self.captured.append((code, payload))


class _InternalSecretOff(unittest.TestCase):
    """INTERNAL_SECRET is set in real deployments; tests exercise the
    unauthenticated path (same patch pattern as test_git_sync_watcher)."""

    def setUp(self):
        patcher = patch.object(metrics_server.settings, "internal_secret", "")
        patcher.start()
        self.addCleanup(patcher.stop)


class TestThreadingServer(_InternalSecretOff):
    """Item C: the metrics server must be multi-threaded."""

    def test_server_class_is_threading(self):
        self.assertTrue(issubclass(metrics_server.ThreadingHTTPServer, socketserver.ThreadingMixIn))

    def test_health_responds_during_long_git_op(self):
        """A POST /git/pull that blocks up to GIT_OP_TIMEOUT must not stall
        the Docker healthcheck's /health — single-threaded HTTPServer queued
        every request behind the running op."""
        loop = asyncio.new_event_loop()
        loop_thread = threading.Thread(target=loop.run_forever, daemon=True)
        loop_thread.start()
        metrics_server.set_main_loop(loop)
        server, thread, port = _serve()

        async def _slow_pull():
            await asyncio.sleep(3.0)
            return {"ok": True, "detail": "pulled"}

        post_result: dict = {}

        def do_post():
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/git/pull", data=b"{}", timeout=10) as r:
                    post_result["code"] = r.status
            except Exception as exc:  # noqa: BLE001 — surfaced via assertion
                post_result["err"] = exc

        try:
            with patch.object(git_sync_watcher, "manual_pull", _slow_pull):
                post_thread = threading.Thread(target=do_post, daemon=True)
                post_thread.start()
                time.sleep(0.3)  # let the git op dispatch onto the main loop
                started = time.monotonic()
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=5) as r:
                    assert r.status in (200, 503)
                elapsed = time.monotonic() - started
                # On a single-threaded server this would be ~3s — the pull
                # still running. Threaded: milliseconds.
                self.assertLess(elapsed, 2.0)
                post_thread.join(timeout=10)
                self.assertEqual(post_result.get("code"), 200)
        finally:
            _stop(server, thread)
            metrics_server.set_main_loop(None)
            loop.call_soon_threadsafe(loop.stop)
            loop_thread.join(timeout=5)

    def test_health_reports_activity_age(self):
        """Item F surface: /health carries a machine-readable staleness field
        alongside the ISO timestamp."""
        task_status.record_start("vault_watcher")
        server, thread, port = _serve()
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=5) as r:
                data = json.loads(r.read().decode())
            entry = data["tasks"]["vault_watcher"]
            self.assertIn("activity_age_sec", entry)
            self.assertIsInstance(entry["activity_age_sec"], int)
            self.assertGreaterEqual(entry["activity_age_sec"], 0)
        finally:
            _stop(server, thread)


class TestContentLengthHandling(_InternalSecretOff):
    """Item D: malformed/oversized Content-Length must not crash the handler."""

    def test_malformed_content_length_returns_400(self):
        server, thread, port = _serve()
        try:
            raw = _raw_post(port, "/git/pull", {"Content-Length": "not-a-number"})
        finally:
            _stop(server, thread)
        self.assertTrue(raw.startswith(b"HTTP/1.0 400"), raw[:80])
        self.assertIn(b"invalid Content-Length", raw)

    def test_oversized_content_length_returns_413(self):
        server, thread, port = _serve()
        try:
            raw = _raw_post(port, "/git/pull", {"Content-Length": str(metrics_server.MAX_BODY_BYTES + 1)})
        finally:
            _stop(server, thread)
        self.assertTrue(raw.startswith(b"HTTP/1.0 413"), raw[:80])
        self.assertIn(b"too large", raw)

    def test_body_within_cap_still_accepted(self):
        """A normal small JSON body must keep flowing to the git endpoints —
        reaches _dispatch_git (503 without a main loop), not a 400."""
        server, thread, port = _serve()
        try:
            with patch.object(metrics_server, "_main_loop", None):
                raw = _raw_post(port, "/git/pull", {"Content-Length": "2"}, b"{}")
        finally:
            _stop(server, thread)
        self.assertTrue(raw.startswith(b"HTTP/1.0 503"), raw[:80])

    def test_invalid_json_body_returns_400(self):
        server, thread, port = _serve()
        try:
            body = b"not json"
            raw = _raw_post(port, "/git/pull", {"Content-Length": str(len(body))}, body)
        finally:
            _stop(server, thread)
        self.assertTrue(raw.startswith(b"HTTP/1.0 400"), raw[:80])


class TestDispatchGitCoroutineLifecycle(unittest.TestCase):
    """Item E: coroutines are only constructed once the loop check passes,
    and are closed if dispatch itself fails."""

    def test_factory_not_called_when_loop_unavailable(self):
        handler = _CapturingHandler()
        constructed = []

        def factory():
            constructed.append(1)
            return asyncio.sleep(0)

        with patch.object(metrics_server, "_main_loop", None):
            handler._dispatch_git(factory)
        # The coroutine is never constructed → cannot leak 'never awaited'.
        self.assertEqual(constructed, [])
        self.assertEqual(handler.captured[0][0], 503)

    def test_dispatch_failure_closes_constructed_coroutine(self):
        handler = _CapturingHandler()
        coros = []

        def factory():
            coro = asyncio.sleep(0)
            coros.append(coro)
            return coro

        fake_loop = SimpleNamespace(is_running=lambda: True)
        with (
            patch.object(metrics_server, "_main_loop", fake_loop),
            patch.object(
                metrics_server.asyncio,
                "run_coroutine_threadsafe",
                side_effect=RuntimeError("loop closed"),
            ),
        ):
            handler._dispatch_git(factory)
        self.assertEqual(len(coros), 1)
        self.assertEqual(inspect.getcoroutinestate(coros[0]), "CORO_CLOSED")
        self.assertEqual(handler.captured[0][0], 503)

    def test_dispatched_coroutine_result_reaches_client(self):
        """Happy path: factory is invoked and its result is the 200 body."""
        loop = asyncio.new_event_loop()
        loop_thread = threading.Thread(target=loop.run_forever, daemon=True)
        loop_thread.start()
        try:
            handler = _CapturingHandler()

            async def _ok():
                return {"ok": True, "detail": "done"}

            with patch.object(metrics_server, "_main_loop", loop):
                handler._dispatch_git(_ok)
            self.assertEqual(handler.captured[0][0], 200)
            self.assertEqual(handler.captured[0][1]["detail"], "done")
        finally:
            loop.call_soon_threadsafe(loop.stop)
            loop_thread.join(timeout=5)


if __name__ == "__main__":
    unittest.main()
