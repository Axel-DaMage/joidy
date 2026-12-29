from __future__ import annotations

import logging
from collections.abc import Callable
from functools import wraps
from inspect import signature
from threading import Event, RLock
from time import monotonic
from typing import Any, ParamSpec, Protocol, TypeVar, cast

logger = logging.getLogger(__name__)
P = ParamSpec("P")
R = TypeVar("R", covariant=True)


class _InFlight:
    __slots__ = ("event", "value", "error")

    def __init__(self) -> None:
        self.event = Event()
        self.value: Any = None
        self.error: BaseException | None = None


class CachedCallable(Protocol[P, R]):
    cache_clear: Callable[[], None]

    def __call__(self, *args: P.args, **kwargs: P.kwargs) -> R: ...


class _CacheStats:
    """Thread-safe cache hit/miss counters."""

    def __init__(self) -> None:
        self._lock = RLock()
        self.hits = 0
        self.misses = 0
        self.evictions = 0

    def record_hit(self) -> None:
        with self._lock:
            self.hits += 1

    def record_miss(self) -> None:
        with self._lock:
            self.misses += 1

    def record_eviction(self) -> None:
        with self._lock:
            self.evictions += 1

    def snapshot(self) -> dict[str, int]:
        with self._lock:
            total = self.hits + self.misses
            return {
                "hits": self.hits,
                "misses": self.misses,
                "evictions": self.evictions,
                "total": total,
                "hit_rate_pct": int(self.hits / total * 100) if total > 0 else 0,
            }


class _TTLCache:
    def __init__(self, ttl_seconds: float, max_entries: int = 256):
        self.ttl_seconds = ttl_seconds
        self.max_entries = max_entries
        self.stats = _CacheStats()

    def decorator(self, ignore_params: set[str] | None = None) -> Callable[[Callable[P, R]], CachedCallable[P, R]]:
        ignore_params = ignore_params or set()
        ignore_params.add("db")  # Defensive: always ignore standard database sessions in cache keys

        def wrap(func: Callable[P, R]) -> CachedCallable[P, R]:
            values: dict[tuple[Any, ...], tuple[float, Any]] = {}
            in_flight: dict[tuple[Any, ...], _InFlight] = {}
            generation = 0
            lock = RLock()
            sig = signature(func)
            param_names = tuple(sig.parameters)

            @wraps(func)
            def cached(*args: Any, **kwargs: Any) -> Any:
                bound = sig.bind_partial(*args, **kwargs)
                key = tuple(
                    (name, bound.arguments.get(name))
                    for name in param_names
                    if name not in ignore_params and name in bound.arguments
                )
                now = monotonic()
                with lock:
                    hit = values.get(key)
                    if hit and now - hit[0] < self.ttl_seconds:
                        self.stats.record_hit()
                        return hit[1]
                    flight = in_flight.get(key)
                    if flight is None:
                        flight = _InFlight()
                        in_flight[key] = flight
                        my_gen = generation
                        is_leader = True
                    else:
                        is_leader = False

                if not is_leader:
                    flight.event.wait()
                    if flight.error is not None:
                        raise flight.error
                    self.stats.record_hit()
                    return flight.value

                self.stats.record_miss()
                try:
                    value = func(*args, **kwargs)
                except BaseException as exc:
                    flight.error = exc
                    with lock:
                        if in_flight.get(key) is flight:
                            del in_flight[key]
                    flight.event.set()
                    raise

                done_at = monotonic()
                flight.value = value
                with lock:
                    if in_flight.get(key) is flight:
                        del in_flight[key]
                    if generation == my_gen:
                        # Evict stale entries if at capacity
                        if len(values) >= self.max_entries:
                            stale_keys = [k for k, (ts, _) in values.items() if done_at - ts >= self.ttl_seconds]
                            for k in stale_keys:
                                del values[k]
                                self.stats.record_eviction()
                            # If still at capacity, remove oldest entry
                            if len(values) >= self.max_entries:
                                oldest_key = min(values, key=lambda k: values[k][0])
                                del values[oldest_key]
                                self.stats.record_eviction()

                        values[key] = (done_at, value)
                flight.event.set()
                return value

            def cache_clear() -> None:
                nonlocal generation
                with lock:
                    generation += 1
                    in_flight.clear()
                    evicted = len(values)
                    values.clear()
                    for _ in range(evicted):
                        self.stats.record_eviction()

            cast(Any, cached).cache_clear = cache_clear
            return cast(CachedCallable[P, R], cached)

        return wrap


_cache = _TTLCache(ttl_seconds=60.0, max_entries=256)


def ttl_cache(*, ignore_params: set[str] | None = None) -> Callable[[Callable[P, R]], CachedCallable[P, R]]:
    return _cache.decorator(ignore_params=ignore_params)


def clear_api_caches() -> None:
    for clearer, _groups in _REGISTERED_CLEARERS:
        clearer()


def invalidate_cache_groups(*groups: str) -> None:
    """Clear only the caches registered under any of the given groups.

    Cached functions declare the write domains that invalidate them via
    ``register_cache_clearer(..., groups={...})`` (conventional groups:
    "notes", "tags", "skills", "planning", "gamification"). Mutation code
    then calls e.g. ``invalidate_cache_groups("notes")`` so a note write
    evicts the tag graph / tag counts / skills caches without also nuking
    unrelated entries (planning assignments, gamification stats) — the old
    blanket ``clear_api_caches()`` on every write made the caches useless
    for actively-editing users (#1522).
    """
    wanted = frozenset(groups)
    for clearer, registered in _REGISTERED_CLEARERS:
        if registered & wanted:
            clearer()


_REGISTERED_CLEARERS: list[tuple[Callable[[], None], frozenset[str]]] = []


def register_cache_clearer(clearer: Callable[[], None], *, groups: set[str] | None = None) -> None:
    """Register ``clearer`` for ``clear_api_caches()``; ``groups`` optionally
    scopes it to ``invalidate_cache_groups()`` calls. No groups = cleared
    only by a full ``clear_api_caches()``."""
    _REGISTERED_CLEARERS.append((clearer, frozenset(groups or ())))


def get_cache_stats() -> dict[str, Any]:
    """Return cache performance statistics."""
    return {
        "initialized": True,
        "ttl_seconds": _cache.ttl_seconds,
        "max_entries": _cache.max_entries,
        "registered_clearers": len(_REGISTERED_CLEARERS),
        **_cache.stats.snapshot(),
    }
