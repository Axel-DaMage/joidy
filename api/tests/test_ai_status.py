"""Runtime AI availability gate (#1697).

When no provider is usable the whole AI module must deactivate — routers
answer ``disabled``, no embedding tasks spawn — and re-enable automatically
once a provider becomes available again (cached probe, no restart).
"""

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from services.ai_status import ai_module_available, ai_service_health, reset_ai_health_cache
from services.embedding_service import trigger_embedding


@pytest.fixture(autouse=True)
def _ai_service_available():
    """Override the conftest stub: these tests drive the raw probe themselves."""
    yield


@pytest.fixture(autouse=True)
def _clean_cache():
    reset_ai_health_cache()
    yield
    reset_ai_health_cache()


def _health_client(body: dict, status: int = 200):
    """Mock ``services.ai_status.http_client`` whose GET returns ``body``."""
    resp = MagicMock()
    resp.status_code = status
    resp.json.return_value = body
    inst = MagicMock()
    inst.get = AsyncMock(return_value=resp)
    inst.__aenter__ = AsyncMock(return_value=inst)
    inst.__aexit__ = AsyncMock(return_value=None)
    return inst


def test_module_disabled_by_env_flag(monkeypatch):
    monkeypatch.setattr("config.settings.ai_service_enabled", False)
    assert asyncio.run(ai_module_available()) is False


def test_module_disabled_when_provider_unavailable(monkeypatch):
    monkeypatch.setattr("config.settings.ai_service_enabled", True)
    client = _health_client({"ai_enabled": False, "llm_available": False, "embedding_available": False})
    with patch("services.ai_status.http_client", return_value=client):
        assert asyncio.run(ai_module_available()) is False


def test_module_disabled_when_service_unreachable(monkeypatch):
    monkeypatch.setattr("config.settings.ai_service_enabled", True)
    inst = MagicMock()
    inst.get = AsyncMock(side_effect=Exception("connection refused"))
    inst.__aenter__ = AsyncMock(return_value=inst)
    inst.__aexit__ = AsyncMock(return_value=None)
    with patch("services.ai_status.http_client", return_value=inst):
        assert asyncio.run(ai_module_available()) is False


def test_module_reenables_when_provider_installed(monkeypatch):
    """Installing a key/model flips the gate back on the next probe — no
    restart needed because the cached health body expires after the TTL."""
    monkeypatch.setattr("config.settings.ai_service_enabled", True)
    down = _health_client({"ai_enabled": False, "llm_available": False})
    with patch("services.ai_status.http_client", return_value=down):
        assert asyncio.run(ai_module_available()) is False
    reset_ai_health_cache()
    up = _health_client({"ai_enabled": True, "llm_available": True, "embedding_available": True})
    with patch("services.ai_status.http_client", return_value=up):
        assert asyncio.run(ai_module_available()) is True


def test_health_probe_caches_result(monkeypatch):
    monkeypatch.setattr("config.settings.ai_service_enabled", True)
    client = _health_client({"ai_enabled": True})
    with patch("services.ai_status.http_client", return_value=client) as mock_http:
        assert asyncio.run(ai_service_health()) == {"ai_enabled": True}
        assert asyncio.run(ai_service_health()) == {"ai_enabled": True}
    assert mock_http.call_count == 1


def test_health_probe_coalesces_concurrent_misses(monkeypatch):
    """Concurrent TTL misses share a single /health request (#2276)."""
    client = _health_client({"ai_enabled": True})

    async def slow_get(*args, **kwargs):
        await asyncio.sleep(0.05)  # keep the probe open so callers overlap
        return await client.get(*args, **kwargs)

    inst = MagicMock()
    inst.get = slow_get
    inst.__aenter__ = AsyncMock(return_value=inst)
    inst.__aexit__ = AsyncMock(return_value=None)

    with patch("services.ai_status.http_client", return_value=inst) as mock_http:

        async def _run():
            return await asyncio.gather(*(ai_service_health() for _ in range(4)))

        results = asyncio.run(_run())
    assert mock_http.call_count == 1
    assert all(r == {"ai_enabled": True} for r in results)


def test_trigger_embedding_noop_when_module_disabled(monkeypatch):
    """With no provider the task must exit before touching the DB or the
    ai-service — no session is ever opened, so the pool cannot be starved."""
    monkeypatch.setattr("config.settings.ai_service_enabled", True)
    client = _health_client({"ai_enabled": False, "embedding_available": False})
    with (
        patch("services.ai_status.http_client", return_value=client),
        patch("services.embedding_service.http_client") as embed_http,
        patch("services.embedding_service.SessionLocal") as session_factory,
    ):
        asyncio.run(trigger_embedding(1, "content"))
    embed_http.assert_not_called()
    session_factory.assert_not_called()
