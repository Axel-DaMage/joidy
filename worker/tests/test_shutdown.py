"""Graceful-shutdown coverage for the worker (#2336).

Two-phase shutdown (#371) is one of the least-tested paths:

- ``_consume_vault_events`` (vault_watcher.py): stops taking new batches when
  ``shutdown_event`` is set, drains in-flight writes on hard cancellation,
  debounces a burst of events into a single deduped batch, and keeps looping
  after a batch error instead of dying.
- ``main()`` (main.py): ``request_shutdown`` wakes the shutdown path, which
  sets ``shutdown_event`` and cancels every supervised task EXCEPT the vault
  watcher so it can drain; the ``finally`` block then force-cancels whatever
  is still stuck after ``SHUTDOWN_TIMEOUT``.
"""

import asyncio
import os
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

# Make worker sources importable from repo root during CI.
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import main as worker_main  # noqa: E402
from watchers import vault_watcher  # noqa: E402
from watchers.vault_watcher import PersistentEventLog, VaultEvent  # noqa: E402
from watchfiles import Change  # noqa: E402


def _event_log():
    return PersistentEventLog(os.path.join(tempfile.mkdtemp(prefix="joidy-sh-"), "events.db"))


async def _wait_for(predicate, timeout=5.0):
    deadline = asyncio.get_running_loop().time() + timeout
    while not predicate():
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError("timed out waiting for condition")
        await asyncio.sleep(0.01)


class ConsumeVaultEventsTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        vault_watcher.shutdown_event.clear()

    def tearDown(self):
        vault_watcher.shutdown_event.clear()

    async def test_shutdown_set_exits_without_processing(self):
        """Phase 2 contract: a set shutdown_event returns immediately — no
        more queue gets, no batch processing."""
        log = _event_log()
        try:
            queue = asyncio.Queue()
            await queue.put(VaultEvent(path="/vault/a.md", change_type=Change.added))
            vault_watcher.shutdown_event.set()
            with patch.object(vault_watcher, "_process_batch", new=AsyncMock()) as batch:
                await vault_watcher._consume_vault_events(queue, AsyncMock(), "tok", log)
            batch.assert_not_awaited()
            # The queued event is left for the persistent log/next run.
            self.assertEqual(queue.qsize(), 1)
        finally:
            log.close()

    async def test_debounce_dedups_burst_into_one_batch(self):
        """A burst of events collapses into one ``_process_batch`` call,
        last-write-wins per path."""
        batches = []

        async def spy(pending, client, token, event_log, in_flight=None):
            batches.append(dict(pending))

        log = _event_log()
        try:
            queue = asyncio.Queue()
            for event in (
                VaultEvent(path="/vault/a.md", change_type=Change.added),
                VaultEvent(path="/vault/b.md", change_type=Change.added),
                VaultEvent(path="/vault/a.md", change_type=Change.modified),
            ):
                await queue.put(event)
            with (
                patch.object(vault_watcher, "_process_batch", side_effect=spy),
                patch.object(vault_watcher, "DEBOUNCE_SECONDS", 0.02),
                patch.object(vault_watcher, "QUEUE_FLUSH_INTERVAL", 0.01),
            ):
                consumer = asyncio.create_task(vault_watcher._consume_vault_events(queue, AsyncMock(), "tok", log))
                await _wait_for(lambda: len(batches) == 1)
                vault_watcher.shutdown_event.set()
                await asyncio.wait_for(consumer, timeout=5)
            self.assertEqual(
                batches[0],
                {"/vault/a.md": Change.modified, "/vault/b.md": Change.added},
            )
        finally:
            log.close()

    async def test_shutdown_during_idle_poll_returns(self):
        """When shutdown lands while the consumer is parked in its 1s
        ``queue.get`` poll, it exits on the next loop check."""
        log = _event_log()
        try:
            queue = asyncio.Queue()
            consumer = asyncio.create_task(vault_watcher._consume_vault_events(queue, AsyncMock(), "tok", log))
            await asyncio.sleep(0.05)  # let it reach the wait_for(queue.get())
            vault_watcher.shutdown_event.set()
            await asyncio.wait_for(consumer, timeout=5)
            self.assertTrue(consumer.done())
        finally:
            log.close()

    async def test_hard_cancel_cancels_in_flight_tasks(self):
        """CancelledError path: the consumer cancels any in-flight batch
        tasks, gathers them, and returns normally."""
        spawned = []
        batch_started = asyncio.Event()

        async def stuck_batch(pending, client, token, event_log, in_flight=None):
            task = asyncio.ensure_future(asyncio.sleep(60))
            spawned.append(task)
            if in_flight is not None:
                in_flight.add(task)
            batch_started.set()
            await asyncio.sleep(60)  # never completes on its own

        log = _event_log()
        try:
            queue = asyncio.Queue()
            await queue.put(VaultEvent(path="/vault/a.md", change_type=Change.added))
            with (
                patch.object(vault_watcher, "_process_batch", side_effect=stuck_batch),
                patch.object(vault_watcher, "DEBOUNCE_SECONDS", 0.01),
                patch.object(vault_watcher, "QUEUE_FLUSH_INTERVAL", 0.01),
            ):
                consumer = asyncio.create_task(vault_watcher._consume_vault_events(queue, AsyncMock(), "tok", log))
                await batch_started.wait()
                consumer.cancel()
                # Handled cancellation → consumer finishes normally, not cancelled.
                await asyncio.wait_for(consumer, timeout=5)
                self.assertTrue(consumer.done())
                self.assertFalse(consumer.cancelled())
                self.assertTrue(spawned[0].cancelled())
        finally:
            log.close()

    async def test_batch_exception_does_not_kill_consumer(self):
        """An unexpected batch error is logged and the loop continues —
        one poisoned batch must not take the watcher down."""
        calls = []

        async def flaky(pending, client, token, event_log, in_flight=None):
            calls.append(dict(pending))
            raise RuntimeError("boom")

        log = _event_log()
        try:
            queue = asyncio.Queue()
            await queue.put(VaultEvent(path="/vault/a.md", change_type=Change.added))
            with (
                patch.object(vault_watcher, "_process_batch", side_effect=flaky),
                patch.object(vault_watcher, "DEBOUNCE_SECONDS", 0.01),
                patch.object(vault_watcher, "QUEUE_FLUSH_INTERVAL", 0.01),
            ):
                consumer = asyncio.create_task(vault_watcher._consume_vault_events(queue, AsyncMock(), "tok", log))
                await _wait_for(lambda: len(calls) == 1)
                vault_watcher.shutdown_event.set()
                # The consumer is sleeping ~1s in its error-recovery pause;
                # shutdown still brings it back within the 5s bound.
                await asyncio.wait_for(consumer, timeout=5)
                self.assertTrue(consumer.done())
        finally:
            log.close()


class MainShutdownTest(unittest.IsolatedAsyncioTestCase):
    """``main()`` shutdown ordering (main.py:147-157, #371)."""

    def setUp(self):
        worker_main._shutdown_requested = None
        vault_watcher.shutdown_event.clear()

    def tearDown(self):
        worker_main._shutdown_requested = None
        vault_watcher.shutdown_event.clear()

    def _patch_worker_tasks(self, events, stubborn=None):
        """Replace the four supervised tasks with scripted fakes.

        The vault watcher honours ``shutdown_event`` (drain contract);
        everything else sleeps until cancelled. ``stubborn`` names a task
        that swallows the first cancellation to exercise the
        SHUTDOWN_TIMEOUT force-cancel path. Returns ``(patches, mocks)``.
        """

        async def fake_vault_watcher():
            while not vault_watcher.shutdown_event.is_set():
                await asyncio.sleep(0.01)
            events.append("vault_watcher_drained")

        def hanging(name):
            async def _hang():
                try:
                    await asyncio.sleep(3600)
                except asyncio.CancelledError:
                    events.append(f"{name}_cancelled")
                    if stubborn == name:
                        # Hung mid-flight write — ignores the graceful cancel
                        # so main()'s timeout must force-cancel it.
                        await asyncio.sleep(3600)
                        return
                    raise

            return _hang

        mocks = {
            "start_metrics_server": MagicMock(),
            "set_main_loop": MagicMock(),
        }
        patches = [
            patch.object(worker_main, "watch_vault", new=fake_vault_watcher),
            patch.object(worker_main, "schedule_daily_writes", new=hanging("daily_writer")),
            patch.object(worker_main, "calendar_sync_loop", new=hanging("calendar_sync")),
            patch.object(worker_main, "watch_git_sync", new=hanging("git_sync")),
            patch.object(worker_main, "setup_logging", new=MagicMock()),
            patch.object(worker_main, "start_metrics_server", new=mocks["start_metrics_server"]),
            patch.object(worker_main, "set_main_loop", new=mocks["set_main_loop"]),
        ]
        return patches, mocks

    async def _run_main_until_shutdown(self, timeout=10):
        """Start main(), wait for it to arm, request shutdown, await exit.

        Signal-handler registration is no-oped on the test loop so the suite
        never touches process-wide signal state. Returns the exception that
        ended ``main()`` (None when it exited cleanly).
        """
        loop = asyncio.get_running_loop()
        loop.add_signal_handler = lambda *a, **k: None  # noqa: E731
        main_task = asyncio.create_task(worker_main.main(), name="worker_main")
        try:
            await _wait_for(lambda: worker_main._shutdown_requested is not None, timeout)
            worker_main.request_shutdown()
            try:
                await asyncio.wait_for(main_task, timeout)
                return None
            except asyncio.CancelledError:
                return asyncio.CancelledError()
            except TimeoutError:
                return TimeoutError()
        finally:
            if not main_task.done():
                main_task.cancel()

    async def test_shutdown_cancels_workers_but_lets_watcher_drain(self):
        events = []
        patches, mocks = self._patch_worker_tasks(events)
        with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5], patches[6]:
            error = await self._run_main_until_shutdown()

        # Current contract: gather propagates the first task's CancelledError
        # out of main() once the shutdown path cancels the non-watcher tasks.
        self.assertIsInstance(error, asyncio.CancelledError)
        # Phase 1 signalled the watcher; it drained and exited cleanly.
        self.assertIn("vault_watcher_drained", events)
        self.assertTrue(vault_watcher.shutdown_event.is_set())
        # Every non-watcher task was cancelled by the shutdown path.
        self.assertEqual(
            sorted(e for e in events if e.endswith("_cancelled")),
            ["calendar_sync_cancelled", "daily_writer_cancelled", "git_sync_cancelled"],
        )
        # Startup side effects ran, and the request flag was reset for a
        # potential next run.
        mocks["start_metrics_server"].assert_called_once_with()
        mocks["set_main_loop"].assert_called_once()
        self.assertIsNone(worker_main._shutdown_requested)

    async def test_shutdown_force_cancels_task_stuck_past_timeout(self):
        events = []
        patches, _ = self._patch_worker_tasks(events, stubborn="git_sync")
        with (
            patches[0],
            patches[1],
            patches[2],
            patches[3],
            patches[4],
            patches[5],
            patches[6],
            patch.object(worker_main, "SHUTDOWN_TIMEOUT", 0.1),
        ):
            with self.assertLogs("main", level="WARNING") as cm:
                error = await self._run_main_until_shutdown(timeout=15)
        self.assertIsInstance(error, asyncio.CancelledError)
        self.assertIn("vault_watcher_drained", events)
        warnings = "\n".join(r.getMessage() for r in cm.records)
        self.assertIn("forcefully cancelled", warnings)
        self.assertIn("git_sync", warnings)

    def test_request_shutdown_without_running_main_is_noop(self):
        worker_main._shutdown_requested = None
        worker_main.request_shutdown()  # must not raise
        self.assertIsNone(worker_main._shutdown_requested)


if __name__ == "__main__":
    unittest.main()
