"""Tests for the shared worker → API credential refresher (auth.py, #1302).

``get_auth_token`` funnels every worker task through one ``asyncio.Lock`` so
a burst of concurrent 401-retry (``force=True``) paths performs exactly one
fetch instead of a refresh stampede. These tests pin the single-flight
contract: cache reuse, one fetch per wave, and a fresh fetch for the next
wave of forcing callers.
"""

import asyncio
import os
import sys
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

# Make worker sources importable from repo root during CI.
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import auth as shared_auth  # noqa: E402
from watchers import vault_watcher  # noqa: E402


def _reset_auth_state() -> None:
    shared_auth._token_cache = None
    shared_auth._refresh_generation = 0
    # The lock binds to the first loop that contends for it — each
    # IsolatedAsyncioTestCase test runs its own loop, so re-create it.
    shared_auth._auth_lock = asyncio.Lock()


class TestSingleFlightAuth(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        _reset_auth_state()

    def tearDown(self):
        _reset_auth_state()

    async def test_token_is_cached_across_calls(self):
        with patch.object(shared_auth, "_fetch_token", new=AsyncMock(return_value="tok-1")) as fetch:
            first = await shared_auth.get_auth_token(MagicMock())
            second = await shared_auth.get_auth_token(MagicMock())
            self.assertEqual(first, "tok-1")
            self.assertEqual(second, "tok-1")
            self.assertEqual(fetch.await_count, 1)

    async def test_concurrent_force_calls_fetch_once(self):
        """N simultaneous 401-retry paths → exactly one credential fetch
        (the single-flight contract of #1302)."""
        calls = []

        async def slow_fetch(client):
            calls.append(1)
            await asyncio.sleep(0.05)  # let every waiter queue on the lock
            return "tok-wave-1"

        with patch.object(shared_auth, "_fetch_token", side_effect=slow_fetch):
            tokens = await asyncio.gather(*(shared_auth.get_auth_token(MagicMock(), force=True) for _ in range(6)))
            self.assertEqual(tokens, ["tok-wave-1"] * 6)
            self.assertEqual(len(calls), 1)

    async def test_next_force_wave_fetches_again(self):
        """A *later* forcing caller gets a fresh fetch — the generation
        check only dedups callers that queued on the same in-flight
        refresh."""
        with patch.object(
            shared_auth,
            "_fetch_token",
            new=AsyncMock(side_effect=["tok-1", "tok-2"]),
        ) as fetch:
            self.assertEqual(await shared_auth.get_auth_token(MagicMock(), force=True), "tok-1")
            self.assertEqual(await shared_auth.get_auth_token(MagicMock(), force=True), "tok-2")
            self.assertEqual(fetch.await_count, 2)

    async def test_force_while_refresh_in_flight_reuses_result(self):
        """A forcing caller that queued *behind* an in-flight refresh sees
        the bumped generation and must not fetch a second time."""
        fetch_started = asyncio.Event()
        release_fetch = asyncio.Event()

        async def gated_fetch(client):
            fetch_started.set()
            await release_fetch.wait()
            return "tok-shared"

        with patch.object(shared_auth, "_fetch_token", side_effect=gated_fetch) as fetch:
            task1 = asyncio.create_task(shared_auth.get_auth_token(MagicMock(), force=True))
            await fetch_started.wait()
            task2 = asyncio.create_task(shared_auth.get_auth_token(MagicMock(), force=True))
            # task2 is now parked on the lock while task1's fetch runs.
            release_fetch.set()
            self.assertEqual(await task1, "tok-shared")
            self.assertEqual(await task2, "tok-shared")
            self.assertEqual(fetch.await_count, 1)

    async def test_fetch_error_propagates_and_leaves_no_cache(self):
        """A failed fetch must not poison the cache — the next caller
        retries the fetch."""
        with patch.object(
            shared_auth,
            "_fetch_token",
            new=AsyncMock(side_effect=[RuntimeError("boom"), "tok-recovered"]),
        ) as fetch:
            with self.assertRaises(RuntimeError):
                await shared_auth.get_auth_token(MagicMock())
            self.assertIsNone(shared_auth._token_cache)
            self.assertEqual(await shared_auth.get_auth_token(MagicMock()), "tok-recovered")
            self.assertEqual(fetch.await_count, 2)

    async def test_vault_watcher_delegates_to_shared_single_flight(self):
        """``vault_watcher.get_auth_token`` is a thin wrapper over the
        shared refresher — one fetch regardless of which task asks."""
        with patch.object(shared_auth, "_fetch_token", new=AsyncMock(return_value="tok-w")) as fetch:
            token = await vault_watcher.get_auth_token(MagicMock())
            self.assertEqual(token, "tok-w")
            self.assertEqual(fetch.await_count, 1)


if __name__ == "__main__":
    unittest.main()
