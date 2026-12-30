"""Tests for the daily generated-files writer task (#2145).

Covers:
- All 3 endpoints succeeding -> returns True and logs success.
- HTTP 401/500 responses -> returns False, logs per-endpoint HTTP status, does NOT log success.
- Raised exceptions (e.g. ConnectError, ReadTimeout) -> returns False, logs per-endpoint exception type.
- Partial failures (mix of 200, 500, and exception) -> returns False, logs only failing endpoints.
- Bounded retry in schedule_daily_writes(): retries within minutes (exponential backoff)
  instead of waiting until the next ritual-day cutoff, resets after recovery, and falls back
  to the daily cutoff after exhausting RETRY_MAX_ATTEMPTS.
"""

import asyncio
import os
import sys
import unittest
from datetime import date, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch
from zoneinfo import ZoneInfo

import httpx

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from tasks import joidy_daily_writer


def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def _client_mock(post_side_effect):
    client = MagicMock()
    client.__aenter__ = AsyncMock(return_value=client)
    client.__aexit__ = AsyncMock(return_value=None)
    client.post = AsyncMock(side_effect=post_side_effect)
    return client


def _resp(status_code: int) -> httpx.Response:
    return httpx.Response(status_code)


class WriteGeneratedFilesTest(unittest.TestCase):
    def test_all_endpoints_succeed_returns_true_and_logs_updated(self):
        client = _client_mock([_resp(200), _resp(200), _resp(200)])
        with (
            patch.object(joidy_daily_writer.httpx, "AsyncClient", return_value=client),
            patch.object(joidy_daily_writer, "_get_auth_token", new=AsyncMock(return_value="tok")),
            self.assertLogs("tasks.joidy_daily_writer", level="INFO") as logs,
        ):
            ok = _run(joidy_daily_writer.write_generated_files())

        self.assertTrue(ok)
        self.assertEqual(client.post.await_count, 3)
        self.assertTrue(any("generated vault files updated" in msg for msg in logs.output))

    def test_http_401_and_500_logged_per_endpoint_and_returns_false(self):
        client = _client_mock([_resp(401), _resp(500), _resp(503)])
        with (
            patch.object(joidy_daily_writer.httpx, "AsyncClient", return_value=client),
            patch.object(joidy_daily_writer, "_get_auth_token", new=AsyncMock(return_value="tok")),
            self.assertLogs("tasks.joidy_daily_writer", level="INFO") as logs,
        ):
            ok = _run(joidy_daily_writer.write_generated_files())

        self.assertFalse(ok)
        self.assertFalse(any("generated vault files updated" in msg for msg in logs.output))
        self.assertTrue(any("/vault/write-daily" in msg and "401" in msg for msg in logs.output))
        self.assertTrue(any("/vault/write-objectives" in msg and "500" in msg for msg in logs.output))
        self.assertTrue(any("/vault/write-skills" in msg and "503" in msg for msg in logs.output))
        self.assertTrue(any("3/3 vault write endpoints failed" in msg for msg in logs.output))

    def test_exceptions_logged_with_endpoint_and_exception_type(self):
        client = _client_mock(
            [
                httpx.ConnectError("refused"),
                httpx.ReadTimeout("timed out"),
                _resp(200),
            ]
        )
        with (
            patch.object(joidy_daily_writer.httpx, "AsyncClient", return_value=client),
            patch.object(joidy_daily_writer, "_get_auth_token", new=AsyncMock(return_value="tok")),
            self.assertLogs("tasks.joidy_daily_writer", level="INFO") as logs,
        ):
            ok = _run(joidy_daily_writer.write_generated_files())

        self.assertFalse(ok)
        self.assertFalse(any("generated vault files updated" in msg for msg in logs.output))
        self.assertTrue(any("/vault/write-daily" in msg and "ConnectError" in msg for msg in logs.output))
        self.assertTrue(any("/vault/write-objectives" in msg and "ReadTimeout" in msg for msg in logs.output))
        self.assertFalse(any("/vault/write-skills" in msg for msg in logs.output))
        self.assertTrue(any("2/3 vault write endpoints failed" in msg for msg in logs.output))

    def test_unexpected_exception_before_gather_returns_false(self):
        client = _client_mock([])
        with (
            patch.object(joidy_daily_writer.httpx, "AsyncClient", return_value=client),
            patch.object(
                joidy_daily_writer,
                "_get_auth_token",
                new=AsyncMock(side_effect=RuntimeError("auth boom")),
            ),
            self.assertLogs("tasks.joidy_daily_writer", level="ERROR") as logs,
        ):
            ok = _run(joidy_daily_writer.write_generated_files())

        self.assertFalse(ok)
        self.assertTrue(any("RuntimeError" in msg for msg in logs.output))


class ScheduleDailyWritesRetryTest(unittest.TestCase):
    def test_retries_within_minutes_then_returns_to_cutoff_after_recovery(self):
        sleeps: list[float] = []
        outcomes = iter([False, False, True])

        async def fake_write():
            return next(outcomes)

        async def fake_sleep(delay: float) -> None:
            sleeps.append(delay)
            if len(sleeps) >= 3:
                raise asyncio.CancelledError()

        with (
            patch.object(joidy_daily_writer, "write_generated_files", side_effect=fake_write),
            patch.object(joidy_daily_writer, "_seconds_until_next_cutoff", return_value=43200.0),
            patch.object(joidy_daily_writer.asyncio, "sleep", side_effect=fake_sleep),
            self.assertLogs("tasks.joidy_daily_writer", level="INFO") as logs,
        ):
            with self.assertRaises(asyncio.CancelledError):
                _run(joidy_daily_writer.schedule_daily_writes())

        # Retry 1: 60s, Retry 2: 120s, then success -> next cutoff (43200s).
        self.assertEqual(sleeps, [60.0, 120.0, 43200.0])
        self.assertTrue(any("retry 1/3" in msg for msg in logs.output))
        self.assertTrue(any("retry 2/3" in msg for msg in logs.output))

    def test_exhausted_retries_fall_back_to_cutoff(self):
        sleeps: list[float] = []

        async def fake_sleep(delay: float) -> None:
            sleeps.append(delay)
            if len(sleeps) >= 4:
                raise asyncio.CancelledError()

        with (
            patch.object(joidy_daily_writer, "write_generated_files", new=AsyncMock(return_value=False)),
            patch.object(joidy_daily_writer, "_seconds_until_next_cutoff", return_value=43200.0),
            patch.object(joidy_daily_writer.asyncio, "sleep", side_effect=fake_sleep),
            self.assertLogs("tasks.joidy_daily_writer", level="WARNING") as logs,
        ):
            with self.assertRaises(asyncio.CancelledError):
                _run(joidy_daily_writer.schedule_daily_writes())

        # Initial failure + 3 retries (60s, 120s, 240s), then exhausted -> cutoff (43200s).
        self.assertEqual(sleeps, [60.0, 120.0, 240.0, 43200.0])
        self.assertTrue(any("Exhausted 3 retries" in msg for msg in logs.output))

    def test_retry_landing_on_cutoff_resets_retry_budget_for_new_day(self):
        sleeps: list[float] = []
        cutoffs = iter([25.0, 86400.0, 86400.0])

        async def fake_sleep(delay: float) -> None:
            sleeps.append(delay)
            if len(sleeps) >= 3:
                raise asyncio.CancelledError()

        with (
            patch.object(joidy_daily_writer, "write_generated_files", new=AsyncMock(return_value=False)),
            patch.object(joidy_daily_writer, "_seconds_until_next_cutoff", side_effect=lambda: next(cutoffs)),
            patch.object(joidy_daily_writer.asyncio, "sleep", side_effect=fake_sleep),
        ):
            with self.assertRaises(asyncio.CancelledError):
                _run(joidy_daily_writer.schedule_daily_writes())

        # First failure is 25s before cutoff -> sleep to cutoff and reset budget,
        # so the new day gets a full retry sequence starting at 60s, then 120s.
        self.assertEqual(sleeps, [25.0, 60.0, 120.0])


class CutoffDstGapTest(unittest.TestCase):
    """DST spring-forward cutoff resolution (#2307)."""

    def test_nonexistent_cutoff_shifts_past_gap(self):
        tz = ZoneInfo("America/New_York")
        # 2025-03-09 02:00 does not exist in New York (clocks jump 02:00→03:00).
        cutoff = joidy_daily_writer._localize_cutoff(date(2025, 3, 9), 2, tz)
        self.assertEqual((cutoff.date(), cutoff.hour, cutoff.minute), (date(2025, 3, 9), 3, 0))
        self.assertEqual(cutoff.utcoffset(), timedelta(hours=-4))

    def test_existing_cutoff_roundtrips_unchanged(self):
        tz = ZoneInfo("America/New_York")
        cutoff = joidy_daily_writer._localize_cutoff(date(2025, 3, 10), 4, tz)
        self.assertEqual((cutoff.date(), cutoff.hour, cutoff.minute), (date(2025, 3, 10), 4, 0))

    def test_seconds_until_cutoff_across_dst_gap(self):
        class FixedNow(datetime):
            @classmethod
            def now(cls, tz=None):
                # 06:30 UTC == 01:30 EST on spring-forward day.
                return cls(2025, 3, 9, 6, 30, tzinfo=tz)

        with (
            patch.object(joidy_daily_writer, "datetime", FixedNow),
            patch.object(joidy_daily_writer.settings, "user_timezone", "America/New_York"),
            patch.object(joidy_daily_writer.settings, "ritual_day_cutoff_hour", 2),
        ):
            delay = joidy_daily_writer._seconds_until_next_cutoff()

        # now = 01:30 EST (06:30 UTC); cutoff resolves to 03:00 EDT (07:00 UTC)
        # — 1800 real seconds, not the pre-gap misinterpretation.
        self.assertEqual(delay, 1800.0)


if __name__ == "__main__":
    unittest.main()
