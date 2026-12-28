"""SQLAlchemy query-count regression harness for the API test suite (#2124).

Captures every SQL statement executed through SQLAlchemy while active —
including statements executed inside worker threads (``asyncio.to_thread``,
#2160) and ``SessionLocal()`` sessions — by attaching a thread-safe
``before_cursor_execute`` listener to ``sqlalchemy.engine.Engine``.

Transaction-control statements emitted by ``conftest.db_session``'s
``create_savepoint`` fixture (``SAVEPOINT``, ``RELEASE SAVEPOINT``,
``ROLLBACK TO SAVEPOINT``, ``BEGIN``, ``COMMIT``, ``ROLLBACK``) are excluded
by default so counts reflect real SQL statements and match between PostgreSQL
and SQLite.
"""

from __future__ import annotations

import re
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import event
from sqlalchemy.engine import Engine

_TX_CONTROL_RE = re.compile(
    r"^\s*(?:SAVEPOINT|RELEASE\s+SAVEPOINT|ROLLBACK(?:\s+TO\s+SAVEPOINT)?|BEGIN|COMMIT)\b",
    re.IGNORECASE,
)


def _normalize_sql(statement: str) -> str:
    return " ".join(statement.split())


@dataclass(frozen=True)
class CapturedQuery:
    """One SQL statement recorded by :class:`QueryCounter`."""

    statement: str
    parameters: Any
    thread_id: int
    thread_name: str
    executemany: bool = False

    @property
    def compact_sql(self) -> str:
        return _normalize_sql(self.statement)


@dataclass
class QueryCounter:
    """Accumulates SQL statements executed inside a :func:`count_queries` block."""

    origin_thread_id: int = field(default_factory=threading.get_ident)
    queries: list[CapturedQuery] = field(default_factory=list)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def record(self, query: CapturedQuery) -> None:
        with self._lock:
            self.queries.append(query)

    @property
    def count(self) -> int:
        with self._lock:
            return len(self.queries)

    @property
    def statements(self) -> list[str]:
        with self._lock:
            return [q.compact_sql for q in self.queries]

    @property
    def worker_thread_queries(self) -> list[CapturedQuery]:
        with self._lock:
            return [q for q in self.queries if q.thread_id != self.origin_thread_id]

    def format_statements(self, max_len: int = 240) -> str:
        with self._lock:
            snapshot = list(self.queries)
        if not snapshot:
            return "  (no SQL statements executed)"
        lines: list[str] = []
        for idx, query in enumerate(snapshot, start=1):
            sql = query.compact_sql
            if len(sql) > max_len:
                sql = sql[: max_len - 3] + "..."
            suffix = f"  [worker:{query.thread_name}]" if query.thread_id != self.origin_thread_id else ""
            lines.append(f"  {idx:>2}. {sql}{suffix}")
        return "\n".join(lines)


class QueryBudgetExceededError(AssertionError):
    """Raised when executed SQL statements exceed the configured budget."""

    def __init__(self, *, label: str, max_queries: int, counter: QueryCounter) -> None:
        self.label = label
        self.max_queries = max_queries
        self.counter = counter
        actual = counter.count
        over = actual - max_queries
        target = f" for {label}" if label else ""
        message = (
            f"SQL query budget exceeded{target}: executed {actual} statement(s), "
            f"budget is {max_queries} (over by {over}):\n"
            f"{counter.format_statements()}"
        )
        super().__init__(message)


@contextmanager
def count_queries(
    *,
    engine: Engine | type[Engine] = Engine,
    include_transaction_control: bool = False,
) -> Iterator[QueryCounter]:
    """Count every SQL statement executed while the context manager is active.

    By default listens on the ``sqlalchemy.engine.Engine`` class so queries
    on the test session engine, ``SessionLocal()``, and worker threads
    (``asyncio.to_thread``) are all captured.
    """
    counter = QueryCounter()

    def _before_cursor_execute(
        conn: Any,
        cursor: Any,
        statement: str,
        parameters: Any,
        context: Any,
        executemany: bool,
    ) -> None:
        if not include_transaction_control and _TX_CONTROL_RE.match(statement):
            return
        thread = threading.current_thread()
        counter.record(
            CapturedQuery(
                statement=statement,
                parameters=parameters,
                thread_id=thread.ident or 0,
                thread_name=thread.name,
                executemany=executemany,
            )
        )

    event.listen(engine, "before_cursor_execute", _before_cursor_execute)
    try:
        yield counter
    finally:
        event.remove(engine, "before_cursor_execute", _before_cursor_execute)


@contextmanager
def assert_max_queries(
    max_queries: int,
    *,
    label: str = "",
    engine: Engine | type[Engine] = Engine,
    include_transaction_control: bool = False,
) -> Iterator[QueryCounter]:
    """Assert that a block executes at most ``max_queries`` SQL statements."""
    with count_queries(engine=engine, include_transaction_control=include_transaction_control) as counter:
        yield counter
    if counter.count > max_queries:
        raise QueryBudgetExceededError(label=label, max_queries=max_queries, counter=counter)
