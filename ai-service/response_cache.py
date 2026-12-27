"""In-process TTL + size-bounded response cache for AI provider calls.

Avoids re-calling providers for identical inputs (same text + model). The
model is part of the cache key so changing the configured model invalidates
stale entries automatically.

This is a simple in-memory cache suitable for a single ai-service instance.
For multi-instance deployments a shared store (e.g. Redis) would be needed,
but that is out of scope here and the project does not currently run multiple
ai-service replicas.
"""

import asyncio
import hashlib
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from threading import Event, Lock
from typing import Any, TypeVar, cast

from config import settings

T = TypeVar("T")


class _SyncInFlight:
    __slots__ = ("event", "value", "error")

    def __init__(self) -> None:
        self.event = Event()
        self.value: Any = None
        self.error: BaseException | None = None


class _AsyncInFlight:
    __slots__ = ("event", "value", "error")

    def __init__(self) -> None:
        self.event = asyncio.Event()
        self.value: Any = None
        self.error: BaseException | None = None


class TTLCache:
    def __init__(self, max_size: int, ttl_seconds: float):
        self._max_size = max(max_size, 1)
        self._ttl = max(0.0, ttl_seconds)
        self._data: OrderedDict[str, tuple[float, Any]] = OrderedDict()
        self._lock = Lock()
        self._generation = 0
        self._inflight: dict[str, _SyncInFlight] = {}
        self._async_inflight: dict[str, _AsyncInFlight] = {}

    def _is_expired(self, ts: float) -> bool:
        return self._ttl <= 0 or (time.monotonic() - ts) >= self._ttl

    def _get_unlocked(self, key: str) -> tuple[bool, Any]:
        entry = self._data.get(key)
        if entry is None:
            return False, None
        ts, value = entry
        if self._is_expired(ts):
            self._data.pop(key, None)
            return False, None
        self._data.move_to_end(key)
        return True, value

    def _set_unlocked(self, key: str, value: Any) -> None:
        self._data[key] = (time.monotonic(), value)
        self._data.move_to_end(key)
        while len(self._data) > self._max_size:
            self._data.popitem(last=False)

    def get(self, key: str) -> Any:
        with self._lock:
            hit, value = self._get_unlocked(key)
            return value if hit else None

    def set(self, key: str, value: Any) -> None:
        with self._lock:
            self._set_unlocked(key, value)

    def get_or_compute(self, key: str, compute: Callable[[], T]) -> T:
        """Return cached value for ``key``, coalescing concurrent misses.

        The first miss executes ``compute()`` while subsequent callers for the
        same key wait on a per-key ``threading.Event`` and receive the same
        result (or re-raise the same exception).
        """
        with self._lock:
            hit, value = self._get_unlocked(key)
            if hit:
                return cast(T, value)
            flight = self._inflight.get(key)
            if flight is None:
                flight = _SyncInFlight()
                self._inflight[key] = flight
                my_gen = self._generation
                is_leader = True
            else:
                is_leader = False

        if not is_leader:
            flight.event.wait()
            if flight.error is not None:
                raise flight.error
            return cast(T, flight.value)

        try:
            computed = compute()
        except BaseException as exc:
            flight.error = exc
            with self._lock:
                if self._inflight.get(key) is flight:
                    del self._inflight[key]
            flight.event.set()
            raise

        flight.value = computed
        with self._lock:
            if self._inflight.get(key) is flight:
                del self._inflight[key]
            if self._generation == my_gen:
                self._set_unlocked(key, computed)
        flight.event.set()
        return computed

    async def get_or_compute_async(self, key: str, compute: Callable[[], Awaitable[T]]) -> T:
        """Async single-flight cache lookup/populate for ``key``.

        Concurrent coroutines missing on the same key await the leader's
        ``asyncio.Event`` instead of issuing duplicate provider calls.
        """
        with self._lock:
            hit, value = self._get_unlocked(key)
            if hit:
                return cast(T, value)
            flight = self._async_inflight.get(key)
            if flight is None:
                flight = _AsyncInFlight()
                self._async_inflight[key] = flight
                my_gen = self._generation
                is_leader = True
            else:
                is_leader = False

        if not is_leader:
            await flight.event.wait()
            if flight.error is not None:
                raise flight.error
            return cast(T, flight.value)

        try:
            computed = await compute()
        except BaseException as exc:
            flight.error = exc
            with self._lock:
                if self._async_inflight.get(key) is flight:
                    del self._async_inflight[key]
            flight.event.set()
            raise

        flight.value = computed
        with self._lock:
            if self._async_inflight.get(key) is flight:
                del self._async_inflight[key]
            if self._generation == my_gen:
                self._set_unlocked(key, computed)
        flight.event.set()
        return computed

    def clear(self) -> None:
        with self._lock:
            self._generation += 1
            self._data.clear()
            self._inflight.clear()
            self._async_inflight.clear()


_cache = TTLCache(max_size=settings.cache_max_size, ttl_seconds=settings.cache_ttl_seconds)


def cache_key(*parts: str) -> str:
    """Build a stable SHA-256 cache key from the given string parts.

    Each part is length-prefixed before hashing so distinct part lists can
    never collide — e.g. ``("a,b", "c")`` and ``("a", "b,c")`` hash
    differently even though a plain join would merge them (#1330).
    """
    raw = "".join(f"{len(part.encode('utf-8'))}:{part}" for part in parts)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def get_cache() -> TTLCache:
    return _cache
