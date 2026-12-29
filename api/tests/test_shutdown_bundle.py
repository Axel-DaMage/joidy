"""Regression tests for the background-task shutdown bundle (#2355).

Covers the four lifecycle defects:
- A. Google-sync flush tasks are drained (or bounded-cancelled) on shutdown
  via ``task_google_sync.aclose_pending_sync()``; ``flush_in_background``
  no longer raises when called without a running event loop.
- B. The SQLAlchemy engine is disposed during lifespan teardown.
- C. ``init_db()`` runs on a worker thread, not the event loop.
- D. Cancelling the goal-evaluation task no longer abandons the in-flight
  worker-thread pass — it is shielded and joined (bounded) at teardown.
"""

import asyncio
import logging
import threading
import time
from contextlib import suppress
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from main import app
from services import task_google_sync as tgs


@pytest.fixture(autouse=True)
def _clean_flush_tracking():
    """Drop stale refs so no test inherits another's completed tasks."""
    yield
    with tgs._background_lock:
        tgs._background.clear()
        tgs._background_threads.clear()


# --- A. flush_in_background / aclose_pending_sync ---------------------------


def test_flush_in_background_tracks_task_until_done(monkeypatch):
    """A scheduled flush keeps a strong ref in _background and releases it
    via the done callback (#2355)."""
    done = []

    async def _run():
        monkeypatch.setattr(tgs, "_flush_all", lambda: done.append(True))
        tgs.flush_in_background()
        assert len(tgs._background) == 1
        for _ in range(100):
            if not tgs._background:
                break
            await asyncio.sleep(0.01)
        assert not tgs._background

    asyncio.run(_run())
    assert done


def test_flush_in_background_without_running_loop_uses_thread(monkeypatch):
    """From a threadpool context (no running loop) the flush must not raise
    RuntimeError — it falls back to a tracked daemon thread (#2355)."""
    called = threading.Event()
    monkeypatch.setattr(tgs, "_flush_all", called.set)

    worker = threading.Thread(target=tgs.flush_in_background)
    worker.start()
    worker.join(timeout=5)
    assert not worker.is_alive()
    assert called.wait(timeout=5)


def test_aclose_pending_sync_drains_in_flight_flush(monkeypatch):
    """An in-flight flush is awaited to completion on shutdown — never
    killed mid-write (#2355 AC1)."""
    entered = threading.Event()
    release = threading.Event()
    finished = []

    def fake_flush():
        entered.set()
        release.wait(timeout=10)
        finished.append(True)

    async def _run():
        monkeypatch.setattr(tgs, "_flush_all", fake_flush)
        tgs.flush_in_background()
        assert await asyncio.to_thread(entered.wait, 5)
        # Release only after the drain has begun, then let it complete.
        asyncio.get_running_loop().call_later(0.05, release.set)
        await tgs.aclose_pending_sync(timeout=5)
        assert finished
        assert not [t for t in tgs._background if not t.done()]

    asyncio.run(_run())


def test_aclose_pending_sync_times_out_and_cancels(monkeypatch, caplog):
    """A wedged flush cannot stall shutdown forever: after the bound the
    task is cancelled and a warning is logged (#2355 AC1)."""
    gate = threading.Event()
    monkeypatch.setattr(tgs, "_flush_all", lambda: gate.wait(timeout=30))

    async def _run():
        tgs.flush_in_background()
        await asyncio.sleep(0.05)
        with caplog.at_level(logging.WARNING):
            await tgs.aclose_pending_sync(timeout=0.1)
        # Free the abandoned worker thread before the loop's default
        # executor is shut down.
        gate.set()
        await asyncio.sleep(0.1)

    asyncio.run(_run())
    assert "drain timed out" in caplog.text


def test_aclose_pending_sync_empty_is_noop():
    """No tracked work → the drain returns immediately."""
    asyncio.run(tgs.aclose_pending_sync(timeout=0.05))


# --- B. engine disposed on shutdown ----------------------------------------


def test_lifespan_disposes_engine_on_shutdown():
    """Lifespan teardown calls engine.dispose() (#2355 AC2)."""
    import database

    with patch.object(database.engine, "dispose", wraps=database.engine.dispose) as spy:
        with TestClient(app, client=("127.0.0.1", 50000)):
            pass
    spy.assert_called_once()


# --- C. init_db runs off the event loop ------------------------------------


def test_lifespan_runs_init_db_off_event_loop(monkeypatch):
    """init_db() executes on a worker thread with no running loop, so the
    advisory-lock/migration window cannot freeze the event loop (#2355 AC3)."""
    import main as main_module

    recorded = {}

    def spy_init_db():
        try:
            asyncio.get_running_loop()
            recorded["has_loop"] = True
        except RuntimeError:
            recorded["has_loop"] = False

    monkeypatch.setattr(main_module, "init_db", spy_init_db)
    with TestClient(app, client=("127.0.0.1", 50000)):
        pass
    # A synchronous call would see the lifespan's running loop; a
    # to_thread worker must not.
    assert recorded == {"has_loop": False}


# --- D. goal-eval cancel joins the worker-thread pass ----------------------


def test_eval_cancel_leaves_joinable_in_flight_pass(monkeypatch):
    """Cancelling the eval loop does not interrupt the in-flight pass: the
    shielded task stays tracked and can be joined by teardown (#2355 AC4)."""
    import main as main_module
    from services import goal_service

    entered = threading.Event()
    release = threading.Event()
    finished = []

    def fake_pass():
        entered.set()
        release.wait(timeout=10)
        finished.append(True)

    monkeypatch.setattr(goal_service, "run_goal_evaluation_pass", fake_pass)
    monkeypatch.setattr(main_module, "GOAL_EVALUATION_SHUTDOWN_TIMEOUT", 5.0)

    async def _run():
        task = asyncio.create_task(main_module._goal_evaluation_loop())
        assert await asyncio.to_thread(entered.wait, 5)
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
        # The pass was shielded: still running, still tracked.
        in_flight = main_module._eval_pass_in_flight
        assert in_flight is not None
        assert not in_flight.done()
        # Emulate the lifespan teardown join.
        release.set()
        await main_module._await_in_flight_eval_pass()
        assert in_flight.done()
        assert not in_flight.cancelled()

    try:
        asyncio.run(_run())
    finally:
        main_module._eval_pass_in_flight = None
    assert finished


def test_eval_loop_failed_pass_clears_handle_and_retries(monkeypatch):
    """A failed pass logs, clears _eval_pass_in_flight and the loop keeps
    scheduling (shield propagates the exception) (#2355)."""
    import main as main_module
    from services import goal_service

    calls = []
    entered = threading.Event()

    def flaky_pass():
        calls.append(1)
        entered.set()
        if len(calls) == 1:
            raise RuntimeError("boom")

    monkeypatch.setattr(goal_service, "run_goal_evaluation_pass", flaky_pass)
    monkeypatch.setattr(main_module, "GOAL_EVALUATION_INTERVAL_SECONDS", 0.01)

    async def _run():
        task = asyncio.create_task(main_module._goal_evaluation_loop())
        assert await asyncio.to_thread(entered.wait, 5)
        for _ in range(200):
            if len(calls) >= 2:
                break
            await asyncio.sleep(0.01)
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task

    try:
        asyncio.run(_run())
    finally:
        main_module._eval_pass_in_flight = None
    assert len(calls) >= 2


def test_await_in_flight_eval_pass_bounded_on_wedged_pass(monkeypatch, caplog):
    """A pass that never finishes cannot stall shutdown past the bound
    (#2355 AC4)."""
    import main as main_module
    from services import goal_service

    gate = threading.Event()
    monkeypatch.setattr(goal_service, "run_goal_evaluation_pass", lambda: gate.wait(timeout=30))
    monkeypatch.setattr(main_module, "GOAL_EVALUATION_SHUTDOWN_TIMEOUT", 0.1)

    async def _run():
        task = asyncio.create_task(main_module._goal_evaluation_loop())
        # Wait until the pass is actually tracked and running.
        for _ in range(100):
            if main_module._eval_pass_in_flight is not None:
                break
            await asyncio.sleep(0.01)
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
        start = time.monotonic()
        with caplog.at_level(logging.WARNING):
            await main_module._await_in_flight_eval_pass()
        assert time.monotonic() - start < 5
        # Release the abandoned thread before the executor shuts down.
        gate.set()
        await asyncio.sleep(0.1)

    try:
        asyncio.run(_run())
    finally:
        main_module._eval_pass_in_flight = None
    assert "still running" in caplog.text
