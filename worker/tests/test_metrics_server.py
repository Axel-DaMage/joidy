"""Tests for the worker's lightweight HTTP server (metrics_server.py).

Covers the endpoints that had no dedicated test file (#2336):
- ``GET /metrics`` and ``GET /health`` response shape (unauthenticated).
- ``X-Internal-Secret`` auth on the ``/git/*`` control surface (#768):
  rejected when wrong/missing, skipped entirely when the secret is unset.
- ``_dispatch_git``: happy path, 503 when the asyncio loop is unavailable,
  504 timeout + future cancellation, 500 that leaks only the exception
  type name — never ``str(exc)`` with embedded URLs/paths (#1299).
- ``/git/reload`` and ``/git/init-repo`` request validation.
- ``start_metrics_server`` idempotency.

Handlers run against a real ``HTTPServer`` on an ephemeral loopback port so
the full request → response path is exercised; git work is dispatched onto a
real asyncio loop running in a daemon thread.
"""

import asyncio
import http.client
import json
import os
import socket
import sys
import threading
import time
import unittest
from http.server import HTTPServer
from unittest.mock import AsyncMock, MagicMock, patch

# Make worker sources importable from repo root during CI.
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import metrics_server  # noqa: E402
import task_status  # noqa: E402
from watchers import git_sync_watcher  # noqa: E402


def _free_port() -> int:
    """Grab an ephemeral port (checked free at call time)."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class MetricsServerHTTPTest(unittest.TestCase):
    """End-to-end request tests against a real ephemeral HTTPServer."""

    def setUp(self):
        # The /git/* handlers dispatch coroutines onto the worker's main
        # loop — emulate it with a real loop in a daemon thread.
        self.loop = asyncio.new_event_loop()
        self.loop_thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.loop_thread.start()

        self._prev_main_loop = metrics_server._main_loop
        self._prev_http_server = metrics_server._metrics_server
        metrics_server.set_main_loop(self.loop)

        self.httpd = HTTPServer(("127.0.0.1", 0), metrics_server._MetricsHandler)
        self.port = self.httpd.server_address[1]
        self.http_thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.http_thread.start()

        # /health reads the shared liveness registry — isolate per test.
        with task_status._lock:
            task_status._tasks.clear()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.http_thread.join(timeout=5)
        metrics_server._main_loop = self._prev_main_loop
        metrics_server._metrics_server = self._prev_http_server
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.loop_thread.join(timeout=5)
        self.loop.close()
        with task_status._lock:
            task_status._tasks.clear()

    # -- helpers ---------------------------------------------------------

    def _request(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        raw = json.dumps(body).encode() if body is not None else None
        conn.request(method, path, body=raw, headers=headers or {})
        resp = conn.getresponse()
        payload = resp.read()
        conn.close()
        return resp.status, dict(resp.getheaders()), payload

    def _json(self, method, path, body=None, headers=None):
        status, hdrs, payload = self._request(method, path, body, headers)
        return status, hdrs, json.loads(payload)

    # -- /metrics + /health (unauthenticated) ----------------------------

    def test_metrics_endpoint_shape(self):
        status, headers, body = self._request("GET", "/metrics")
        self.assertEqual(status, 200)
        self.assertIn("text/plain", headers.get("Content-Type", ""))
        # Default Prometheus registry — collector output, never an error doc.
        self.assertTrue(body.startswith(b"# HELP"), body[:200])

    def test_health_shape_ok_when_no_crashes(self):
        task_status.record_start("vault_watcher")
        status, headers, data = self._json("GET", "/health")
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Content-Type"), "application/json")
        self.assertEqual(data["status"], "ok")
        self.assertEqual(data["service"], "joidy-worker")
        entry = data["tasks"]["vault_watcher"]
        self.assertEqual(entry["state"], "running")
        self.assertIn("last_activity", entry)
        self.assertIsNone(entry["error"])

    def test_health_degraded_503_on_crashed_task(self):
        task_status.record_start("vault_watcher")
        task_status.mark_crashed("vault_watcher", RuntimeError("http://internal/vault/x.md"))
        status, _, data = self._json("GET", "/health")
        self.assertEqual(status, 503)
        self.assertEqual(data["status"], "degraded")
        entry = data["tasks"]["vault_watcher"]
        self.assertEqual(entry["state"], "crashed")
        # #1299: the error field carries the exception TYPE only — never
        # str(exc) with embedded URLs or vault paths.
        self.assertEqual(entry["error"], "RuntimeError")
        self.assertNotIn("http://", json.dumps(data))
        self.assertNotIn("/vault/", json.dumps(data))

    # -- X-Internal-Secret auth (#1277) ----------------------------------

    def test_git_status_401_without_secret_header(self):
        with patch.object(metrics_server.settings, "internal_secret", "s3cret"):
            status, _, data = self._json("GET", "/git/status")
            self.assertEqual(status, 401)
            self.assertEqual(data["ok"], False)
            self.assertIn("X-Internal-Secret", data["detail"])

            status, _, _ = self._json("GET", "/git/status", headers={"X-Internal-Secret": "wrong"})
            self.assertEqual(status, 401)

    def test_git_status_200_with_valid_secret(self):
        with (
            patch.object(metrics_server.settings, "internal_secret", "s3cret"),
            patch.object(
                git_sync_watcher,
                "status_snapshot",
                new=AsyncMock(return_value={"ok": True, "enabled": False}),
            ) as snap,
        ):
            status, _, data = self._json("GET", "/git/status", headers={"X-Internal-Secret": "s3cret"})
            self.assertEqual(status, 200)
            self.assertEqual(data["ok"], True)
            snap.assert_awaited_once()

    def test_git_endpoints_open_when_secret_unset(self):
        """No INTERNAL_SECRET → the internal-only network is the boundary."""
        with (
            patch.object(metrics_server.settings, "internal_secret", ""),
            patch.object(
                git_sync_watcher,
                "status_snapshot",
                new=AsyncMock(return_value={"ok": True}),
            ),
        ):
            status, _, data = self._json("GET", "/git/status")
            self.assertEqual(status, 200)
            self.assertEqual(data["ok"], True)

    def test_secret_ok_constant_time_check(self):
        handler = MagicMock()
        handler.headers = {}
        with patch.object(metrics_server.settings, "internal_secret", ""):
            self.assertTrue(metrics_server._secret_ok(handler))
        with patch.object(metrics_server.settings, "internal_secret", "s3cret"):
            self.assertFalse(metrics_server._secret_ok(handler))
            handler.headers = {"X-Internal-Secret": "WRONG"}
            self.assertFalse(metrics_server._secret_ok(handler))
            handler.headers = {"X-Internal-Secret": "s3cret"}
            self.assertTrue(metrics_server._secret_ok(handler))

    # -- _dispatch_git: happy path / no loop / timeout / error ------------

    def test_dispatch_git_timeout_returns_504_and_cancels(self):
        """Slow ops must not hang the HTTP request (#768): GIT_OP_TIMEOUT
        bounds them, and the stranded future is cancelled on the loop."""
        cancelled = asyncio.Event()

        async def slow_pull():
            try:
                await asyncio.sleep(60)
                return {"ok": True}
            except asyncio.CancelledError:
                cancelled.set()
                raise

        async def wait_cancelled():
            return await asyncio.wait_for(cancelled.wait(), timeout=5)

        with (
            patch.object(metrics_server.settings, "internal_secret", "s3cret"),
            patch.object(metrics_server, "GIT_OP_TIMEOUT", 0.1),
            patch.object(git_sync_watcher, "manual_pull", side_effect=slow_pull),
        ):
            status, _, data = self._json("POST", "/git/pull", headers={"X-Internal-Secret": "s3cret"})
            self.assertEqual(status, 504)
            self.assertEqual(data["ok"], False)
            self.assertIn("timed out", data["detail"])
            # The stranded coroutine was actually cancelled on the main loop.
            was_cancelled = asyncio.run_coroutine_threadsafe(wait_cancelled(), self.loop).result(timeout=10)
            self.assertTrue(was_cancelled)

    def test_dispatch_git_error_leaks_type_only(self):
        """500 detail is ``ExceptionType`` only — str(exc) can embed repo
        URLs and vault paths (#1299)."""

        async def boom():
            raise RuntimeError("fatal in https://github.com/private/repo.git")

        with (
            patch.object(metrics_server.settings, "internal_secret", "s3cret"),
            patch.object(git_sync_watcher, "manual_pull", side_effect=boom),
        ):
            status, _, data = self._json("POST", "/git/pull", headers={"X-Internal-Secret": "s3cret"})
            self.assertEqual(status, 500)
            self.assertEqual(data["ok"], False)
            self.assertIn("RuntimeError", data["detail"])
            self.assertNotIn("github.com", json.dumps(data))

    def test_dispatch_git_503_without_main_loop(self):
        metrics_server._main_loop = None
        with (
            patch.object(metrics_server.settings, "internal_secret", "s3cret"),
            # Non-coroutine return: the coroutine would never be awaited on
            # the 503 path and only emits a RuntimeWarning.
            patch.object(git_sync_watcher, "manual_pull", return_value={"ok": True}),
        ):
            status, _, data = self._json("POST", "/git/pull", headers={"X-Internal-Secret": "s3cret"})
            self.assertEqual(status, 503)
            self.assertEqual(data["ok"], False)
            self.assertIn("unavailable", data["detail"])

    def test_dispatch_git_503_when_loop_not_running(self):
        """A created-but-stopped loop counts as unavailable too."""
        dead_loop = asyncio.new_event_loop()
        try:
            metrics_server._main_loop = dead_loop
            with (
                patch.object(metrics_server.settings, "internal_secret", "s3cret"),
                patch.object(git_sync_watcher, "manual_pull", return_value={"ok": True}),
            ):
                status, _, data = self._json("POST", "/git/pull", headers={"X-Internal-Secret": "s3cret"})
                self.assertEqual(status, 503)
                self.assertIn("unavailable", data["detail"])
        finally:
            dead_loop.close()

    # -- /git/reload + /git/init-repo ------------------------------------

    def test_git_reload_wakes_sync_loop(self):
        reloaded = threading.Event()

        def mark_reload():
            reloaded.set()

        with (
            patch.object(metrics_server.settings, "internal_secret", "s3cret"),
            patch.object(git_sync_watcher, "request_link_reload", side_effect=mark_reload),
        ):
            status, _, data = self._json("POST", "/git/reload", headers={"X-Internal-Secret": "s3cret"})
            self.assertEqual(status, 200)
            self.assertTrue(data["ok"])
            self.assertTrue(reloaded.wait(timeout=5))

    def test_git_reload_200_even_without_loop(self):
        """Reload acknowledges even when the loop is gone — nothing to wake."""
        metrics_server._main_loop = None
        with patch.object(metrics_server.settings, "internal_secret", "s3cret"):
            status, _, data = self._json("POST", "/git/reload", headers={"X-Internal-Secret": "s3cret"})
            self.assertEqual(status, 200)
            self.assertTrue(data["ok"])

    def test_init_repo_validation(self):
        with patch.object(metrics_server.settings, "internal_secret", "s3cret"):
            # Missing repo_url.
            status, _, data = self._json(
                "POST",
                "/git/init-repo",
                body={},
                headers={"X-Internal-Secret": "s3cret"},
            )
            self.assertEqual(status, 400)
            self.assertIn("repo_url", data["detail"])

            # Blank repo_url.
            status, _, data = self._json(
                "POST",
                "/git/init-repo",
                body={"repo_url": "   "},
                headers={"X-Internal-Secret": "s3cret"},
            )
            self.assertEqual(status, 400)

            # Non-object JSON body.
            status, _, data = self._json(
                "POST",
                "/git/init-repo",
                body=["not", "a", "dict"],
                headers={"X-Internal-Secret": "s3cret"},
            )
            self.assertEqual(status, 400)
            self.assertIn("object", data["detail"])

            # Malformed JSON.
            conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
            conn.request(
                "POST",
                "/git/init-repo",
                body="{invalid",
                headers={"X-Internal-Secret": "s3cret", "Content-Type": "application/json"},
            )
            resp = conn.getresponse()
            self.assertEqual(resp.status, 400)
            self.assertIn("invalid JSON", json.loads(resp.read())["detail"])
            conn.close()

    def test_init_repo_dispatches_with_defaults(self):
        with (
            patch.object(metrics_server.settings, "internal_secret", "s3cret"),
            patch.object(
                git_sync_watcher,
                "manual_init_repo",
                new=AsyncMock(return_value={"ok": True, "linked": True}),
            ) as init_repo,
        ):
            status, _, data = self._json(
                "POST",
                "/git/init-repo",
                body={"repo_url": "  https://github.com/u/vault.git  "},
                headers={"X-Internal-Secret": "s3cret"},
            )
            self.assertEqual(status, 200)
            self.assertTrue(data["ok"])
            init_repo.assert_awaited_once_with(
                repo_url="https://github.com/u/vault.git",  # trimmed
                branch="main",
                commit_message="Initial commit from Joidy",
                auto_push=True,
                token=None,
            )

    def test_git_commit_passes_message(self):
        with (
            patch.object(metrics_server.settings, "internal_secret", "s3cret"),
            patch.object(
                git_sync_watcher,
                "manual_commit",
                new=AsyncMock(return_value={"ok": True}),
            ) as commit,
        ):
            status, _, data = self._json(
                "POST",
                "/git/commit",
                body={"message": "vault backup"},
                headers={"X-Internal-Secret": "s3cret"},
            )
            self.assertEqual(status, 200)
            self.assertTrue(data["ok"])
            commit.assert_awaited_once_with("vault backup")

    def test_git_pull_push_dispatched(self):
        for path, mock_name in (
            ("/git/pull", "manual_pull"),
            ("/git/push", "manual_push"),
        ):
            with (
                self.subTest(path=path),
                patch.object(metrics_server.settings, "internal_secret", "s3cret"),
                patch.object(
                    git_sync_watcher,
                    mock_name,
                    new=AsyncMock(return_value={"ok": True}),
                ),
            ):
                status, _, data = self._json("POST", path, headers={"X-Internal-Secret": "s3cret"})
                self.assertEqual(status, 200)
                self.assertTrue(data["ok"])

    # -- routing ----------------------------------------------------------

    def test_unknown_get_404(self):
        status, _, _ = self._request("GET", "/nope")
        self.assertEqual(status, 404)

    def test_unknown_git_post_404(self):
        """POSTs outside the /git/* allowlist 404 before the auth check —
        but still 401 for unauthorized requests to known routes only after
        routing. Here an unknown route 404s even without a secret."""
        with patch.object(metrics_server.settings, "internal_secret", "s3cret"):
            status, _, _ = self._request("POST", "/git/definitely-not-a-route")
            self.assertEqual(status, 404)

    def test_metrics_and_health_skip_secret(self):
        """Prometheus scraping has no secret to send — these stay open by
        design (#406); the internal-only network is their boundary."""
        with patch.object(metrics_server.settings, "internal_secret", "s3cret"):
            status, _, _ = self._request("GET", "/metrics")
            self.assertEqual(status, 200)
            status, _, _ = self._request("GET", "/health")
            self.assertIn(status, (200, 503))


class StartMetricsServerTest(unittest.TestCase):
    """start_metrics_server: thread spawns once, repeat calls are no-ops."""

    def tearDown(self):
        server = metrics_server._metrics_server
        metrics_server._metrics_server = None
        if server is not None:
            server.shutdown()
            server.server_close()

    def test_start_is_idempotent_and_serves(self):
        port = _free_port()
        try:
            metrics_server.start_metrics_server(port=port)
            assert metrics_server._metrics_server is not None
            # Second call is a no-op — same instance, no rebind attempt.
            metrics_server.start_metrics_server(port=port)

            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            deadline = time.time() + 5
            status = None
            while time.time() < deadline:
                try:
                    conn.request("GET", "/health")
                    status = conn.getresponse().status
                    conn.close()
                    break
                except OSError:
                    time.sleep(0.05)
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            self.assertIn(status, (200, 503))
        finally:
            if metrics_server._metrics_server is not None:
                metrics_server._metrics_server.shutdown()


if __name__ == "__main__":
    unittest.main()
