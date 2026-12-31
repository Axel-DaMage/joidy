"""Lightweight Prometheus metrics server for the worker.

The worker is not a FastAPI app, so it can't use the same /metrics router
pattern as the API and AI service. Instead, this starts a minimal HTTP server
in a background thread that serves the default Prometheus registry on port
8001, so Prometheus can scrape it alongside the other services (#406).

The bind address comes from WORKER_BIND_ADDR (#1277): loopback by default
when running outside Docker; docker-compose.yml sets it to 0.0.0.0 since the
port is not published to the host but must be reachable on the internal
compose network (Prometheus on the external `joidy` network, healthchecks).

It also exposes the vault git-sync control surface (#768):
``GET /git/status`` and ``POST /git/pull|push|commit|reload``. Handlers run
in this thread, so work is dispatched onto the worker's asyncio loop via
``run_coroutine_threadsafe``. When INTERNAL_SECRET is configured the API
authenticates these endpoints with ``X-Internal-Secret``; with no secret set
the internal-only network is the trust boundary.
"""

import asyncio
import hmac
import json
import logging
import re
import threading
import time
from collections.abc import Callable, Coroutine
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlparse

import task_status
from config import settings
from prometheus_client import generate_latest
from watchers import git_sync_watcher

logger = logging.getLogger(__name__)

_metrics_server: ThreadingHTTPServer | None = None
_main_loop: asyncio.AbstractEventLoop | None = None

# Bound for a manual git op dispatched onto the main loop (clone/pull/push
# can be slow on big vaults; callers get a descriptive timeout instead of
# hanging the HTTP request forever).
GIT_OP_TIMEOUT = 120.0

# Cap for JSON request bodies on the /git/* control surface: /metrics and
# /health are unauthenticated by design, and /git/* is protected only when
# INTERNAL_SECRET is set — a declared Content-Length must be bounded before
# rfile.read() trusts it (#2306).
MAX_BODY_BYTES = 64 * 1024

# ``vault_id`` selects the tenancy vault for /git/* ops (#2595):
# ``default`` is the bootstrap root; ``user:{id}`` a per-user root under
# ``{mount}/.users/{id}``. Anything else is rejected — never let a caller
# smuggle a path segment into the worker's vault-dir mapping.
_VAULT_ID_RE = re.compile(r"^(default|user:[1-9][0-9]{0,9})$")


def _valid_vault_id(value: Any) -> bool:
    return isinstance(value, str) and bool(_VAULT_ID_RE.fullmatch(value))


def set_main_loop(loop: asyncio.AbstractEventLoop) -> None:
    """Record the worker's event loop so HTTP handlers can schedule coros."""
    global _main_loop
    _main_loop = loop


def _secret_ok(handler: BaseHTTPRequestHandler) -> bool:
    """Constant-time X-Internal-Secret check; skipped when unset."""
    expected = settings.internal_secret
    if not expected:
        return True
    presented = handler.headers.get("X-Internal-Secret") or ""
    return hmac.compare_digest(presented, expected)


class _MetricsHandler(BaseHTTPRequestHandler):
    def _json(self, code: int, payload: dict) -> None:
        body = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _unauthorized(self) -> None:
        self._json(401, {"ok": False, "detail": "missing or invalid X-Internal-Secret"})

    def _dispatch_git(self, coro_factory: Callable[[], Coroutine[Any, Any, dict[str, Any]]]) -> None:
        """Run a git-sync coroutine on the main asyncio loop and reply.

        ``coro_factory`` is invoked only after the loop check — constructing
        the coroutine unconditionally leaked it ('coroutine was never
        awaited') whenever the loop was unavailable (#2306).
        """
        if _main_loop is None or not _main_loop.is_running():
            self._json(503, {"ok": False, "detail": "worker event loop unavailable"})
            return
        coro = coro_factory()
        try:
            future = asyncio.run_coroutine_threadsafe(coro, _main_loop)
        except Exception:
            # Loop closed between the check and the dispatch — close the
            # constructed coroutine so nothing is left unawaited.
            coro.close()
            self._json(503, {"ok": False, "detail": "worker event loop unavailable"})
            return
        try:
            self._json(200, future.result(timeout=GIT_OP_TIMEOUT))
        except TimeoutError:
            future.cancel()
            self._json(504, {"ok": False, "detail": "git operation timed out"})
        except Exception as exc:
            # Type name only — str(exc) can embed repo URLs or paths (#1299).
            self._json(500, {"ok": False, "detail": f"git operation failed: {type(exc).__name__}"})

    def do_GET(self) -> None:
        if self.path == "/metrics":
            body = generate_latest()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path == "/health":
            status = task_status.overall_status()
            now = time.time()
            tasks = {
                name: {
                    "state": entry["state"],
                    "last_activity": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(entry["last_activity"])),
                    # Seconds since the task itself last recorded progress —
                    # tasks stamp their own activity (#2306), so a large age
                    # means the task is idle-by-design or genuinely stuck.
                    "activity_age_sec": int(now - entry["last_activity"]),
                    "error": entry["error"],
                }
                for name, entry in task_status.snapshot().items()
            }
            body = json.dumps({"status": status, "service": "joidy-worker", "tasks": tasks}).encode()
            code = 200 if status == "ok" else 503
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path == "/git/status" or self.path.startswith("/git/status?"):
            if not _secret_ok(self):
                return self._unauthorized()
            query = parse_qs(urlparse(self.path).query)
            vault_id = (query.get("vault_id") or ["default"])[0]
            if not _valid_vault_id(vault_id):
                return self._json(400, {"ok": False, "detail": "invalid vault_id"})
            self._dispatch_git(lambda: git_sync_watcher.status_snapshot(vault_id))
        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self) -> None:
        if self.path not in ("/git/pull", "/git/push", "/git/commit", "/git/reload", "/git/init-repo"):
            self.send_response(404)
            self.end_headers()
            return
        if not _secret_ok(self):
            return self._unauthorized()
        if self.path == "/git/reload":
            # Wake the sync loop so it re-fetches the vault link from the API.
            if _main_loop is not None and _main_loop.is_running():
                _main_loop.call_soon_threadsafe(git_sync_watcher.request_link_reload)
            self._json(200, {"ok": True, "detail": "reload requested"})
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except (TypeError, ValueError):
            # Malformed header used to crash the handler and kill the
            # connection (#2306).
            self._json(400, {"ok": False, "detail": "invalid Content-Length"})
            return
        if length < 0 or length > MAX_BODY_BYTES:
            self._json(413, {"ok": False, "detail": "request body too large"})
            return
        body: dict = {}
        if length:
            try:
                parsed = json.loads(self.rfile.read(length))
                if not isinstance(parsed, dict):
                    self._json(400, {"ok": False, "detail": "JSON body must be an object"})
                    return
                body = parsed
            except Exception:
                self._json(400, {"ok": False, "detail": "invalid JSON body"})
                return
        vault_id = body.get("vault_id", "default")
        if not _valid_vault_id(vault_id):
            self._json(400, {"ok": False, "detail": "invalid vault_id"})
            return
        if self.path == "/git/init-repo":
            repo_url = body.get("repo_url")
            if not isinstance(repo_url, str) or not repo_url.strip():
                self._json(400, {"ok": False, "detail": "repo_url is required"})
                return
            self._dispatch_git(
                lambda: git_sync_watcher.manual_init_repo(
                    repo_url=repo_url.strip(),
                    branch=str(body.get("branch") or "main"),
                    commit_message=str(body.get("commit_message") or "Initial commit from Joidy"),
                    auto_push=bool(body.get("auto_push", True)),
                    token=body.get("token") if isinstance(body.get("token"), str) else None,
                    vault_id=vault_id,
                )
            )
            return
        message = body.get("message")
        if self.path == "/git/pull":
            self._dispatch_git(lambda: git_sync_watcher.manual_pull(vault_id))
        elif self.path == "/git/push":
            self._dispatch_git(lambda: git_sync_watcher.manual_push(vault_id))
        else:
            self._dispatch_git(lambda: git_sync_watcher.manual_commit(message, vault_id))

    def log_message(self, format: str, *args: Any) -> None:
        pass  # Suppress default access logging


def start_metrics_server(port: int | None = None) -> None:
    """Start the metrics HTTP server in a daemon thread."""
    global _metrics_server
    if _metrics_server is not None:
        return
    port = port or settings.worker_port
    try:
        # ThreadingHTTPServer (#2306): a manual git op blocks its handler
        # thread for up to GIT_OP_TIMEOUT — with a single-threaded server
        # that stalled /health and /metrics for the whole operation and the
        # 10s Docker healthcheck could mark the container unhealthy.
        _metrics_server = ThreadingHTTPServer((settings.worker_bind_addr, port), _MetricsHandler)
        thread = threading.Thread(target=_metrics_server.serve_forever, daemon=True, name="metrics-server")
        thread.start()
        logger.info(
            "[worker] Metrics server listening on %s:%d/metrics",
            settings.worker_bind_addr,
            port,
        )
    except Exception:
        logger.exception("[worker] Failed to start metrics server")
