"""Proactive integration connection-health sweep (#2515).

Integration disconnects were invisible until a feature call failed — a
revoked Google grant silently stalled calendar writes, a dead GitHub token
only surfaced as a 428 on the next dashboard load. This service probes each
configured integration on a periodic sweep (``_integration_health_loop`` in
``main.py``), diffs the result against a persisted snapshot
(``system_config["integration_health"]``) and pushes a WebSocket
``integration_health`` event on connected → degraded transitions so the
frontend can notify the user *before* something breaks.

Per-provider states:

- ``connected``      — the integration can produce a usable credential.
- ``needs_reauth``   — a *confirmed* dead grant (Google ``invalid_grant``
                       latch, GitHub 401/428). Actionable: reconnect.
- ``error``          — configured but the probe failed without a provider
                       verdict (transient outage, undiagnosable refresh
                       failure). Degraded, but only notified after
                       ``ERROR_NOTIFY_STRIKES`` consecutive failures so a
                       network flap cannot toast.
- ``not_configured`` — no grant/credentials stored. Never notified: an
                       intentional disconnect deletes the token row and
                       must look exactly like "never set up" (#2237
                       semantics — no nagging about unconfigured
                       integrations).

Dedup: one broadcast per integration per degradation episode. The
``notified`` latch in the snapshot persists across restarts and re-arms
only when the provider returns to ``connected``/``not_configured`` — a
fresh expiry after a reconnect is a new episode and notifies again.

Sweep concurrency (#2612): all callers serialize on ``_SWEEP_LOCK`` so the
lifespan loop's startup pass, a lazy GET and a manual ``POST /check`` can
never diff the same snapshot in parallel — two overlapping sweeps would
each broadcast the same transition with a different ``since`` timestamp,
defeating the frontend's ``state|since`` dedup and double-toasting. The
lock also makes the on-demand throttle atomic: a caller queued behind a
finished sweep sees the fresh ``checked_at`` and is served the stored
snapshot instead of re-probing providers.
"""

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

from config import settings
from database import SessionLocal
from repositories import ConfigRepository
from services import email_account_service as eas
from services import github_service as ghs
from services import google_token_service as gts
from services import integration_token_service as its
from services import spotify_service as sps
from services import strava_service as stv
from services.http_client import http_client
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

STATE_CONNECTED = "connected"
STATE_NEEDS_REAUTH = "needs_reauth"
STATE_ERROR = "error"
STATE_NOT_CONFIGURED = "not_configured"

DEGRADED_STATES = frozenset({STATE_NEEDS_REAUTH, STATE_ERROR})

# ``error`` has no provider verdict — it may be a transient outage, so it
# must persist for this many consecutive sweeps before notifying. A
# confirmed dead grant (``needs_reauth``) notifies on first observation.
ERROR_NOTIFY_STRIKES = 2

SNAPSHOT_KEY = "integration_health"

# Serializes every sweep (#2612) — see the module docstring. Module-level
# like the other asyncio locks in this codebase (integration_token_service,
# routers/integrations/github.py); uncontended acquires never bind a loop.
_SWEEP_LOCK = asyncio.Lock()

_GITHUB_HEADERS = {
    "Accept": "application/vnd.github+json",
    "X-GitHub-Api-Version": "2022-11-28",
    "User-Agent": "Joidy-App",
}


# ---------------------------------------------------------------------------
# Per-provider probes
# ---------------------------------------------------------------------------


# The health snapshot is a deployment-level signal (#2594): it reports the
# bootstrap user's integrations (and the env-based GitHub credential), not a
# per-user breakdown — per-user health is a frontend concern, out of scope.
_HEALTH_USER_ID = 1


async def _probe_github(db: Session) -> str:
    """Probe the stored GitHub credential with the same verdicts as
    ``GET /integrations/github/status`` (token → ``/user``; username-only →
    unauthenticated ``/users/{login}`` lookup)."""
    # User 1's stored grant wins over the env credential — same resolution
    # order as resolve_github_token (#2594).
    token = ghs.resolve_github_token(db, _HEALTH_USER_ID)
    if not (token or settings.github_username):
        return STATE_NOT_CONFIGURED
    headers = dict(_GITHUB_HEADERS)
    if token:
        headers["Authorization"] = f"Bearer {token}"
        path = "/user"
    else:
        path = f"/users/{settings.github_username}"
    try:
        async with http_client(timeout=15.0) as client:
            resp = await client.get(f"{ghs.GITHUB_API}{path}", headers=headers)
            # check_response maps 401 → ReauthRequired (dead token) and
            # enforces the read:org scope check (#766) — same verdicts the
            # /status endpoint surfaces.
            ghs.check_response(resp, token)
        return STATE_CONNECTED
    except ghs.ReauthRequired:
        return STATE_NEEDS_REAUTH
    except Exception:
        logger.warning("[health] GitHub probe failed", exc_info=True)
        return STATE_ERROR


async def _probe_google(db: Session) -> str:
    """Shared Google grant (Calendar/Tasks/Gmail-read/Contacts) — same logic
    as ``GET /integrations/google/status``."""
    if not await asyncio.to_thread(gts.is_connected, db, _HEALTH_USER_ID):
        return STATE_NOT_CONFIGURED
    if await gts.has_valid_connection(db, _HEALTH_USER_ID):
        return STATE_CONNECTED
    if gts.grant_needs_reauth(_HEALTH_USER_ID):
        return STATE_NEEDS_REAUTH
    return STATE_ERROR


async def _probe_gmail(db: Session) -> str:
    """Per-account Gmail grants (#1659): every active account must be able
    to mint an access token. A refresh failure has no provider verdict from
    ``get_account_access_token`` (revoked grant and network blip both return
    None), so it reports ``error`` — the strike rule keeps flaps quiet."""
    accounts = await asyncio.to_thread(eas.list_accounts, db, _HEALTH_USER_ID, provider=eas.PROVIDER_GMAIL)
    active = [a for a in accounts if a.is_active]
    if not active:
        return STATE_NOT_CONFIGURED
    for account in active:
        if await eas.get_account_access_token(db, account) is None:
            return STATE_ERROR
    return STATE_CONNECTED


async def _probe_oauth_integration(db: Session, provider: str, refresher: its.Refresher) -> str:
    """Generic ``integration_tokens`` probe (Spotify/Strava): a failed
    refresh is a dead grant or a provider outage — undiagnosable here, so
    ``error`` rather than ``needs_reauth``."""
    if not await asyncio.to_thread(its.is_connected, db, provider, _HEALTH_USER_ID):
        return STATE_NOT_CONFIGURED
    if await its.get_valid_access_token(db, provider, refresher, _HEALTH_USER_ID):
        return STATE_CONNECTED
    return STATE_ERROR


# Registry is ordered and intentionally sequential-friendly: probes share
# one SQLAlchemy Session, which is not thread-safe, so the sweep must not
# run them concurrently.
_PROBES: dict[str, Callable[[Session], Awaitable[str]]] = {
    "github": _probe_github,
    "google": _probe_google,
    "gmail": _probe_gmail,
    "spotify": lambda db: _probe_oauth_integration(db, its.PROVIDER_SPOTIFY, sps.refresh_tokens),
    "strava": lambda db: _probe_oauth_integration(db, its.PROVIDER_STRAVA, stv.refresh_tokens),
}


# ---------------------------------------------------------------------------
# Snapshot persistence (system_config["integration_health"])
# ---------------------------------------------------------------------------


def _load_snapshot(db: Session) -> dict[str, Any]:
    raw = ConfigRepository(db).get(SNAPSHOT_KEY)
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _save_snapshot(db: Session, snapshot: dict[str, Any]) -> None:
    ConfigRepository(db).set(SNAPSHOT_KEY, json.dumps(snapshot))
    db.commit()


def get_health_snapshot(db: Session) -> dict[str, Any] | None:
    """Return the persisted snapshot, or None when no sweep has run yet."""
    snapshot = _load_snapshot(db)
    return snapshot or None


def _snapshot_is_fresh(snapshot: dict[str, Any], min_interval_seconds: float, now: datetime) -> bool:
    """True when the snapshot's ``checked_at`` heartbeat is younger than
    ``min_interval_seconds`` — a sweep completed recently enough that an
    on-demand caller can be served the stored result instead of re-probing
    provider token endpoints (#2612)."""
    raw = snapshot.get("checked_at")
    if not raw:
        return False
    try:
        checked_at = datetime.fromisoformat(str(raw))
    except ValueError:
        return False
    if checked_at.tzinfo is None:
        checked_at = checked_at.replace(tzinfo=UTC)
    return (now - checked_at).total_seconds() < min_interval_seconds


# ---------------------------------------------------------------------------
# Transition detection
# ---------------------------------------------------------------------------


def _broadcast(payload: dict[str, Any]) -> None:
    # Deferred import like every other service → websocket call site (the
    # router module pulls in auth_service; importing at module level would
    # widen the import graph for no benefit).
    from routers.websocket import broadcast_integration_health

    broadcast_integration_health(payload)


def _advance_entry(prev: dict[str, Any], state: str, now: datetime) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Fold one probe result into the persisted entry.

    Returns ``(entry, event)`` where ``event`` is the WS payload to send —
    ``degraded`` when this transition should notify (once per episode),
    ``recovered`` when a degraded episode ended, ``changed`` for silent
    state changes, or None when nothing moved.
    """
    prev_state = prev.get("state")
    if state == prev_state:
        if state in DEGRADED_STATES:
            prev = {**prev, "strikes": int(prev.get("strikes") or 0) + 1}
            if _should_notify(state, prev["strikes"], bool(prev.get("notified"))):
                return {**prev, "notified": True}, _event("degraded", state, prev)
            return prev, None
        return prev, None

    if state in DEGRADED_STATES:
        # New degradation episode — keep `since`/`notified` only while the
        # episode lasts; a state change *within* degraded (error →
        # needs_reauth) continues the same episode.
        continuing = prev_state in DEGRADED_STATES
        entry: dict[str, Any] = {
            "state": state,
            "since": prev.get("since") if continuing else now.isoformat(),
            "strikes": int(prev.get("strikes") or 0) + 1 if continuing else 1,
            "notified": bool(prev.get("notified")) if continuing else False,
        }
        if _should_notify(state, entry["strikes"], entry["notified"]):
            entry["notified"] = True
            return entry, _event("degraded", state, entry)
        return entry, None

    entry = {"state": state, "since": now.isoformat(), "strikes": 0, "notified": False}
    if prev_state in DEGRADED_STATES:
        # Degraded → healthy/unconfigured: tell the frontend to clear its
        # indicator. `notified` re-arms here — the next expiry is a new
        # episode.
        return entry, _event("recovered", state, entry)
    if prev:
        return entry, _event("changed", state, entry)
    # First observation ever (fresh install / new provider entry).
    return entry, None


def _should_notify(state: str, strikes: int, notified: bool) -> bool:
    if notified:
        return False
    if state == STATE_NEEDS_REAUTH:
        return True
    return strikes >= ERROR_NOTIFY_STRIKES


def _event(kind: str, state: str, entry: dict[str, Any]) -> dict[str, Any]:
    return {"event": kind, "state": state, "since": entry.get("since")}


async def run_health_sweep(
    db: Session | None = None,
    *,
    min_interval_seconds: float = 0.0,
) -> dict[str, Any]:
    """Probe every provider once, diff against the persisted snapshot and
    broadcast transitions. Returns the new snapshot.

    Probes run sequentially: they share the SQLAlchemy Session, which is not
    thread-safe, so ``asyncio.gather`` is off the table. Each probe is a
    cheap storage check plus at most one provider call (token refresh or a
    single GitHub GET), so a full sweep stays well under a second of network
    time at the 5-minute cadence.

    Sweeps serialize on ``_SWEEP_LOCK`` (#2612): the startup race between the
    lifespan loop's first pass and a lazy GET produced duplicate transition
    broadcasts. ``min_interval_seconds`` throttles on-demand callers — when
    the persisted ``checked_at`` heartbeat is younger than the window the
    sweep is skipped and the stored snapshot returned as-is, so a scripted
    ``POST /check`` cannot hammer provider token endpoints. The periodic
    loop leaves it at 0; it owns the cadence and must never be skipped.
    """
    own_session = db is None
    session = db if db is not None else SessionLocal()
    try:
        async with _SWEEP_LOCK:
            # Re-read inside the lock: a caller queued behind a finished
            # sweep must see its snapshot, not the one from queue time.
            now = datetime.now(UTC)
            snapshot = _load_snapshot(session)
            if min_interval_seconds > 0 and _snapshot_is_fresh(snapshot, min_interval_seconds, now):
                return snapshot

            states: dict[str, str] = {}
            for name, probe in _PROBES.items():
                try:
                    states[name] = await probe(session)
                except Exception:  # noqa: BLE001 — a broken probe degrades, never kills the sweep
                    logger.exception("[health] %s probe crashed", name)
                    states[name] = STATE_ERROR

            integrations = snapshot.setdefault("integrations", {})
            events: list[dict[str, Any]] = []
            for name, state in states.items():
                prev = integrations.get(name) or {}
                entry, event = _advance_entry(prev, state, now)
                if entry != prev:
                    integrations[name] = entry
                if event is not None:
                    events.append({"integration": name, **event})

            snapshot["checked_at"] = now.isoformat()
            # checked_at always moves — persist every sweep so the snapshot
            # is a reliable heartbeat for the GET endpoint and the throttle.
            _save_snapshot(session, snapshot)
            for event in events:
                # The wire ``type`` is added by the notify wrapper in
                # routers/websocket.py — don't set it in both places (#2612).
                _broadcast(event)
                logger.info(
                    "[health] %s → %s (%s)",
                    event["integration"],
                    event["state"],
                    event["event"],
                )
            return snapshot
    finally:
        if own_session:
            session.close()
