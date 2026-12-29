"""Unit tests for response_cache — TTL cache hit/miss, clear, stats, and expiry.

The cache module is pure (no DB), so these tests exercise the _TTLCache and the
module-level helpers (clear_api_caches, get_cache_stats) directly.
"""

import sys
import types
import unittest
from unittest.mock import patch

# Stub sqlite_vec before importing app modules (matches conftest pattern).
if "sqlite_vec" not in sys.modules:
    _stub = types.ModuleType("sqlite_vec")
    _stub.__dict__["load"] = lambda _conn: None
    sys.modules["sqlite_vec"] = _stub

import services.response_cache as response_cache_module
from services.response_cache import (
    _TTLCache,
    clear_api_caches,
    get_cache_stats,
    invalidate_cache_groups,
    register_cache_clearer,
    ttl_cache,
)


def _fake_monotonic(start: float | None = None) -> list[float]:
    """Controllable clock for ``services.response_cache.monotonic`` (#2332).

    The cache reads ``monotonic()`` at lookup and store time; patching the
    module attribute with ``lambda: fake[0]`` lets a test jump the clock past
    the TTL instead of sleeping on wall-clock scheduler jitter. Returns the
    mutable single-element holder — advance it by adding seconds.
    """
    return [response_cache_module.monotonic() if start is None else start]


def _tracked_in_flight(target_waiters: int) -> tuple:
    """Build an ``_InFlight`` subclass that signals when followers attach.

    Followers of a coalesced call block on ``flight.event.wait()`` — counting
    those waiters lets a test know *deterministically* that N followers are
    queued behind the leader, replacing the old 50ms "hope they attached"
    sleeps (#2332). Returns ``(all_attached_event, cls)``; patch
    ``response_cache_module._InFlight`` with ``cls``.
    """
    import threading

    attached = threading.Event()
    count = [0]

    class _TrackedInFlight(response_cache_module._InFlight):
        def __init__(self) -> None:
            super().__init__()
            real_wait = self.event.wait

            def _counting_wait(timeout=None):
                count[0] += 1
                if count[0] >= target_waiters:
                    attached.set()
                return real_wait(timeout)

            self.event.wait = _counting_wait  # type: ignore[method-assign]

    return attached, _TrackedInFlight


class TTLCacheHitMissTest(unittest.TestCase):
    def test_cache_hit_on_repeat_call(self):
        cache = _TTLCache(ttl_seconds=60.0)
        calls = []

        @cache.decorator()
        def func(x):
            calls.append(x)
            return x * 2

        self.assertEqual(func(5), 10)
        self.assertEqual(func(5), 10)  # cached
        self.assertEqual(len(calls), 1)  # not re-executed

    def test_cache_miss_on_different_args(self):
        cache = _TTLCache(ttl_seconds=60.0)
        calls = []

        @cache.decorator()
        def func(x):
            calls.append(x)
            return x * 2

        self.assertEqual(func(1), 2)
        self.assertEqual(func(2), 4)
        self.assertEqual(len(calls), 2)

    def test_cache_miss_on_different_kwargs(self):
        cache = _TTLCache(ttl_seconds=60.0)
        calls = []

        @cache.decorator()
        def func(a, b=0):
            calls.append((a, b))
            return a + b

        self.assertEqual(func(1, b=2), 3)
        self.assertEqual(func(1, b=3), 4)  # different b → miss
        self.assertEqual(len(calls), 2)


class TTLCacheClearTest(unittest.TestCase):
    def test_cache_clear_resets_cache(self):
        cache = _TTLCache(ttl_seconds=60.0)
        calls = []

        @cache.decorator()
        def func(x):
            calls.append(x)
            return x

        func(1)
        func(1)  # hit
        self.assertEqual(len(calls), 1)

        func.cache_clear()
        func(1)  # miss after clear
        self.assertEqual(len(calls), 2)

    def test_clear_api_caches_invokes_registered_clearers(self):
        cache = _TTLCache(ttl_seconds=60.0)
        calls = []

        @cache.decorator()
        def func(x):
            calls.append(x)
            return x

        register_cache_clearer(func.cache_clear)
        func(1)
        func(1)
        self.assertEqual(len(calls), 1)

        clear_api_caches()
        func(1)
        self.assertEqual(len(calls), 2)


class TTLCacheStatsTest(unittest.TestCase):
    def setUp(self):
        # Swap the module-level _cache for a fresh instance so stats are
        # isolated per test and get_cache_stats() reflects only our calls.
        self._orig_cache = response_cache_module._cache
        self._orig_clearers = list(response_cache_module._REGISTERED_CLEARERS)
        response_cache_module._cache = _TTLCache(ttl_seconds=60.0)
        response_cache_module._REGISTERED_CLEARERS.clear()

    def tearDown(self):
        response_cache_module._cache = self._orig_cache
        response_cache_module._REGISTERED_CLEARERS.clear()
        response_cache_module._REGISTERED_CLEARERS.extend(self._orig_clearers)

    def test_get_cache_stats_returns_hits_misses(self):
        @ttl_cache()
        def func(x):
            return x

        func(1)  # miss
        func(1)  # hit
        func(2)  # miss

        stats = get_cache_stats()
        self.assertTrue(stats["initialized"])
        self.assertEqual(stats["hits"], 1)
        self.assertEqual(stats["misses"], 2)
        self.assertEqual(stats["total"], 3)
        self.assertEqual(stats["hit_rate_pct"], 33)

    def test_get_cache_stats_includes_config(self):
        stats = get_cache_stats()
        self.assertEqual(stats["ttl_seconds"], 60.0)
        self.assertEqual(stats["max_entries"], 256)
        self.assertIn("registered_clearers", stats)


class TTLCacheExpiryTest(unittest.TestCase):
    def test_ttl_expiry_returns_stale_and_re_executes(self):
        cache = _TTLCache(ttl_seconds=0.05)
        calls = []

        @cache.decorator()
        def func(x):
            calls.append(x)
            return x

        # Injected clock: jump past the TTL deterministically instead of
        # sleeping 0.1s on wall-clock scheduler jitter (#2332).
        fake_now = _fake_monotonic()
        with patch.object(response_cache_module, "monotonic", lambda: fake_now[0]):
            func(1)
            self.assertEqual(len(calls), 1)
            fake_now[0] += 1.0  # >> ttl_seconds=0.05 → entry is stale
            func(1)  # expired → re-execute
            self.assertEqual(len(calls), 2)

    def test_ttl_not_expired_within_window(self):
        cache = _TTLCache(ttl_seconds=60.0)
        calls = []

        @cache.decorator()
        def func(x):
            calls.append(x)
            return x

        func(1)
        func(1)
        self.assertEqual(len(calls), 1)  # still cached


class TTLCacheIgnoreParamsTest(unittest.TestCase):
    def test_ignore_params_excludes_from_key(self):
        cache = _TTLCache(ttl_seconds=60.0)
        calls = []

        @cache.decorator(ignore_params={"token"})
        def func(x, token=""):
            calls.append(x)
            return x

        self.assertEqual(func(1, token="a"), 1)
        self.assertEqual(func(1, token="b"), 1)  # token ignored → hit
        self.assertEqual(len(calls), 1)

    def test_db_param_always_ignored(self):
        cache = _TTLCache(ttl_seconds=60.0)
        calls = []

        @cache.decorator()
        def func(x, db=None):
            calls.append(x)
            return x

        self.assertEqual(func(1, db="session1"), 1)
        self.assertEqual(func(1, db="session2"), 1)  # db ignored → hit
        self.assertEqual(len(calls), 1)


class CacheGroupInvalidationTest(unittest.TestCase):
    """Scoped invalidation (#1522): writes clear only the cache groups they
    affect instead of blanket-clearing every cached endpoint."""

    def setUp(self):
        self._orig_clearers = list(response_cache_module._REGISTERED_CLEARERS)
        response_cache_module._REGISTERED_CLEARERS.clear()

    def tearDown(self):
        response_cache_module._REGISTERED_CLEARERS.clear()
        response_cache_module._REGISTERED_CLEARERS.extend(self._orig_clearers)

    def test_invalidate_groups_clears_only_matching_group(self):
        cache = _TTLCache(ttl_seconds=60.0)
        calls = []

        @cache.decorator()
        def notes_cache(x):
            calls.append(("notes", x))
            return x

        @cache.decorator()
        def planning_cache(x):
            calls.append(("planning", x))
            return x

        register_cache_clearer(notes_cache.cache_clear, groups={"notes", "tags"})
        register_cache_clearer(planning_cache.cache_clear, groups={"planning"})

        notes_cache(1)
        planning_cache(1)
        self.assertEqual(len(calls), 2)

        invalidate_cache_groups("notes")
        notes_cache(1)  # evicted → re-executes
        planning_cache(1)  # untouched → still a hit
        self.assertEqual(len(calls), 3)
        self.assertEqual(calls[-1], ("notes", 1))

    def test_invalidate_groups_supports_multiple_groups(self):
        cache = _TTLCache(ttl_seconds=60.0)
        calls = []

        @cache.decorator()
        def func(x):
            calls.append(x)
            return x

        register_cache_clearer(func.cache_clear, groups={"notes", "tags"})
        func(1)
        func(1)
        self.assertEqual(len(calls), 1)

        invalidate_cache_groups("notes", "planning")
        func(1)
        self.assertEqual(len(calls), 2)

    def test_invalidate_unknown_group_clears_nothing(self):
        cache = _TTLCache(ttl_seconds=60.0)
        calls = []

        @cache.decorator()
        def func(x):
            calls.append(x)
            return x

        register_cache_clearer(func.cache_clear, groups={"notes"})
        func(1)

        invalidate_cache_groups("nonexistent")
        func(1)  # still cached
        self.assertEqual(len(calls), 1)

    def test_clearer_without_groups_only_cleared_by_full_clear(self):
        cache = _TTLCache(ttl_seconds=60.0)
        calls = []

        @cache.decorator()
        def func(x):
            calls.append(x)
            return x

        register_cache_clearer(func.cache_clear)  # no groups
        func(1)

        invalidate_cache_groups("notes", "tags", "planning", "gamification")
        func(1)  # group invalidation must not touch it
        self.assertEqual(len(calls), 1)

        clear_api_caches()
        func(1)  # full clear still evicts it
        self.assertEqual(len(calls), 2)

    def test_clear_api_caches_clears_grouped_clearers_too(self):
        cache = _TTLCache(ttl_seconds=60.0)
        calls = []

        @cache.decorator()
        def func(x):
            calls.append(x)
            return x

        register_cache_clearer(func.cache_clear, groups={"notes"})
        func(1)
        clear_api_caches()
        func(1)
        self.assertEqual(len(calls), 2)

    def test_default_module_ttl_is_raised(self):
        # #1522 — the shared cache TTL was raised from 5s (which, combined
        # with blanket invalidation on every write, meant the tag graph /
        # skills / planning caches effectively never hit).
        self.assertGreaterEqual(response_cache_module._cache.ttl_seconds, 30.0)


class TTLCacheEvictionTest(unittest.TestCase):
    def test_max_entries_evicts_oldest(self):
        cache = _TTLCache(ttl_seconds=60.0, max_entries=2)
        calls = []

        @cache.decorator()
        def func(x):
            calls.append(x)
            return x

        func(1)
        func(2)
        func(3)  # exceeds capacity → evict oldest (1)
        self.assertEqual(len(calls), 3)

        stats = cache.stats.snapshot()
        self.assertGreaterEqual(stats["evictions"], 1)

    def test_eviction_removes_stale_first(self):
        cache = _TTLCache(ttl_seconds=0.05, max_entries=2)
        calls = []

        @cache.decorator()
        def func(x):
            calls.append(x)
            return x

        # Injected clock: entry 1 goes stale deterministically (#2332).
        fake_now = _fake_monotonic()
        with patch.object(response_cache_module, "monotonic", lambda: fake_now[0]):
            func(1)
            fake_now[0] += 1.0  # entry 1 now stale
            func(2)
            func(3)  # at capacity, but 1 is stale → evict stale
            stats = cache.stats.snapshot()
            self.assertGreaterEqual(stats["evictions"], 1)


class TTLCacheSingleFlightTest(unittest.TestCase):
    """In-flight request coalescing (#2146): N concurrent identical misses
    must execute the wrapped callable once and share its result."""

    def test_concurrent_identical_misses_execute_once(self):
        import threading
        from concurrent.futures import ThreadPoolExecutor

        cache = _TTLCache(ttl_seconds=60.0)
        call_count = 0
        count_lock = threading.Lock()
        started = threading.Event()
        release = threading.Event()
        n = 10

        @cache.decorator()
        def expensive(x):
            nonlocal call_count
            with count_lock:
                call_count += 1
            started.set()
            release.wait(timeout=5.0)
            return x * 10

        attached, tracked = _tracked_in_flight(n - 1)
        with patch.object(response_cache_module, "_InFlight", tracked):
            with ThreadPoolExecutor(max_workers=n) as pool:
                leader = pool.submit(expensive, 7)
                self.assertTrue(started.wait(timeout=5.0))
                # The leader is provably in-flight; wait until every follower
                # has attached to its flight — deterministic, no sleep (#2332).
                futures = [leader] + [pool.submit(expensive, 7) for _ in range(n - 1)]
                self.assertTrue(attached.wait(timeout=5.0))
                release.set()
                results = [f.result(timeout=5.0) for f in futures]

        self.assertEqual(results, [70] * n)
        self.assertEqual(call_count, 1)
        stats = cache.stats.snapshot()
        self.assertEqual(stats["misses"], 1)
        self.assertEqual(stats["hits"], n - 1)

    def test_concurrent_distinct_keys_run_in_parallel(self):
        import threading
        from concurrent.futures import ThreadPoolExecutor

        cache = _TTLCache(ttl_seconds=60.0)
        barrier = threading.Barrier(2, timeout=5.0)

        @cache.decorator()
        def func(x):
            # Both keys must enter concurrently to clear the barrier.
            barrier.wait()
            return x * 2

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(func, 1)
            f2 = pool.submit(func, 2)
            self.assertEqual(f1.result(timeout=5.0), 2)
            self.assertEqual(f2.result(timeout=5.0), 4)

    def test_leader_exception_propagates_and_subsequent_call_retries(self):
        import threading
        from concurrent.futures import ThreadPoolExecutor

        cache = _TTLCache(ttl_seconds=60.0)
        attempts = 0
        started = threading.Event()
        release = threading.Event()

        @cache.decorator()
        def flaky(x):
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                started.set()
                release.wait(timeout=5.0)
                raise RuntimeError("boom")
            return x + 1

        attached, tracked = _tracked_in_flight(3)
        with patch.object(response_cache_module, "_InFlight", tracked):
            with ThreadPoolExecutor(max_workers=4) as pool:
                leader = pool.submit(flaky, 5)
                self.assertTrue(started.wait(timeout=5.0))
                # Wait until all 3 followers are attached to the leader's
                # flight before letting it fail — otherwise a late follower
                # could become a second leader and re-run the callable (#2332).
                futures = [leader] + [pool.submit(flaky, 5) for _ in range(3)]
                self.assertTrue(attached.wait(timeout=5.0))
                release.set()
                errors = []
                for f in futures:
                    with self.assertRaises(RuntimeError) as ctx:
                        f.result(timeout=5.0)
                    errors.append(str(ctx.exception))

        self.assertEqual(errors, ["boom"] * 4)
        self.assertEqual(attempts, 1)
        # Failed call must not poison cache or in_flight; next call succeeds.
        self.assertEqual(flaky(5), 6)
        self.assertEqual(attempts, 2)

    def test_cache_clear_during_inflight_does_not_store_stale_value(self):
        import threading
        from concurrent.futures import ThreadPoolExecutor

        cache = _TTLCache(ttl_seconds=60.0)
        version = 1
        started = threading.Event()
        release = threading.Event()

        @cache.decorator()
        def read_value(x):
            seen = version
            if seen == 1:
                started.set()
                release.wait(timeout=5.0)
            return (x, seen)

        attached, tracked = _tracked_in_flight(1)
        with patch.object(response_cache_module, "_InFlight", tracked):
            with ThreadPoolExecutor(max_workers=2) as pool:
                f1 = pool.submit(read_value, "k")
                self.assertTrue(started.wait(timeout=5.0))
                f2 = pool.submit(read_value, "k")
                # f2 must be attached to the leader's flight BEFORE the clear:
                # after in_flight.clear() a late f2 would become a new leader
                # and observe version 2 — deterministic attach, no sleep (#2332).
                self.assertTrue(attached.wait(timeout=5.0))
                version = 2
                read_value.cache_clear()
                release.set()
                self.assertEqual(f1.result(timeout=5.0), ("k", 1))
                self.assertEqual(f2.result(timeout=5.0), ("k", 1))

        # Pre-clear value was not cached, so next call observes version 2.
        self.assertEqual(read_value("k"), ("k", 2))


if __name__ == "__main__":
    unittest.main()
