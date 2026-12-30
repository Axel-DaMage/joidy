"""Tests for the worker task supervisor restart logic (#815).

Verifies that ``_supervise`` restarts a crashed task with exponential
backoff up to ``MAX_RESTARTS`` times, then surfaces the final crash via
``mark_crashed`` so ``/health`` reports degraded. Also checks that a clean
exit is not restarted and that ``CancelledError`` propagates.
"""

import asyncio
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import main as worker_main
import task_status
from main import (
    INITIAL_BACKOFF,
    MAX_BACKOFF,
    MAX_RESTARTS,
    STABILITY_WINDOW,
    _supervise,
)


class LoggingConfigTest(unittest.TestCase):
    def test_settings_honors_native_desktop_log_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            from config import Settings

            settings = Settings(log_dir=tmp)
            self.assertEqual(settings.log_dir, tmp)


def _sleep_stub(delay):
    """Replace ``asyncio.sleep`` with a no-op so tests don't actually wait."""
    fut = asyncio.Future()
    fut.set_result(None)
    return fut


def _fake_clock():
    """Controllable monotonic clock.

    Returns ``(fake_time_module, clock)`` where ``clock`` is a one-element
    list holding "now". Tests advance it from inside their task factory to
    simulate uptime. ``patch.object(worker_main, "time", fake_time)`` only
    rebinds the name inside ``main`` — asyncio's own clock is untouched.
    """
    clock = [0.0]
    return SimpleNamespace(monotonic=lambda: clock[0]), clock


class _UptimeFactory:
    """Task factory that 'runs' for a scripted uptime then crashes.

    ``uptimes[i]`` is how long attempt ``i`` survives; the last value is
    reused once the script runs out. Set ``exit_after`` to return cleanly
    instead of raising on that attempt.
    """

    def __init__(self, uptimes, clock, exit_after=None):
        self.uptimes = uptimes
        self.clock = clock
        self.exit_after = exit_after
        self.attempts = 0

    async def __call__(self):
        self.attempts += 1
        idx = min(self.attempts - 1, len(self.uptimes) - 1)
        self.clock[0] += self.uptimes[idx]
        if self.exit_after is not None and self.attempts >= self.exit_after:
            return
        raise RuntimeError("boom")


class SupervisorTest(unittest.TestCase):
    def setUp(self):
        # Reset the shared task-status registry between tests.
        with task_status._lock:
            task_status._tasks.clear()

    def test_clean_exit_is_not_restarted(self):
        calls = []

        async def factory():
            calls.append(1)

        asyncio.run(_supervise("t", factory))
        self.assertEqual(len(calls), 1)
        # Clean exit does not mark crashed.
        snap = task_status.snapshot()
        if "t" in snap:
            self.assertNotEqual(snap["t"]["state"], "crashed")

    def test_restarts_up_to_max_then_marks_crashed(self):
        attempts = []

        async def factory():
            attempts.append(1)
            raise RuntimeError("boom")

        with patch.object(worker_main.asyncio, "sleep", side_effect=_sleep_stub):
            asyncio.run(_supervise("t", factory))

        # MAX_RESTARTS retries + 1 initial attempt.
        self.assertEqual(len(attempts), MAX_RESTARTS + 1)
        snap = task_status.snapshot()
        self.assertIn("t", snap)
        self.assertEqual(snap["t"]["state"], "crashed")

    def test_recovers_after_transient_failure(self):
        """A crash followed by success should not mark the task crashed."""
        attempts = []

        async def factory():
            attempts.append(1)
            if len(attempts) == 1:
                raise RuntimeError("transient")
            # Second attempt succeeds.

        with patch.object(worker_main.asyncio, "sleep", side_effect=_sleep_stub):
            asyncio.run(_supervise("t", factory))

        self.assertEqual(len(attempts), 2)
        snap = task_status.snapshot()
        # Final state is running (clean exit resets to start, then exits).
        # The supervisor does not explicitly mark "running" on clean exit,
        # but it should NOT be "crashed".
        if "t" in snap:
            self.assertNotEqual(snap["t"]["state"], "crashed")

    def test_cancelled_error_propagates(self):
        async def factory():
            raise asyncio.CancelledError()

        with self.assertRaises(asyncio.CancelledError):
            asyncio.run(_supervise("t", factory))
        snap = task_status.snapshot()
        self.assertIn("t", snap)
        self.assertEqual(snap["t"]["state"], "stopped")

    def test_not_marked_crashed_during_retry(self):
        """During retry backoff the task must stay 'running', not 'crashed' —
        otherwise /health oscillates 200/503 and the Docker healthcheck may
        catch a 503 snapshot and mark the container unhealthy while it is
        actively recovering (#815)."""
        states_during_retry = []

        async def factory():
            raise RuntimeError("boom")

        async def fake_sleep(d):
            # Capture the state at the moment we enter the backoff sleep —
            # this is when /health would be polled by Docker.
            states_during_retry.append(task_status.snapshot().get("t", {}).get("state"))

        with patch.object(worker_main.asyncio, "sleep", side_effect=fake_sleep):
            asyncio.run(_supervise("t", factory))

        # MAX_RESTARTS sleep calls happened; none should have seen "crashed".
        self.assertEqual(len(states_during_retry), MAX_RESTARTS)
        for state in states_during_retry:
            self.assertNotEqual(state, "crashed")
        # After giving up, the final state IS crashed.
        snap = task_status.snapshot()
        self.assertEqual(snap["t"]["state"], "crashed")

    def test_backoff_grows_exponentially_and_caps(self):
        delays = []

        async def factory():
            raise RuntimeError("boom")

        async def fake_sleep(d):
            delays.append(d)

        with patch.object(worker_main.asyncio, "sleep", side_effect=fake_sleep):
            asyncio.run(_supervise("t", factory))

        # MAX_RESTARTS retries → MAX_RESTARTS sleep calls.
        self.assertEqual(len(delays), MAX_RESTARTS)
        expected = INITIAL_BACKOFF
        for d in delays:
            self.assertEqual(d, expected)
            expected = min(expected * 2, MAX_BACKOFF)

    def test_stable_uptime_resets_restart_counter(self):
        """A crash after a run longer than STABILITY_WINDOW starts a fresh
        counter (#2304): crashes spaced far apart must not accumulate into
        MAX_RESTARTS and permanent task death."""
        fake_time, clock = _fake_clock()
        # Crash fast once, then run "healthy" (≥ window), then crash fast
        # again. Without the reset this totals MAX_RESTARTS+1 attempts and
        # dies; with it, attempt 2 resets the counter so the task survives
        # MAX_RESTARTS+1 more attempts.
        uptimes = [1.0, STABILITY_WINDOW + 1.0] + [1.0] * (MAX_RESTARTS + 1)
        factory = _UptimeFactory(uptimes, clock)

        with (
            patch.object(worker_main, "time", fake_time),
            patch.object(worker_main.asyncio, "sleep", side_effect=_sleep_stub),
        ):
            asyncio.run(_supervise("t", factory))

        # MAX_RESTARTS fast crashes after the reset + the pre-reset pair.
        self.assertEqual(factory.attempts, MAX_RESTARTS + 2)
        snap = task_status.snapshot()
        self.assertEqual(snap["t"]["state"], "crashed")

    def test_repeated_stable_runs_never_give_up(self):
        """crash → healthy(>window) → crash → healthy … must never reach
        MAX_RESTARTS: every crash is a fresh incident (#2304)."""
        fake_time, clock = _fake_clock()
        # Every attempt runs past the window; exit cleanly on the 9th call.
        factory = _UptimeFactory([STABILITY_WINDOW + 1.0] * 9, clock, exit_after=9)

        with (
            patch.object(worker_main, "time", fake_time),
            patch.object(worker_main.asyncio, "sleep", side_effect=_sleep_stub),
        ):
            asyncio.run(_supervise("t", factory))

        self.assertEqual(factory.attempts, 9)
        snap = task_status.snapshot()
        if "t" in snap:
            self.assertNotEqual(snap["t"]["state"], "crashed")

    def test_rapid_crashes_still_hit_max_restarts(self):
        """Crashes inside the stability window stay consecutive — no reset,
        still gives up after MAX_RESTARTS retries (#2304)."""
        fake_time, clock = _fake_clock()
        factory = _UptimeFactory([1.0] * (MAX_RESTARTS + 1), clock)

        with (
            patch.object(worker_main, "time", fake_time),
            patch.object(worker_main.asyncio, "sleep", side_effect=_sleep_stub),
        ):
            asyncio.run(_supervise("t", factory))

        self.assertEqual(factory.attempts, MAX_RESTARTS + 1)
        snap = task_status.snapshot()
        self.assertEqual(snap["t"]["state"], "crashed")

    def test_backoff_resets_after_stable_run(self):
        """The exponential backoff resets to INITIAL_BACKOFF together with
        the counter after a stable run (#2304)."""
        fake_time, clock = _fake_clock()
        delays = []

        async def fake_sleep(d):
            delays.append(d)

        # Two fast crashes (backoff grows to 2x), then one stable crash
        # (reset → next sleep is INITIAL_BACKOFF again), then clean exit.
        factory = _UptimeFactory([1.0, 1.0, STABILITY_WINDOW + 1.0, 0.0], clock, exit_after=4)

        with (
            patch.object(worker_main, "time", fake_time),
            patch.object(worker_main.asyncio, "sleep", side_effect=fake_sleep),
        ):
            asyncio.run(_supervise("t", factory))

        self.assertEqual(factory.attempts, 4)
        self.assertEqual(
            delays,
            [INITIAL_BACKOFF, INITIAL_BACKOFF * 2, INITIAL_BACKOFF],
        )

    def test_no_free_running_heartbeat_task(self):
        """#2306: _supervise must not spawn a heartbeat task that stamps
        record_activity unconditionally — that kept last_activity fresh for
        a deadlocked task and made /health blind to stalls. Tasks record
        their own progress now."""
        task_names = []

        async def factory():
            task_names.extend(t.get_name() for t in asyncio.all_tasks())

        asyncio.run(_supervise("t", factory))
        self.assertFalse(any(name.endswith("_heartbeat") for name in task_names))


if __name__ == "__main__":
    unittest.main()
