"""Contract tests for ``services/email_providers`` (#2281, provider layer #1659).

``test_gmail.py`` exercises ``gmail_service``/``email_account_service``
directly, so the ``GmailProvider`` wrapper and the ``NormalizedEmail``
contract had no dedicated coverage — a ``_token`` regression returning ``""``
or a field-mapping drift would escape unnoticed. Upstream HTTP is mocked at
the service-function boundary (``AsyncMock`` on ``gmail_service``); no
network, no DB.
"""

import asyncio
from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest
from services import gmail_service as gms
from services.email_providers import (
    EmailProvider,
    ProviderCapabilityError,
    get_provider,
    supported_providers,
)
from services.email_providers.gmail import GmailProvider


@pytest.fixture
def provider() -> GmailProvider:
    return GmailProvider()


# ── Registry ──────────────────────────────────────────────────────────────────


def test_get_provider_returns_gmail_implementation():
    provider = get_provider("gmail")
    assert isinstance(provider, GmailProvider)
    assert provider.provider == "gmail"


def test_supported_providers_lists_gmail():
    assert supported_providers() == ["gmail"]


def test_get_provider_unknown_name_raises_key_error():
    with pytest.raises(KeyError):
        get_provider("carrier-pigeon")


# ── _token — access token inside the decrypted credentials blob ───────────────


def test_token_returns_access_token(provider):
    assert provider._token({"access_token": "tok-abc"}) == "tok-abc"


def test_token_missing_or_null_returns_empty(provider):
    # A credentials blob without a usable token must yield "" — silently
    # returning None would crash every downstream auth header.
    assert provider._token({}) == ""
    assert provider._token({"access_token": None}) == ""


def test_token_coerces_non_string(provider):
    assert provider._token({"access_token": 12345}) == "12345"


# ── Service delegation — credentials blob → token, kwargs pass-through ────────


def test_list_messages_delegates_with_token_and_args(provider, monkeypatch):
    fake = AsyncMock(return_value={"messages": [{"id": "m1"}]})
    monkeypatch.setattr(gms, "list_messages", fake)

    creds = {"access_token": "tok-xyz", "refresh_token": "rt"}
    out = asyncio.run(
        provider.list_messages(creds, query="is:unread", since="2024-01-01", max_results=10, page_token="pg2")
    )

    assert out == {"messages": [{"id": "m1"}]}
    fake.assert_awaited_once_with("tok-xyz", q="is:unread", since="2024-01-01", max_results=10, page_token="pg2")


def test_list_changes_maps_cursor_to_history_id(provider, monkeypatch):
    """``sync_cursor`` is the Gmail historyId — it must reach get_history as
    ``start_history_id``."""
    fake = AsyncMock(return_value={"history": []})
    monkeypatch.setattr(gms, "get_history", fake)

    asyncio.run(
        provider.list_changes(
            {"access_token": "tok-xyz"},
            cursor="hist-42",
            max_results=25,
            page_token="p2",
            label_id="INBOX",
        )
    )

    fake.assert_awaited_once_with(
        "tok-xyz",
        start_history_id="hist-42",
        page_token="p2",
        max_results=25,
        label_id="INBOX",
    )


def test_get_message_delegates(provider, monkeypatch):
    fake = AsyncMock(return_value={"id": "m9"})
    monkeypatch.setattr(gms, "get_message", fake)

    out = asyncio.run(provider.get_message({"access_token": "tok"}, "m9"))

    assert out == {"id": "m9"}
    fake.assert_awaited_once_with("tok", "m9")


def test_watch_and_stop_watch_delegate(provider, monkeypatch):
    watch = AsyncMock(return_value={"historyId": "h1", "expiration": "999"})
    stop = AsyncMock(return_value={})
    monkeypatch.setattr(gms, "request_watch", watch)
    monkeypatch.setattr(gms, "request_stop_watch", stop)

    state = asyncio.run(provider.watch({"access_token": "tok"}, label_ids=["INBOX"]))
    asyncio.run(provider.stop_watch({"access_token": "tok"}))

    assert state == {"historyId": "h1", "expiration": "999"}
    watch.assert_awaited_once_with("tok", label_ids=["INBOX"])
    stop.assert_awaited_once_with("tok")


# ── normalize() — NormalizedEmail contract ────────────────────────────────────


def test_normalize_maps_provider_fields(provider):
    raw = {
        "id": "msg-1",
        "thread_id": "thr-1",
        "snippet": "hello…",
        "body_text": "full body",
        "internal_date": "2024-03-01T10:20:30Z",
        "headers": {"subject": "Hi", "from": "a@b.com"},
        "label_ids": ["UNREAD", "IMPORTANT", "INBOX"],
    }

    out = provider.normalize(raw)

    assert out["remote_id"] == "msg-1"
    assert out["thread_id"] == "thr-1"
    assert out["subject"] == "Hi"
    assert out["sender"] == "a@b.com"
    assert out["snippet"] == "hello…"
    assert out["body_text"] == "full body"
    assert out["received_at"] == datetime(2024, 3, 1, 10, 20, 30, tzinfo=UTC)
    assert out["unread"] is True
    assert out["important"] is True
    assert out["labels"] == ["UNREAD", "IMPORTANT", "INBOX"]


def test_normalize_empty_raw_yields_safe_defaults(provider):
    out = provider.normalize({})

    assert out["remote_id"] == ""
    assert out["thread_id"] is None
    assert out["subject"] is None
    assert out["sender"] is None
    assert out["received_at"] is None
    assert out["unread"] is False
    assert out["important"] is False
    assert out["labels"] == []


def test_normalize_bad_internal_date_is_none(provider):
    out = provider.normalize({"id": "m1", "internal_date": "not-a-date"})
    assert out["remote_id"] == "m1"
    assert out["received_at"] is None


def test_normalize_coerces_non_string_id(provider):
    assert provider.normalize({"id": 7})["remote_id"] == "7"


def test_normalize_flags_follow_labels(provider):
    out = provider.normalize({"id": "m", "label_ids": ["INBOX"]})
    assert out["unread"] is False
    assert out["important"] is False


# ── Base contract — providers without a changes feed ─────────────────────────


def test_base_list_changes_default_raises_capability_error():
    """A provider that doesn't override ``list_changes`` must surface
    ``ProviderCapabilityError`` so callers fall back to a bounded poll."""

    class _DummyProvider(EmailProvider):
        provider = "dummy"

        async def list_messages(self, credentials, **kwargs):
            return {}

        async def get_message(self, credentials, message_id):
            return {}

        async def watch(self, credentials, **kwargs):
            return {}

        async def stop_watch(self, credentials):
            return {}

        def normalize(self, raw):
            return {}

    with pytest.raises(ProviderCapabilityError, match="does not expose a changes feed"):
        asyncio.run(_DummyProvider().list_changes({}, cursor="c0"))
