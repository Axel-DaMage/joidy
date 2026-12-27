"""Unit tests for response_cache.TTLCache and cache_key."""

import asyncio
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor

from response_cache import TTLCache, cache_key, get_cache


class TestTTLCache(unittest.TestCase):
    def test_set_and_get_roundtrip(self):
        cache = TTLCache(max_size=10, ttl_seconds=60)
        cache.set("k", [1.0, 2.0])
        self.assertEqual(cache.get("k"), [1.0, 2.0])

    def test_missing_key_returns_none(self):
        cache = TTLCache(max_size=10, ttl_seconds=60)
        self.assertIsNone(cache.get("nope"))

    def test_zero_ttl_expires_immediately(self):
        cache = TTLCache(max_size=10, ttl_seconds=0)
        cache.set("k", "v")
        self.assertIsNone(cache.get("k"))

    def test_expired_entry_is_removed(self):
        cache = TTLCache(max_size=10, ttl_seconds=0)
        cache.set("k", "v")
        cache.get("k")
        self.assertNotIn("k", cache._data)

    def test_evicts_oldest_when_full(self):
        cache = TTLCache(max_size=2, ttl_seconds=60)
        cache.set("a", 1)
        cache.set("b", 2)
        cache.set("c", 3)
        self.assertIsNone(cache.get("a"))
        self.assertEqual(cache.get("b"), 2)
        self.assertEqual(cache.get("c"), 3)

    def test_get_refreshes_lru_order(self):
        cache = TTLCache(max_size=2, ttl_seconds=60)
        cache.set("a", 1)
        cache.set("b", 2)
        cache.get("a")  # refresh "a" so "b" becomes oldest
        cache.set("c", 3)
        self.assertEqual(cache.get("a"), 1)
        self.assertIsNone(cache.get("b"))
        self.assertEqual(cache.get("c"), 3)

    def test_set_overwrites_existing_key(self):
        cache = TTLCache(max_size=10, ttl_seconds=60)
        cache.set("k", "old")
        cache.set("k", "new")
        self.assertEqual(cache.get("k"), "new")

    def test_clear_empties_cache(self):
        cache = TTLCache(max_size=10, ttl_seconds=60)
        cache.set("k", "v")
        cache.clear()
        self.assertIsNone(cache.get("k"))

    def test_max_size_floor_is_one(self):
        cache = TTLCache(max_size=0, ttl_seconds=60)
        cache.set("a", 1)
        cache.set("b", 2)
        self.assertIsNone(cache.get("a"))
        self.assertEqual(cache.get("b"), 2)


class TestCacheKey(unittest.TestCase):
    def test_cache_key_deterministic(self):
        self.assertEqual(cache_key("embed", "model", "text"), cache_key("embed", "model", "text"))

    def test_cache_key_changes_with_parts(self):
        self.assertNotEqual(cache_key("embed", "m1", "text"), cache_key("embed", "m2", "text"))

    def test_cache_key_is_hex_sha256(self):
        key = cache_key("a", "b")
        self.assertEqual(len(key), 64)
        int(key, 16)  # raises if not hex


class TestGetCache(unittest.TestCase):
    def test_get_cache_returns_singleton(self):
        self.assertIs(get_cache(), get_cache())


class TestTTLCacheSingleFlight(unittest.TestCase):
    """In-flight request coalescing (#2146) for both async and sync callers."""

    def test_async_concurrent_identical_misses_execute_once(self):
        async def scenario():
            cache = TTLCache(max_size=10, ttl_seconds=60)
            calls = 0
            started = asyncio.Event()
            release = asyncio.Event()
            n = 12

            async def compute():
                nonlocal calls
                calls += 1
                started.set()
                await release.wait()
                return [0.1, 0.2, 0.3]

            tasks = [asyncio.create_task(cache.get_or_compute_async("k", compute)) for _ in range(n)]
            await asyncio.wait_for(started.wait(), timeout=5.0)
            # Yield once so all remaining tasks register as waiters.
            await asyncio.sleep(0)
            release.set()
            results = await asyncio.gather(*tasks)

            self.assertEqual(results, [[0.1, 0.2, 0.3]] * n)
            self.assertEqual(calls, 1)
            # Subsequent call hits cache without recomputing.
            self.assertEqual(await cache.get_or_compute_async("k", compute), [0.1, 0.2, 0.3])
            self.assertEqual(calls, 1)

        asyncio.run(scenario())

    def test_async_distinct_keys_run_concurrently(self):
        async def scenario():
            cache = TTLCache(max_size=10, ttl_seconds=60)
            entered = 0
            both_entered = asyncio.Event()

            async def compute(val):
                nonlocal entered
                entered += 1
                if entered == 2:
                    both_entered.set()
                await asyncio.wait_for(both_entered.wait(), timeout=5.0)
                return val

            r1, r2 = await asyncio.gather(
                cache.get_or_compute_async("a", lambda: compute(1)),
                cache.get_or_compute_async("b", lambda: compute(2)),
            )
            self.assertEqual((r1, r2), (1, 2))

        asyncio.run(scenario())

    def test_async_leader_error_propagates_and_retries(self):
        async def scenario():
            cache = TTLCache(max_size=10, ttl_seconds=60)
            attempts = 0
            started = asyncio.Event()
            release = asyncio.Event()

            async def compute():
                nonlocal attempts
                attempts += 1
                if attempts == 1:
                    started.set()
                    await release.wait()
                    raise RuntimeError("provider error")
                return "recovered"

            tasks = [asyncio.create_task(cache.get_or_compute_async("k", compute)) for _ in range(5)]
            await asyncio.wait_for(started.wait(), timeout=5.0)
            await asyncio.sleep(0)
            release.set()
            results = await asyncio.gather(*tasks, return_exceptions=True)

            self.assertEqual(attempts, 1)
            for res in results:
                self.assertIsInstance(res, RuntimeError)
                self.assertEqual(str(res), "provider error")

            # Retry succeeds and populates cache.
            self.assertEqual(await cache.get_or_compute_async("k", compute), "recovered")
            self.assertEqual(attempts, 2)

        asyncio.run(scenario())

    def test_async_cancelling_waiter_does_not_cancel_leader(self):
        async def scenario():
            cache = TTLCache(max_size=10, ttl_seconds=60)
            calls = 0
            started = asyncio.Event()
            release = asyncio.Event()

            async def compute():
                nonlocal calls
                calls += 1
                started.set()
                await release.wait()
                return "ok"

            leader = asyncio.create_task(cache.get_or_compute_async("k", compute))
            await asyncio.wait_for(started.wait(), timeout=5.0)
            waiter1 = asyncio.create_task(cache.get_or_compute_async("k", compute))
            waiter2 = asyncio.create_task(cache.get_or_compute_async("k", compute))
            await asyncio.sleep(0)

            waiter1.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await waiter1

            release.set()
            self.assertEqual(await leader, "ok")
            self.assertEqual(await waiter2, "ok")
            self.assertEqual(calls, 1)

        asyncio.run(scenario())

    def test_async_clear_during_inflight_skips_caching_stale_result(self):
        async def scenario():
            cache = TTLCache(max_size=10, ttl_seconds=60)
            version = 1
            started = asyncio.Event()
            release = asyncio.Event()

            async def compute():
                seen = version
                if seen == 1:
                    started.set()
                    await release.wait()
                return f"v{seen}"

            t1 = asyncio.create_task(cache.get_or_compute_async("k", compute))
            await asyncio.wait_for(started.wait(), timeout=5.0)
            t2 = asyncio.create_task(cache.get_or_compute_async("k", compute))
            await asyncio.sleep(0)

            version = 2
            cache.clear()
            release.set()
            self.assertEqual(await t1, "v1")
            self.assertEqual(await t2, "v1")
            self.assertEqual(await cache.get_or_compute_async("k", compute), "v2")

        asyncio.run(scenario())

    def test_sync_concurrent_identical_misses_execute_once(self):
        cache = TTLCache(max_size=10, ttl_seconds=60)
        calls = 0
        count_lock = threading.Lock()
        started = threading.Event()
        release = threading.Event()
        n = 10

        def compute():
            nonlocal calls
            with count_lock:
                calls += 1
            started.set()
            release.wait(timeout=5.0)
            return "sync-val"

        with ThreadPoolExecutor(max_workers=n) as pool:
            futures = [pool.submit(cache.get_or_compute, "k", compute) for _ in range(n)]
            self.assertTrue(started.wait(timeout=5.0))
            time.sleep(0.05)
            release.set()
            results = [f.result(timeout=5.0) for f in futures]

        self.assertEqual(results, ["sync-val"] * n)
        self.assertEqual(calls, 1)


if __name__ == "__main__":
    unittest.main()
