"""Ritual-day cutoff tests (#1808).

The ritual day rolls over at the configurable local hour
``settings.ritual_day_cutoff_hour`` (default 04:00), not at midnight:
03:59 local still belongs to the previous day, 04:00 starts a new one.
"""

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

import pytest
from config import settings
from services import timezone_utils
from services.timezone_utils import get_ritual_cutoff_hour, get_ritual_day

MADRID = ZoneInfo("Europe/Madrid")


@pytest.fixture(autouse=True)
def _utc_tz(monkeypatch):
    """Pin the user timezone to UTC unless a test overrides it."""
    monkeypatch.setattr(settings, "user_timezone", "UTC")
    monkeypatch.setattr(settings, "ritual_day_cutoff_hour", 4)


class TestRitualDay:
    def test_before_cutoff_is_previous_day(self):
        now = datetime(2026, 3, 10, 3, 59, tzinfo=UTC)
        assert get_ritual_day(now) == date(2026, 3, 9)

    def test_at_cutoff_is_new_day(self):
        now = datetime(2026, 3, 10, 4, 0, tzinfo=UTC)
        assert get_ritual_day(now) == date(2026, 3, 10)

    def test_after_cutoff_is_today(self):
        now = datetime(2026, 3, 10, 12, 0, tzinfo=UTC)
        assert get_ritual_day(now) == date(2026, 3, 10)

    def test_past_midnight_before_cutoff_is_yesterday(self):
        # Working past midnight keeps the session it started in.
        now = datetime(2026, 3, 10, 0, 30, tzinfo=UTC)
        assert get_ritual_day(now) == date(2026, 3, 9)

    def test_just_before_midnight_is_today(self):
        now = datetime(2026, 3, 10, 23, 59, tzinfo=UTC)
        assert get_ritual_day(now) == date(2026, 3, 10)

    def test_cutoff_is_configurable(self, monkeypatch):
        monkeypatch.setattr(settings, "ritual_day_cutoff_hour", 6)
        assert get_ritual_day(datetime(2026, 3, 10, 5, 59, tzinfo=UTC)) == date(2026, 3, 9)
        assert get_ritual_day(datetime(2026, 3, 10, 6, 0, tzinfo=UTC)) == date(2026, 3, 10)

    def test_cutoff_zero_is_plain_midnight(self, monkeypatch):
        monkeypatch.setattr(settings, "ritual_day_cutoff_hour", 0)
        assert get_ritual_day(datetime(2026, 3, 10, 0, 1, tzinfo=UTC)) == date(2026, 3, 10)
        assert get_ritual_day(datetime(2026, 3, 9, 23, 59, tzinfo=UTC)) == date(2026, 3, 9)

    def test_cutoff_param_overrides_settings(self):
        # The explicit parameter wins over the configured value.
        assert get_ritual_day(datetime(2026, 3, 10, 5, 0, tzinfo=UTC), cutoff_hour=6) == date(2026, 3, 9)
        assert get_ritual_day(datetime(2026, 3, 10, 7, 0, tzinfo=UTC), cutoff_hour=6) == date(2026, 3, 10)


class TestRitualDayTimezone:
    def test_local_hour_not_utc_hour(self, monkeypatch):
        """The cutoff applies to the user-local hour, not the UTC hour."""
        monkeypatch.setattr(settings, "user_timezone", "America/Santiago")
        # 02:00 UTC = 23:00 previous day in Santiago (UTC-3, DST).
        now = datetime(2026, 3, 10, 2, 0, tzinfo=UTC)
        assert get_ritual_day(now) == date(2026, 3, 9)

    def test_dst_spring_forward(self, monkeypatch):
        """Local-hour semantics survive a DST spring-forward.

        Europe/Madrid switches CET→CEST on 2026-03-29 at 01:00 UTC
        (02:00 local jumps to 03:00), so 02:30 UTC is already 04:30 CEST —
        past the 04:00 cutoff — while 01:30 UTC is 03:30 CEST, still the
        previous ritual day.
        """
        monkeypatch.setattr(settings, "user_timezone", "Europe/Madrid")
        assert get_ritual_day(datetime(2026, 3, 29, 1, 30, tzinfo=UTC)) == date(2026, 3, 28)
        assert get_ritual_day(datetime(2026, 3, 29, 2, 30, tzinfo=UTC)) == date(2026, 3, 29)

    def test_dst_fall_back(self, monkeypatch):
        """DST fall-back: ambiguous local hours still resolve by local clock.

        Europe/Madrid switches CEST→CET on 2026-10-25 at 01:00 UTC
        (03:00 CEST repeats as 02:00 CET). 02:30 UTC is 03:30 CET —
        before the cutoff → previous day; 03:30 UTC is 04:30 CET → new day.
        """
        monkeypatch.setattr(settings, "user_timezone", "Europe/Madrid")
        assert get_ritual_day(datetime(2026, 10, 25, 2, 30, tzinfo=UTC)) == date(2026, 10, 24)
        assert get_ritual_day(datetime(2026, 10, 25, 3, 30, tzinfo=UTC)) == date(2026, 10, 25)


class TestCutoffHourConfig:
    def test_default_is_4(self):
        assert get_ritual_cutoff_hour() == 4

    def test_out_of_range_is_clamped(self, monkeypatch):
        monkeypatch.setattr(settings, "ritual_day_cutoff_hour", 99)
        assert get_ritual_cutoff_hour() == 23
        monkeypatch.setattr(settings, "ritual_day_cutoff_hour", -3)
        assert get_ritual_cutoff_hour() == 0

    def test_malformed_falls_back_to_default(self, monkeypatch):
        monkeypatch.setattr(settings, "ritual_day_cutoff_hour", "not-a-number")
        assert get_ritual_cutoff_hour() == timezone_utils.DEFAULT_RITUAL_CUTOFF_HOUR


class TestCutoffHourPersisted:
    """Cross-worker read of RITUAL_DAY_CUTOFF_HOUR (#1819).

    ``POST /config`` persists the cutoff through ``write_env()`` but only
    updates the in-memory ``settings`` of the uvicorn worker that served the
    request, so ``get_ritual_cutoff_hour()`` reads the persisted ``.env``
    first (same pattern as ``AUTH_PASSWORD``/``SECRET_KEY`` in
    ``auth_service``). Precedence: a persisted value that parses wins and is
    clamped; an absent/empty/malformed persisted value falls back to
    ``settings.ritual_day_cutoff_hour``, and when both are unusable the
    ``DEFAULT_RITUAL_CUTOFF_HOUR`` applies.
    """

    def test_persisted_wins_over_settings(self, persisted_env, monkeypatch):
        persisted_env.write_text("RITUAL_DAY_CUTOFF_HOUR=7\n")
        monkeypatch.setattr(settings, "ritual_day_cutoff_hour", 4)
        assert get_ritual_cutoff_hour() == 7

    def test_persisted_zero_is_a_real_value(self, persisted_env):
        # "0" must not be swallowed as falsy — midnight rollover is a
        # legitimate configured cutoff.
        persisted_env.write_text("RITUAL_DAY_CUTOFF_HOUR=0\n")
        assert get_ritual_cutoff_hour() == 0

    def test_persisted_drives_ritual_day(self, persisted_env):
        """A value written by another worker takes effect without restart."""
        persisted_env.write_text("RITUAL_DAY_CUTOFF_HOUR=6\n")
        assert get_ritual_day(datetime(2026, 3, 10, 5, 59, tzinfo=UTC)) == date(2026, 3, 9)
        assert get_ritual_day(datetime(2026, 3, 10, 6, 0, tzinfo=UTC)) == date(2026, 3, 10)

    def test_persisted_out_of_range_is_clamped(self, persisted_env):
        persisted_env.write_text("RITUAL_DAY_CUTOFF_HOUR=99\n")
        assert get_ritual_cutoff_hour() == 23
        persisted_env.write_text("RITUAL_DAY_CUTOFF_HOUR=-3\n")
        assert get_ritual_cutoff_hour() == 0

    def test_malformed_persisted_falls_back_to_settings(self, persisted_env, monkeypatch):
        persisted_env.write_text("RITUAL_DAY_CUTOFF_HOUR=not-a-number\n")
        monkeypatch.setattr(settings, "ritual_day_cutoff_hour", 6)
        assert get_ritual_cutoff_hour() == 6

    def test_empty_persisted_falls_back_to_settings(self, persisted_env, monkeypatch):
        persisted_env.write_text("RITUAL_DAY_CUTOFF_HOUR=\nOTHER_KEY=1\n")
        monkeypatch.setattr(settings, "ritual_day_cutoff_hour", 9)
        assert get_ritual_cutoff_hour() == 9

    def test_malformed_persisted_and_settings_use_default(self, persisted_env, monkeypatch):
        persisted_env.write_text("RITUAL_DAY_CUTOFF_HOUR=bogus\n")
        monkeypatch.setattr(settings, "ritual_day_cutoff_hour", "junk")
        assert get_ritual_cutoff_hour() == timezone_utils.DEFAULT_RITUAL_CUTOFF_HOUR
