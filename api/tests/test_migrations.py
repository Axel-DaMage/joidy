"""Tests for the Alembic migration serialization logic (#816).

Verifies that ``_run_migrations`` takes a PostgreSQL advisory lock around
``alembic upgrade head`` so concurrent uvicorn workers serialize instead of
racing on cold start. The lock path is exercised via mocking so the test
runs without modifying the live database.
"""

import logging
import sys
import types
import unittest
from unittest import mock

from alembic.util.exc import CommandError

# Stub sqlite_vec before importing app modules (matches conftest pattern).
if "sqlite_vec" not in sys.modules:
    _stub = types.ModuleType("sqlite_vec")
    _stub.load = lambda _conn: None  # type: ignore
    sys.modules["sqlite_vec"] = _stub

from database import (
    _ALEMBIC_ADVISORY_LOCK_KEY,
    _missing_revision_id,
    _run_migrations,
)


class _FakeDialect:
    def __init__(self, name: str):
        self.name = name


class _FakeScalarResult:
    """Minimal stand-in for a SQLAlchemy ``ScalarResult`` (supports ``.all()``)."""

    def __init__(self, values):
        self._values = values

    def all(self):
        return list(self._values)


class _FakeResult:
    """Minimal stand-in for a SQLAlchemy ``Result`` (supports ``.scalars()``)."""

    def __init__(self, values):
        self._values = values

    def scalars(self):
        return _FakeScalarResult(self._values)


class _FakeConnection:
    """Records executed statements in order so tests can assert lock/unlock
    sequencing around the migration call.

    ``version_nums``/``probe_error`` control the ``alembic_version`` probe
    used by the missing-revision diagnosis (#1585): the former simulates a
    DB whose ``alembic_version`` table holds the given rows (alembic can
    store multiple rows in multi-head states, #1598), the latter a probe
    that fails (table missing, DB unreachable)."""

    def __init__(
        self,
        recorder: list,
        version_nums: tuple = (),
        probe_error: Exception | None = None,
    ):
        self._recorder = recorder
        self._version_nums = version_nums
        self._probe_error = probe_error

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, stmt, params=None):
        # Capture the advisory-lock SQL by stringifying the text() clause.
        sql = str(stmt)
        self._recorder.append((sql, params))
        if "alembic_version" in sql:
            if self._probe_error is not None:
                raise self._probe_error
            return _FakeResult(self._version_nums)
        return None

    def commit(self):
        self._recorder.append(("commit", None))

    def rollback(self):
        self._recorder.append(("rollback", None))


class _FakeEngine:
    def __init__(
        self,
        dialect_name: str,
        recorder: list,
        version_nums: tuple = (),
        probe_error: Exception | None = None,
    ):
        self.dialect = _FakeDialect(dialect_name)
        self._recorder = recorder
        self._version_nums = version_nums
        self._probe_error = probe_error
        self.connection = None

    def connect(self):
        self.connection = _FakeConnection(
            self._recorder, self._version_nums, self._probe_error
        )
        return self.connection


class RunMigrationsTest(unittest.TestCase):
    def test_advisory_lock_taken_and_released_on_postgresql(self):
        recorder: list = []
        fake_engine = _FakeEngine("postgresql", recorder)

        with (
            mock.patch("database.engine", fake_engine),
            mock.patch("database.command.upgrade") as upgrade_mock,
        ):
            _run_migrations()

        upgrade_mock.assert_called_once()
        # Expect: lock, commit the lock-acquisition transaction, rollback any
        # migration transaction, unlock, commit the unlock transaction.
        self.assertEqual(len(recorder), 5)
        lock_sql, lock_params = recorder[0]
        lock_commit = recorder[1]
        migration_rollback = recorder[2]
        unlock_sql, unlock_params = recorder[3]
        unlock_commit = recorder[4]
        self.assertIn("pg_advisory_lock", lock_sql)
        self.assertEqual(lock_params, {"key": _ALEMBIC_ADVISORY_LOCK_KEY})
        self.assertEqual(lock_commit, ("commit", None))
        self.assertEqual(migration_rollback, ("rollback", None))
        self.assertIn("pg_advisory_unlock", unlock_sql)
        self.assertEqual(unlock_params, {"key": _ALEMBIC_ADVISORY_LOCK_KEY})
        self.assertEqual(unlock_commit, ("commit", None))
        cfg = upgrade_mock.call_args.args[0]
        self.assertIs(cfg.attributes.get("connection"), fake_engine.connection)

    def test_no_advisory_lock_on_non_postgresql(self):
        recorder: list = []
        fake_engine = _FakeEngine("sqlite", recorder)

        with (
            mock.patch("database.engine", fake_engine),
            mock.patch("database.command.upgrade") as upgrade_mock,
        ):
            _run_migrations()

        upgrade_mock.assert_called_once()
        # No lock/unlock statements should have been issued.
        self.assertEqual(recorder, [])

    def test_upgrade_skips_alembic_logging_config(self):
        # #1719: the API runs ``command.upgrade()`` in-process on every boot,
        # after setup_logging(). alembic/env.py's fileConfig() would replace
        # the root logger's handlers and disable every existing app logger,
        # silencing all request-path logging — including the 500-boundary
        # exception logs. The Config handed to upgrade must opt env.py out of
        # touching logging via attributes["configure_logger"]=False.
        recorder: list = []
        fake_engine = _FakeEngine("sqlite", recorder)

        with (
            mock.patch("database.engine", fake_engine),
            mock.patch("database.command.upgrade") as upgrade_mock,
        ):
            _run_migrations()

        cfg = upgrade_mock.call_args.args[0]
        self.assertIs(cfg.attributes.get("configure_logger"), False)

    def test_advisory_lock_released_even_if_upgrade_raises(self):
        recorder: list = []
        fake_engine = _FakeEngine("postgresql", recorder)

        with (
            mock.patch("database.engine", fake_engine),
            mock.patch(
                "database.command.upgrade",
                side_effect=RuntimeError("boom"),
            ),
            self.assertRaises(RuntimeError),
        ):
            _run_migrations()

        # Lock must still be released and committed even on failure —
        # otherwise a crashed migration would wedge every other worker.
        self.assertEqual(len(recorder), 5)
        self.assertEqual(recorder[2], ("rollback", None))
        self.assertIn("pg_advisory_unlock", recorder[3][0])
        self.assertEqual(recorder[4], ("commit", None))


class MissingRevisionDetectionTest(unittest.TestCase):
    """Coverage for the "DB migrated by a newer Joidy version" crash path —
    ``alembic_version`` names a revision absent from the running code (#1489)."""

    def test_cant_locate_revision_logs_critical_and_reraises(self):
        recorder: list = []
        # The DB's recorded revision IS the missing one → genuine drift:
        # the DB was migrated by a newer Joidy version (#1489).
        fake_engine = _FakeEngine("sqlite", recorder, version_nums=("b4c5d6e7f8a9",))

        with (
            mock.patch("database.engine", fake_engine),
            mock.patch(
                "database.command.upgrade",
                side_effect=CommandError(
                    "Can't locate revision identified by 'b4c5d6e7f8a9'"
                ),
            ),
            self.assertLogs("database", level="CRITICAL") as logs,
            self.assertRaises(CommandError),
        ):
            _run_migrations()

        output = "\n".join(logs.output)
        self.assertIn("b4c5d6e7f8a9", output)
        self.assertIn("NEWER Joidy version", output)
        self.assertIn("OLDER", output)
        self.assertIn("update to a newer Joidy image", output)
        self.assertIn("downgrade", output)

    def test_missing_revision_id_extraction(self):
        cases = [
            (
                CommandError("Can't locate revision identified by 'b4c5d6e7f8a9'"),
                "b4c5d6e7f8a9",
            ),
            (
                CommandError("Can't locate revision identified by '0001_initial'"),
                "0001_initial",
            ),
            # Non-CommandError type carrying the same message (other alembic
            # versions may raise differently) still extracts via message match.
            (
                RuntimeError("Can't locate revision identified by 'deadbeef00'"),
                "deadbeef00",
            ),
            (CommandError("some other alembic failure"), None),
            (RuntimeError("unrelated"), None),
        ]
        for exc, expected in cases:
            with self.subTest(exc=exc):
                self.assertEqual(_missing_revision_id(exc), expected)

    def test_other_exceptions_take_generic_path(self):
        recorder: list = []
        fake_engine = _FakeEngine("sqlite", recorder)

        with (
            mock.patch("database.engine", fake_engine),
            mock.patch(
                "database.command.upgrade",
                side_effect=RuntimeError("boom"),
            ),
            self.assertLogs("database", level="ERROR") as logs,
            self.assertRaises(RuntimeError),
        ):
            _run_migrations()

        output = "\n".join(logs.output)
        self.assertIn("Failed to apply database migrations", output)
        self.assertNotIn("NEWER Joidy version", output)
        # No CRITICAL "ahead of code" record was emitted.
        for record in logs.records:
            self.assertLess(record.levelno, logging.CRITICAL)

    def test_non_matching_command_error_takes_generic_path(self):
        recorder: list = []
        fake_engine = _FakeEngine("sqlite", recorder)

        with (
            mock.patch("database.engine", fake_engine),
            mock.patch(
                "database.command.upgrade",
                side_effect=CommandError("Target database is not up to date."),
            ),
            self.assertLogs("database", level="ERROR") as logs,
            self.assertRaises(CommandError),
        ):
            _run_migrations()

        output = "\n".join(logs.output)
        self.assertIn("Failed to apply database migrations", output)
        self.assertNotIn("NEWER Joidy version", output)

    def test_missing_revision_not_in_db_takes_generic_path(self):
        # Broken migration chain (#1585): a migration file in the code
        # references a deleted down_revision, so alembic fails while loading
        # the revision map — before ever reading the DB. The DB's recorded
        # version differs from the missing revision, so the "DB is newer"
        # verdict would misdiagnose: must fall back to the generic path.
        recorder: list = []
        fake_engine = _FakeEngine("sqlite", recorder, version_nums=("a1b2c3d4e5f6",))

        with (
            mock.patch("database.engine", fake_engine),
            mock.patch(
                "database.command.upgrade",
                side_effect=CommandError(
                    "Can't locate revision identified by 'deleted_down_rev'"
                ),
            ),
            self.assertLogs("database", level="ERROR") as logs,
            self.assertRaises(CommandError),
        ):
            _run_migrations()

        output = "\n".join(logs.output)
        self.assertIn("Failed to apply database migrations", output)
        self.assertNotIn("NEWER Joidy version", output)
        # No CRITICAL "ahead of code" record was emitted.
        for record in logs.records:
            self.assertLess(record.levelno, logging.CRITICAL)

    def test_missing_revision_empty_version_table_takes_generic_path(self):
        # The probe runs but alembic_version has no row (e.g. fresh DB whose
        # first migration failed mid-flight): no match → generic path (#1585).
        recorder: list = []
        fake_engine = _FakeEngine("sqlite", recorder)

        with (
            mock.patch("database.engine", fake_engine),
            mock.patch(
                "database.command.upgrade",
                side_effect=CommandError(
                    "Can't locate revision identified by 'b4c5d6e7f8a9'"
                ),
            ),
            self.assertLogs("database", level="ERROR") as logs,
            self.assertRaises(CommandError),
        ):
            _run_migrations()

        output = "\n".join(logs.output)
        self.assertIn("Failed to apply database migrations", output)
        self.assertNotIn("NEWER Joidy version", output)

    def test_missing_revision_probe_failure_takes_generic_path(self):
        # If the alembic_version probe itself fails (table missing, DB
        # unreachable), the handler must not crash and must fall back to the
        # generic path — the probe can never mask the original error (#1585).
        recorder: list = []
        fake_engine = _FakeEngine(
            "sqlite",
            recorder,
            probe_error=RuntimeError('relation "alembic_version" does not exist'),
        )

        with (
            mock.patch("database.engine", fake_engine),
            mock.patch(
                "database.command.upgrade",
                side_effect=CommandError(
                    "Can't locate revision identified by 'b4c5d6e7f8a9'"
                ),
            ),
            self.assertLogs("database", level="ERROR") as logs,
            self.assertRaises(CommandError),
        ):
            _run_migrations()

        output = "\n".join(logs.output)
        self.assertIn("Failed to apply database migrations", output)
        self.assertNotIn("NEWER Joidy version", output)
        for record in logs.records:
            self.assertLess(record.levelno, logging.CRITICAL)

    def test_multi_row_version_table_match_in_later_row_logs_critical(self):
        # Multi-row alembic_version (multi-head/branch state, #1598): the
        # missing revision may be recorded in ANY row, not just the first.
        # Membership-testing the full set must still detect genuine drift.
        recorder: list = []
        fake_engine = _FakeEngine(
            "sqlite",
            recorder,
            version_nums=("a1b2c3d4e5f6", "b4c5d6e7f8a9"),
        )

        with (
            mock.patch("database.engine", fake_engine),
            mock.patch(
                "database.command.upgrade",
                side_effect=CommandError(
                    "Can't locate revision identified by 'b4c5d6e7f8a9'"
                ),
            ),
            self.assertLogs("database", level="CRITICAL") as logs,
            self.assertRaises(CommandError),
        ):
            _run_migrations()

        output = "\n".join(logs.output)
        self.assertIn("b4c5d6e7f8a9", output)
        self.assertIn("NEWER Joidy version", output)
        self.assertIn("update to a newer Joidy image", output)

    def test_multi_row_version_table_no_match_takes_generic_path(self):
        # Multi-row alembic_version where NO row matches the missing
        # revision (broken chain, #1585): the "DB is newer" verdict would
        # still misdiagnose — must fall back to the generic path (#1598).
        recorder: list = []
        fake_engine = _FakeEngine(
            "sqlite",
            recorder,
            version_nums=("a1b2c3d4e5f6", "f0e1d2c3b4a5"),
        )

        with (
            mock.patch("database.engine", fake_engine),
            mock.patch(
                "database.command.upgrade",
                side_effect=CommandError(
                    "Can't locate revision identified by 'deleted_down_rev'"
                ),
            ),
            self.assertLogs("database", level="ERROR") as logs,
            self.assertRaises(CommandError),
        ):
            _run_migrations()

        output = "\n".join(logs.output)
        self.assertIn("Failed to apply database migrations", output)
        self.assertNotIn("NEWER Joidy version", output)
        for record in logs.records:
            self.assertLess(record.levelno, logging.CRITICAL)


if __name__ == "__main__":
    unittest.main()
