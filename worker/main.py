"""
Joidy Worker — runs background tasks concurrently:
1. Obsidian vault watcher (file sync)
2. Daily generated-files writer
3. Google Calendar sync trigger (#1134)
"""

import asyncio
import contextlib
import logging
import signal
import sys
import time
from collections.abc import Callable, Coroutine
from typing import Any

from logging_config import setup_logging
from metrics_server import set_main_loop, start_metrics_server
from task_status import mark_crashed, mark_stopped, record_activity, record_start
from tasks.calendar_sync import calendar_sync_loop
from tasks.joidy_daily_writer import schedule_daily_writes
from watchers.git_sync_watcher import watch_git_sync
from watchers.vault_watcher import shutdown_event, watch_vault

logger = logging.getLogger(__name__)

SHUTDOWN_TIMEOUT = 15.0
HEARTBEAT_INTERVAL = 30.0

# Restart policy for crashed background tasks (#815). A cold-start race
# (e.g. the API still running migrations) used to crash vault_watcher once
# and leave it dead forever — the worker stayed unhealthy until a manual
# `docker compose restart worker`. The supervisor now restarts the task
# with exponential backoff up to MAX_RESTARTS times; only after that many
# consecutive crashes does it surface as unhealthy (current behavior), so
# a permanently broken task is still visible instead of looping silently.
MAX_RESTARTS = 5
INITIAL_BACKOFF = 1.0
MAX_BACKOFF = 60.0
# Stability window (#2304): MAX_RESTARTS counts *consecutive* crashes, so a
# task that survives at least this many seconds between crashes has proven
# itself healthy and gets a fresh restart counter/backoff. Without this
# reset the counter was monotonic across uptime — a task crashing once a
# month still exhausted MAX_RESTARTS after ~6 months and was mark_crashed
# forever, silently killing long-lived background tasks.
STABILITY_WINDOW = 300.0
_shutdown_requested: asyncio.Event | None = None


def request_shutdown() -> None:
    if _shutdown_requested is not None:
        _shutdown_requested.set()


async def _heartbeat(name: str) -> None:
    """Refresh the last-seen-alive timestamp for ``name`` while it runs."""
    while True:
        record_activity(name)
        await asyncio.sleep(HEARTBEAT_INTERVAL)


async def _supervise(name: str, coro_factory: Callable[[], Coroutine[Any, Any, Any]]) -> None:
    """Run a background task with restart-on-crash semantics.

    Replaces the old ``asyncio.gather(..., return_exceptions=True)`` pattern
    (#644): exceptions are logged at ERROR level and recorded in the shared
    task-status registry so ``/health`` reports ``degraded``.

    ``coro_factory`` is a zero-arg callable returning a fresh coroutine each
    call — a coroutine cannot be awaited twice, so a factory is required to
    support restarts. On crash, the task is restarted with exponential
    backoff (1s, 2s, 4s, ... capped at 60s) up to ``MAX_RESTARTS`` times
    (#815). A task that crashes that many times in a row is marked crashed
    (surfaced via /health) instead of looping forever. Crashes are only
    counted as consecutive when the task dies within ``STABILITY_WINDOW``
    seconds of starting — a task that ran longer has proven healthy, so
    the counter and backoff reset before the next failure is tallied
    (#2304). Clean completion exits immediately; ``CancelledError``
    (graceful shutdown) propagates.
    """
    record_start(name)
    heartbeat = asyncio.create_task(_heartbeat(name), name=f"{name}_heartbeat")
    restarts = 0
    backoff = INITIAL_BACKOFF
    try:
        while True:
            started_at = time.monotonic()
            try:
                await coro_factory()
                # Clean exit — task finished on its own. No restart.
                return
            except asyncio.CancelledError:
                mark_stopped(name)
                raise
            except Exception as exc:
                uptime = time.monotonic() - started_at
                if uptime >= STABILITY_WINDOW and restarts:
                    # Task ran healthy past the stability window — this is a
                    # fresh incident, not a consecutive crash (#2304).
                    logger.info(
                        "[worker] Task %s ran stable for %.1fs — resetting restart counter (%d → 0)",
                        name,
                        uptime,
                        restarts,
                    )
                    restarts = 0
                    backoff = INITIAL_BACKOFF
                if restarts >= MAX_RESTARTS:
                    logger.exception(
                        "[worker] Task %s crashed %d times in a row; giving up",
                        name,
                        restarts + 1,
                    )
                    mark_crashed(name, exc)
                    return
                restarts += 1
                # Exception type only: str(exc)/tracebacks can embed request
                # URLs and paths (#1299). The give-up path below still logs a
                # full traceback — a permanently broken task needs it, and
                # supervise-level exceptions cannot carry vault filenames
                # (no source_path params in rebuild/sync endpoint URLs).
                logger.warning(
                    "[worker] Task %s crashed (%d/%d): %s — restarting in %.1fs",
                    name,
                    restarts,
                    MAX_RESTARTS,
                    type(exc).__name__,
                    backoff,
                )
                # Do NOT mark crashed during retry — only mark it after
                # MAX_RESTARTS consecutive failures (above). Marking crashed
                # here would make /health oscillate between 200/503 during
                # the backoff window, and the Docker healthcheck (10s
                # interval, 5 retries) could catch a 503 snapshot and mark
                # the container unhealthy while it is actively recovering
                # — defeating the purpose of the retry (#815).
                try:
                    await asyncio.sleep(backoff)
                except asyncio.CancelledError:
                    mark_stopped(name)
                    raise
                backoff = min(backoff * 2, MAX_BACKOFF)
                record_start(name)
    finally:
        heartbeat.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await heartbeat


async def main() -> None:
    global _shutdown_requested
    shutdown_requested = asyncio.Event()
    _shutdown_requested = shutdown_requested
    setup_logging()
    logger.info("[worker] Joidy Worker starting...")

    # Start the Prometheus metrics server so the worker is scrapable (#406).
    # It also serves /health, which reflects task liveness from task_status,
    # and the vault git-sync control endpoints (#768) — those dispatch work
    # back onto this event loop, so it must be registered before serving.
    set_main_loop(asyncio.get_running_loop())
    start_metrics_server()

    tasks = [
        asyncio.create_task(_supervise("vault_watcher", watch_vault), name="vault_watcher"),
        asyncio.create_task(_supervise("daily_writer", schedule_daily_writes), name="daily_writer"),
        asyncio.create_task(_supervise("calendar_sync", calendar_sync_loop), name="calendar_sync"),
        # Vault Git Sync (#768): exits cleanly when GIT_SYNC_ENABLED=false.
        asyncio.create_task(_supervise("git_sync", watch_git_sync), name="git_sync"),
    ]

    def shutdown(sig: signal.Signals) -> None:
        # Two-phase graceful shutdown (#371):
        # Phase 1: signal the watcher to stop accepting new filesystem events
        # (shutdown_event) so it can drain its in-memory queue. We do NOT
        # cancel tasks immediately — that would interrupt mid-flight writes.
        logger.info("[worker] Signal %s received, beginning graceful shutdown...", sig.name)
        shutdown_event.set()
        # The daily writer has no event loop to poll, so cancel it directly.
        for task in tasks:
            if task.get_name() != "vault_watcher":
                task.cancel()

    async def wait_for_shutdown_request() -> None:
        await shutdown_requested.wait()
        shutdown(signal.SIGTERM)

    shutdown_waiter = asyncio.create_task(wait_for_shutdown_request())
    loop = asyncio.get_event_loop()
    if sys.platform == "win32":
        for sig in (signal.SIGTERM, signal.SIGINT):
            signal.signal(
                sig,
                lambda signum, _frame: loop.call_soon_threadsafe(shutdown, signal.Signals(signum)),
            )
    else:
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, shutdown, sig)

    try:
        # No return_exceptions=True: _supervise catches and records crashes so
        # they surface via /health (degraded) and ERROR logs instead of being
        # silently swallowed.
        await asyncio.gather(*tasks)
    finally:
        shutdown_waiter.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await shutdown_waiter
        remaining = [t for t in tasks if not t.done()]
        if remaining:
            _, pending = await asyncio.wait(remaining, timeout=SHUTDOWN_TIMEOUT)
            for t in pending:
                t.cancel()
                logger.warning("[worker] Task %s forcefully cancelled after timeout", t.get_name())
        logger.info("[worker] Stopped.")
        _shutdown_requested = None


if __name__ == "__main__":
    asyncio.run(main())
