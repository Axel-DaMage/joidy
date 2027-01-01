"""Tests for the integration connection-health sweep (#2515, #2612).

Covers the transition-detection contract: connected → degraded notifies
once per episode, ``error`` requires two consecutive strikes, recovery
re-arms detection, and ``not_configured`` never notifies — plus the
per-provider probe classification, the snapshot endpoints, sweep
serialization (startup race) and the on-demand throttle.
"""

import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from services import email_account_service as eas
from services import google_token_service as gts
from services import integration_health_service as ihs
from services import integration_token_service as its
from sqlalchemy.orm import Session


@pytest.fixture
def broadcasts(monkeypatch):
    """Capture every WS broadcast the sweep emits.

    The payload seen here is the service-side event — the wire ``type`` is
    added downstream by ``notify_integration_health`` (#2612).
    """
    sent: list[dict] = []
    monkeypatch.setattr("routers.websocket.broadcast_integration_health", sent.append)
    return sent


def _const_probe(state: str):
    async def _probe(db: Session) -> str:
        return state

    return _probe


def _sequence_probe(states: list[str]):
    it = iter(states)

    async def _probe(db: Session) -> str:
        return next(it)

    return _probe


def _use_probes(monkeypatch, probes: dict) -> None:
    monkeypatch.setattr(ihs, "_PROBES", probes)


# ── Sweep + transition detection ────────────────────────────────────────


@pytest.mark.asyncio
async def test_sweep_persists_snapshot(db_session, monkeypatch, broadcasts):
    _use_probes(monkeypatch, {"fake": _const_probe("connected")})

    snap = await ihs.run_health_sweep(db_session)

    assert snap["integrations"]["fake"]["state"] == "connected"
    assert snap["integrations"]["fake"]["notified"] is False
    assert snap["checked_at"]
    # Persisted: a second read sees the same snapshot.
    persisted = ihs.get_health_snapshot(db_session)
    assert persisted["integrations"]["fake"]["state"] == "connected"
    # First observation → no event (nothing transitioned).
    assert broadcasts == []


@pytest.mark.asyncio
async def test_needs_reauth_notifies_once_per_episode(db_session, monkeypatch, broadcasts):
    _use_probes(
        monkeypatch,
        {"github": _sequence_probe(["connected", "needs_reauth", "needs_reauth"])},
    )

    await ihs.run_health_sweep(db_session)
    assert broadcasts == []

    snap = await ihs.run_health_sweep(db_session)
    assert len(broadcasts) == 1
    event = broadcasts[0]
    assert event["integration"] == "github"
    assert event["event"] == "degraded"
    assert event["state"] == "needs_reauth"
    assert snap["integrations"]["github"]["notified"] is True

    # Same episode on the next sweep → deduped, no repeat.
    await ihs.run_health_sweep(db_session)
    assert len(broadcasts) == 1


@pytest.mark.asyncio
async def test_error_requires_two_consecutive_strikes(db_session, monkeypatch, broadcasts):
    """A transient probe failure must not toast on the first observation —
    only a persistent error (2 strikes) notifies."""
    _use_probes(
        monkeypatch,
        {"spotify": _sequence_probe(["connected", "error", "error", "error"])},
    )

    await ihs.run_health_sweep(db_session)
    await ihs.run_health_sweep(db_session)
    assert broadcasts == []  # single strike — still silent

    snap = await ihs.run_health_sweep(db_session)
    assert len(broadcasts) == 1
    assert broadcasts[0]["event"] == "degraded"
    assert broadcasts[0]["state"] == "error"
    assert snap["integrations"]["spotify"]["strikes"] == 2

    await ihs.run_health_sweep(db_session)
    assert len(broadcasts) == 1


@pytest.mark.asyncio
async def test_recovery_rearms_detection(db_session, monkeypatch, broadcasts):
    """Full connect → disconnect → reconnect → disconnect cycle (#2515 AC):
    each new degradation episode notifies exactly once."""
    _use_probes(
        monkeypatch,
        {"google": _sequence_probe(["connected", "needs_reauth", "connected", "needs_reauth"])},
    )

    await ihs.run_health_sweep(db_session)
    await ihs.run_health_sweep(db_session)
    assert [e["event"] for e in broadcasts] == ["degraded"]

    snap = await ihs.run_health_sweep(db_session)
    assert [e["event"] for e in broadcasts] == ["degraded", "recovered"]
    # Re-armed: notified latch cleared on recovery.
    assert snap["integrations"]["google"]["notified"] is False

    snap = await ihs.run_health_sweep(db_session)
    assert [e["event"] for e in broadcasts] == ["degraded", "recovered", "degraded"]
    # The second episode is a fresh `since` timestamp.
    assert snap["integrations"]["google"]["notified"] is True


@pytest.mark.asyncio
async def test_not_configured_never_notifies(db_session, monkeypatch, broadcasts):
    _use_probes(
        monkeypatch,
        {"strava": _sequence_probe(["not_configured", "connected", "not_configured"])},
    )

    await ihs.run_health_sweep(db_session)
    await ihs.run_health_sweep(db_session)
    # not_configured → connected broadcasts a silent "changed" refresh —
    # never a degraded notification.
    assert [e["event"] for e in broadcasts] == ["changed"]

    await ihs.run_health_sweep(db_session)
    # Intentional disconnect (connected → not_configured) is silent too.
    assert [e["event"] for e in broadcasts] == ["changed", "changed"]
    assert broadcasts[-1]["state"] == "not_configured"


@pytest.mark.asyncio
async def test_degraded_episode_survives_api_restart(db_session, monkeypatch, broadcasts):
    """The `notified` latch is persisted in system_config, so a restarted
    API does not re-notify an episode it already broadcast."""
    _use_probes(monkeypatch, {"github": _const_probe("needs_reauth")})

    await ihs.run_health_sweep(db_session)
    assert len(broadcasts) == 1

    # Simulated restart: same DB, no in-memory state (the service holds
    # none anyway — persistence is the point).
    await ihs.run_health_sweep(db_session)
    assert len(broadcasts) == 1


@pytest.mark.asyncio
async def test_probe_exception_degrades_to_error_state(db_session, monkeypatch, broadcasts):
    async def _boom(db: Session) -> str:
        raise RuntimeError("probe exploded")

    _use_probes(monkeypatch, {"fragile": _boom})
    snap = await ihs.run_health_sweep(db_session)
    assert snap["integrations"]["fragile"]["state"] == "error"


# ── Sweep serialization & on-demand throttle (#2612) ───────────────────


@pytest.mark.asyncio
async def test_concurrent_sweeps_do_not_double_broadcast(db_session, monkeypatch, broadcasts):
    """Startup race (#2612): the lifespan loop's first pass and a lazy GET
    sweep used to overlap — both diffed the same empty snapshot and each
    broadcast ``degraded`` with its own ``since``, which the frontend's
    ``state|since`` dedup cannot collapse → duplicate toast. Sweeps now
    serialize on ``_SWEEP_LOCK``, so the second sees the persisted
    ``notified`` latch and stays quiet."""
    entered = asyncio.Event()
    gate = asyncio.Event()

    async def _gated_probe(db: Session) -> str:
        entered.set()
        await gate.wait()
        return "needs_reauth"

    _use_probes(monkeypatch, {"github": _gated_probe})

    sweep1 = asyncio.create_task(ihs.run_health_sweep(db_session))
    await entered.wait()  # sweep1 is mid-probe, holding the sweep lock
    sweep2 = asyncio.create_task(ihs.run_health_sweep(db_session))
    await asyncio.sleep(0)  # let sweep2 reach the lock before releasing
    gate.set()
    snap1, snap2 = await asyncio.gather(sweep1, sweep2)

    # Two sweeps ran, one degradation episode → exactly one broadcast.
    assert [e["event"] for e in broadcasts] == ["degraded"]
    assert snap1["integrations"]["github"]["notified"] is True
    assert snap2["integrations"]["github"]["notified"] is True


@pytest.mark.asyncio
async def test_min_interval_serves_persisted_snapshot(db_session, monkeypatch, broadcasts):
    """On-demand throttle (#2612): a sweep younger than the window is
    served from the persisted snapshot — probes must not re-run."""
    calls: list[str] = []

    async def _counting_probe(db: Session) -> str:
        calls.append("probe")
        return "connected"

    _use_probes(monkeypatch, {"fake": _counting_probe})

    snap1 = await ihs.run_health_sweep(db_session, min_interval_seconds=60.0)
    snap2 = await ihs.run_health_sweep(db_session, min_interval_seconds=60.0)

    assert calls == ["probe"]  # second call throttled — probes ran once
    assert snap2["checked_at"] == snap1["checked_at"]


@pytest.mark.asyncio
async def test_min_interval_expired_snapshot_resweeps(db_session, monkeypatch, broadcasts):
    """Once the persisted heartbeat ages past the window the throttle
    lifts and the next on-demand call sweeps again."""
    calls: list[str] = []

    async def _counting_probe(db: Session) -> str:
        calls.append("probe")
        return "connected"

    _use_probes(monkeypatch, {"fake": _counting_probe})

    snap = await ihs.run_health_sweep(db_session)
    # Age the heartbeat past the throttle window.
    snap["checked_at"] = (datetime.now(UTC) - timedelta(seconds=3600)).isoformat()
    ihs._save_snapshot(db_session, snap)

    snap2 = await ihs.run_health_sweep(db_session, min_interval_seconds=60.0)

    assert calls == ["probe", "probe"]
    assert snap2["checked_at"] != snap["checked_at"]


@pytest.mark.asyncio
async def test_min_interval_default_off_for_periodic_loop(db_session, monkeypatch, broadcasts):
    """The lifespan loop passes no window — every tick must sweep; that is
    what keeps ``checked_at`` a real heartbeat."""
    calls: list[str] = []

    async def _counting_probe(db: Session) -> str:
        calls.append("probe")
        return "connected"

    _use_probes(monkeypatch, {"fake": _counting_probe})

    await ihs.run_health_sweep(db_session)
    await ihs.run_health_sweep(db_session)

    assert calls == ["probe", "probe"]


@pytest.mark.asyncio
async def test_notify_wrapper_owns_the_wire_type(monkeypatch):
    """``type: integration_health`` is set once — by the websocket notify
    wrapper — not duplicated in the service payload (#2612 nit)."""
    sent: list[dict] = []

    async def _capture(message: dict) -> None:
        sent.append(message)

    monkeypatch.setattr("routers.websocket.manager.broadcast", _capture)
    from routers import websocket

    await websocket.notify_integration_health({"event": "degraded", "integration": "github"})

    assert sent[0]["type"] == "integration_health"
    assert sent[0]["integration"] == "github"


# ── Provider probe classification ──────────────────────────────────────


def _gh_response(status: int = 200, json_body=None, headers=None) -> httpx.Response:
    request = httpx.Request("GET", "https://api.github.com/user")
    return httpx.Response(status, json=json_body or {"login": "alice"}, headers=headers or {}, request=request)


def _mock_http_client(get_return):
    mock_client = AsyncMock()
    mock_client.get.return_value = get_return
    cm = AsyncMock()
    cm.__aenter__.return_value = mock_client
    cm.__aexit__.return_value = False
    return cm


@pytest.mark.asyncio
async def test_probe_github_not_configured(db_session, monkeypatch):
    monkeypatch.setattr("config.settings.github_token", "")
    monkeypatch.setattr("config.settings.github_username", "")
    assert await ihs._probe_github(db_session) == ihs.STATE_NOT_CONFIGURED


@pytest.mark.asyncio
async def test_probe_github_connected(db_session, monkeypatch):
    monkeypatch.setattr("config.settings.github_token", "ghp_live")
    cm = _mock_http_client(_gh_response())
    with patch("services.integration_health_service.http_client", return_value=cm):
        assert await ihs._probe_github(db_session) == ihs.STATE_CONNECTED


@pytest.mark.asyncio
async def test_probe_github_dead_token_is_needs_reauth(db_session, monkeypatch):
    """401 from GitHub maps through check_response → ReauthRequired (428)."""
    monkeypatch.setattr("config.settings.github_token", "ghp_dead")
    cm = _mock_http_client(_gh_response(status=401, json_body={"message": "Bad credentials"}))
    with patch("services.integration_health_service.http_client", return_value=cm):
        assert await ihs._probe_github(db_session) == ihs.STATE_NEEDS_REAUTH


@pytest.mark.asyncio
async def test_probe_github_missing_scope_is_needs_reauth(db_session, monkeypatch):
    """A token missing read:org is re-auth actionable, not a transient error."""
    monkeypatch.setattr("config.settings.github_token", "ghp_legacy")
    cm = _mock_http_client(_gh_response(headers={"x-oauth-scopes": "repo"}))
    with patch("services.integration_health_service.http_client", return_value=cm):
        assert await ihs._probe_github(db_session) == ihs.STATE_NEEDS_REAUTH


@pytest.mark.asyncio
async def test_probe_github_upstream_outage_is_error(db_session, monkeypatch):
    monkeypatch.setattr("config.settings.github_token", "ghp_live")
    cm = _mock_http_client(_gh_response(status=502, json_body={}))
    with patch("services.integration_health_service.http_client", return_value=cm):
        assert await ihs._probe_github(db_session) == ihs.STATE_ERROR


@pytest.mark.asyncio
async def test_probe_google_states(db_session, monkeypatch):
    monkeypatch.setattr(gts, "is_connected", lambda db, user_id=1: False)
    assert await ihs._probe_google(db_session) == ihs.STATE_NOT_CONFIGURED

    monkeypatch.setattr(gts, "is_connected", lambda db, user_id=1: True)
    monkeypatch.setattr(gts, "has_valid_connection", AsyncMock(return_value=True))
    assert await ihs._probe_google(db_session) == ihs.STATE_CONNECTED

    monkeypatch.setattr(gts, "has_valid_connection", AsyncMock(return_value=False))
    monkeypatch.setattr(gts, "grant_needs_reauth", lambda user_id=1: True)
    assert await ihs._probe_google(db_session) == ihs.STATE_NEEDS_REAUTH

    monkeypatch.setattr(gts, "grant_needs_reauth", lambda user_id=1: False)
    assert await ihs._probe_google(db_session) == ihs.STATE_ERROR


@pytest.mark.asyncio
async def test_probe_gmail_states(db_session, monkeypatch):
    monkeypatch.setattr(eas, "list_accounts", lambda db, uid, provider=None: [])
    assert await ihs._probe_gmail(db_session) == ihs.STATE_NOT_CONFIGURED

    account = MagicMock(is_active=True)
    monkeypatch.setattr(eas, "list_accounts", lambda db, uid, provider=None: [account])
    monkeypatch.setattr(eas, "get_account_access_token", AsyncMock(return_value="tok"))
    assert await ihs._probe_gmail(db_session) == ihs.STATE_CONNECTED

    monkeypatch.setattr(eas, "get_account_access_token", AsyncMock(return_value=None))
    assert await ihs._probe_gmail(db_session) == ihs.STATE_ERROR


@pytest.mark.asyncio
async def test_probe_oauth_integration_states(db_session, monkeypatch):
    refresher = AsyncMock()
    monkeypatch.setattr(its, "is_connected", lambda db, provider, user_id=1: False)
    assert await ihs._probe_oauth_integration(db_session, its.PROVIDER_SPOTIFY, refresher) == ihs.STATE_NOT_CONFIGURED

    monkeypatch.setattr(its, "is_connected", lambda db, provider, user_id=1: True)
    monkeypatch.setattr(its, "get_valid_access_token", AsyncMock(return_value="tok"))
    assert await ihs._probe_oauth_integration(db_session, its.PROVIDER_SPOTIFY, refresher) == ihs.STATE_CONNECTED

    monkeypatch.setattr(its, "get_valid_access_token", AsyncMock(return_value=None))
    assert await ihs._probe_oauth_integration(db_session, its.PROVIDER_SPOTIFY, refresher) == ihs.STATE_ERROR


# ── Endpoints ───────────────────────────────────────────────────────────


def test_get_health_runs_lazy_sweep_when_empty(client, db_session, monkeypatch, broadcasts):
    _use_probes(monkeypatch, {"fake": _const_probe("connected")})
    resp = client.get("/integrations/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data["integrations"]["fake"]["state"] == "connected"
    assert data["checked_at"]


def test_get_health_returns_persisted_snapshot(client, db_session, monkeypatch, broadcasts):
    _use_probes(monkeypatch, {"fake": _const_probe("connected")})
    # First call sweeps lazily; second call must serve the persisted row.
    client.get("/integrations/health")
    _use_probes(monkeypatch, {"fake": _const_probe("needs_reauth")})
    resp = client.get("/integrations/health")
    # GET never re-probes — it serves the sweep's snapshot (cheap contract).
    assert resp.json()["integrations"]["fake"]["state"] == "connected"


def test_post_health_check_runs_fresh_sweep(client, db_session, monkeypatch, broadcasts):
    _use_probes(monkeypatch, {"fake": _const_probe("needs_reauth")})
    resp = client.post("/integrations/health/check")
    assert resp.status_code == 200
    data = resp.json()
    assert data["integrations"]["fake"]["state"] == "needs_reauth"
    assert data["integrations"]["fake"]["notified"] is True
    assert [e["event"] for e in broadcasts] == ["degraded"]


def test_post_health_check_is_throttled(client, db_session, monkeypatch, broadcasts):
    """A scripted POST /check inside the window must not fan out to
    provider APIs again (#2612) — the second call serves the persisted
    snapshot and ``checked_at`` does not advance."""
    calls: list[str] = []

    async def _counting_probe(db: Session) -> str:
        calls.append("probe")
        return "connected"

    _use_probes(monkeypatch, {"fake": _counting_probe})

    resp1 = client.post("/integrations/health/check")
    resp2 = client.post("/integrations/health/check")

    assert resp1.status_code == 200
    assert resp2.status_code == 200
    assert calls == ["probe"]
    assert resp2.json()["checked_at"] == resp1.json()["checked_at"]


def test_health_endpoints_require_auth(client_no_auth):
    assert client_no_auth.get("/integrations/health").status_code == 401
    assert client_no_auth.post("/integrations/health/check").status_code == 401
