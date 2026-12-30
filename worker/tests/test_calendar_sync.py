"""Tests for the Google Calendar sync trigger task (#1134).

The worker only pulls the API's POST /integrations/google/calendar/sync;
HTTP is mocked. Covers the happy path, token-expiry retry, "not connected"
skip, and network errors not raising (the supervisor loop handles logging).
"""

import asyncio
import os
import sys
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import httpx

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from config import Settings
from tasks import calendar_sync


def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def _client_mock(resp):
    client = MagicMock()
    client.__aenter__ = AsyncMock(return_value=client)
    client.__aexit__ = AsyncMock(return_value=None)
    client.post = AsyncMock(return_value=resp)
    return client


def _json_resp(status_code=200, json_data=None):
    resp = MagicMock()
    resp.status_code = status_code
    resp.json.return_value = json_data or {}
    resp.raise_for_status = MagicMock()
    return resp


class TriggerCalendarSyncTest(unittest.TestCase):
    def test_success(self):
        resp = _json_resp(json_data={"synced_at": "...", "calendars": [{"calendar_id": "primary"}]})
        client = _client_mock(resp)
        with (
            patch.object(calendar_sync.httpx, "AsyncClient", return_value=client),
            patch.object(calendar_sync.joidy_daily_writer, "_get_auth_token", new=AsyncMock(return_value="tok")),
        ):
            self.assertTrue(_run(calendar_sync.trigger_calendar_sync()))
        client.post.assert_awaited_once()
        headers = client.post.call_args.kwargs["headers"]
        self.assertEqual(headers["Authorization"], "Bearer tok")

    def test_401_retries_once_with_fresh_token(self):
        first = _json_resp(status_code=401)
        second = _json_resp(json_data={"calendars": []})
        client = _client_mock(first)
        client.post = AsyncMock(side_effect=[first, second])
        # _get_auth_token returns a new token the second time it is called.
        tokens = iter(["stale", "fresh"])
        with (
            patch.object(calendar_sync.httpx, "AsyncClient", return_value=client),
            patch.object(
                calendar_sync.joidy_daily_writer,
                "_get_auth_token",
                new=AsyncMock(side_effect=lambda _: next(tokens)),
            ),
        ):
            self.assertTrue(_run(calendar_sync.trigger_calendar_sync()))
        self.assertEqual(client.post.await_count, 2)
        headers = client.post.call_args.kwargs["headers"]
        self.assertEqual(headers["Authorization"], "Bearer fresh")

    def test_google_not_connected_returns_false(self):
        client = _client_mock(_json_resp(status_code=401))
        with (
            patch.object(calendar_sync.httpx, "AsyncClient", return_value=client),
            patch.object(calendar_sync.joidy_daily_writer, "_get_auth_token", new=AsyncMock(return_value="tok")),
        ):
            self.assertFalse(_run(calendar_sync.trigger_calendar_sync()))

    def test_network_error_propagates(self):
        client = MagicMock()
        client.__aenter__ = AsyncMock(return_value=client)
        client.__aexit__ = AsyncMock(return_value=None)
        client.post = AsyncMock(side_effect=httpx.ConnectError("boom"))
        with (
            patch.object(calendar_sync.httpx, "AsyncClient", return_value=client),
            patch.object(calendar_sync.joidy_daily_writer, "_get_auth_token", new=AsyncMock(return_value="tok")),
        ):
            with self.assertRaises(httpx.ConnectError):
                _run(calendar_sync.trigger_calendar_sync())


class CalendarSyncRetryTest(unittest.TestCase):
    """Tests for bounded exponential-backoff retry in _run_sync_with_retry (#2048)."""

    def test_retries_transient_network_errors_with_exponential_backoff(self):
        trigger = AsyncMock(
            side_effect=[
                httpx.ConnectError("api restarting"),
                httpx.ReadTimeout("slow api"),
                True,
            ]
        )
        sleep = AsyncMock()
        with (
            patch.object(calendar_sync, "trigger_calendar_sync", new=trigger),
            patch.object(calendar_sync.asyncio, "sleep", new=sleep),
            self.assertLogs("tasks.calendar_sync", level="WARNING") as logs,
        ):
            result = _run(calendar_sync._run_sync_with_retry(max_attempts=3, initial_backoff=2.0))

        self.assertTrue(result)
        self.assertEqual(trigger.await_count, 3)
        self.assertEqual([call.args[0] for call in sleep.await_args_list], [2.0, 4.0])
        self.assertTrue(any("attempt 1/3" in msg for msg in logs.output))
        self.assertTrue(any("attempt 2/3" in msg for msg in logs.output))

    def test_exhausted_retries_returns_false_and_logs_error(self):
        trigger = AsyncMock(side_effect=httpx.ConnectError("still down"))
        sleep = AsyncMock()
        with (
            patch.object(calendar_sync, "trigger_calendar_sync", new=trigger),
            patch.object(calendar_sync.asyncio, "sleep", new=sleep),
            self.assertLogs("tasks.calendar_sync", level="ERROR") as logs,
        ):
            result = _run(calendar_sync._run_sync_with_retry(max_attempts=3, initial_backoff=1.0))

        self.assertFalse(result)
        self.assertEqual(trigger.await_count, 3)
        self.assertEqual([call.args[0] for call in sleep.await_args_list], [1.0, 2.0])
        self.assertTrue(any("failed after 3 attempts" in msg for msg in logs.output))

    def test_retries_5xx_and_429_http_status_errors(self):
        req = httpx.Request("POST", "http://api:8000/integrations/google/calendar/sync")
        err_503 = httpx.HTTPStatusError("unavailable", request=req, response=httpx.Response(503, request=req))
        err_429 = httpx.HTTPStatusError("rate limited", request=req, response=httpx.Response(429, request=req))
        trigger = AsyncMock(side_effect=[err_503, err_429, True])
        sleep = AsyncMock()
        with (
            patch.object(calendar_sync, "trigger_calendar_sync", new=trigger),
            patch.object(calendar_sync.asyncio, "sleep", new=sleep),
        ):
            result = _run(calendar_sync._run_sync_with_retry(max_attempts=3, initial_backoff=2.0))

        self.assertTrue(result)
        self.assertEqual(trigger.await_count, 3)
        self.assertEqual([call.args[0] for call in sleep.await_args_list], [2.0, 4.0])

    def test_does_not_retry_non_transient_4xx(self):
        req = httpx.Request("POST", "http://api:8000/integrations/google/calendar/sync")
        err_400 = httpx.HTTPStatusError("bad request", request=req, response=httpx.Response(400, request=req))
        trigger = AsyncMock(side_effect=err_400)
        sleep = AsyncMock()
        with (
            patch.object(calendar_sync, "trigger_calendar_sync", new=trigger),
            patch.object(calendar_sync.asyncio, "sleep", new=sleep),
            self.assertLogs("tasks.calendar_sync", level="ERROR") as logs,
        ):
            result = _run(calendar_sync._run_sync_with_retry(max_attempts=3, initial_backoff=2.0))

        self.assertFalse(result)
        self.assertEqual(trigger.await_count, 1)
        sleep.assert_not_awaited()
        self.assertTrue(any("non-retryable" in msg for msg in logs.output))

    def test_does_not_retry_when_google_not_connected(self):
        trigger = AsyncMock(return_value=False)
        sleep = AsyncMock()
        with (
            patch.object(calendar_sync, "trigger_calendar_sync", new=trigger),
            patch.object(calendar_sync.asyncio, "sleep", new=sleep),
        ):
            result = _run(calendar_sync._run_sync_with_retry(max_attempts=3, initial_backoff=2.0))

        self.assertFalse(result)
        self.assertEqual(trigger.await_count, 1)
        sleep.assert_not_awaited()


class CalendarSyncIntervalFloorTest(unittest.TestCase):
    """Settings clamps calendar_sync_interval to the 60s floor (#2307)."""

    def test_zero_and_small_intervals_clamped(self):
        assert Settings(calendar_sync_interval=0).calendar_sync_interval == 60
        assert Settings(calendar_sync_interval=30).calendar_sync_interval == 60
        assert Settings(calendar_sync_interval=900).calendar_sync_interval == 900

    def test_failure_logs_exception_type_not_url(self):
        req = httpx.Request("POST", "http://api:8000/integrations/google/calendar/sync?token_hint=x")
        err = httpx.HTTPStatusError(
            "unavailable",
            request=req,
            response=httpx.Response(503, request=req),
        )
        trigger = AsyncMock(side_effect=err)
        with (
            patch.object(calendar_sync, "trigger_calendar_sync", new=trigger),
            patch.object(calendar_sync.asyncio, "sleep", new=AsyncMock()),
            self.assertLogs("tasks.calendar_sync", level="ERROR") as logs,
        ):
            result = _run(calendar_sync._run_sync_with_retry(max_attempts=2, initial_backoff=1.0))

        self.assertFalse(result)
        self.assertTrue(any("HTTPStatusError" in msg for msg in logs.output))
        # str(exc) would embed the request URL — never logged (#1299, #2307).
        self.assertFalse(any("calendar/sync" in msg for msg in logs.output))


if __name__ == "__main__":
    unittest.main()
