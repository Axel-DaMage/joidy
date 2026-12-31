"""Strava integration router — OAuth, server-side tokens, activities, sync, webhook (#44).

Tokens are persisted encrypted in ``integration_tokens`` (provider
``"strava"``) by the OAuth callback — they are never returned to the
browser. Data endpoints resolve the access token server-side with
transparent refresh.

Auth model mirrors the Google router: ``/callback`` and ``/webhook`` must
be reachable without a user JWT (browser redirect / Strava servers), so
they are public and protect themselves — the callback via the signed OAuth
``state``, the webhook via the configured verify token (GET handshake) and
the ``?token=`` callback secret (POST events, #2143). Every other route
declares ``get_current_user`` itself; the router is included bare in
``main.py``.
"""

import asyncio
import hmac
import logging
from typing import Any

import httpx
from config import settings
from database import get_db
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from services import integration_token_service as its
from services import oauth_flow, oauth_state
from services import strava_service as ss
from services.auth_service import get_current_user
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/integrations/strava", tags=["integrations"])

PROVIDER = its.PROVIDER_STRAVA


class StravaAuthUrl(BaseModel):
    url: str


class StravaStatus(BaseModel):
    configured: bool
    connected: bool
    athlete: dict[str, Any] | None = None


class StravaSyncResult(BaseModel):
    fetched: int
    new: int
    xp_awarded: int
    weeks: list[str]
    bonus_weeks: list[str]


def _configured() -> bool:
    return bool(settings.strava_client_id and settings.strava_client_secret and settings.strava_redirect_uri)


async def _strava_token(db: Session, user_id: int) -> str:
    """Resolve the caller's stored Strava access token with transparent refresh."""
    return await oauth_flow.resolve_access_token(
        db,
        get_stored=lambda d: _stored_token(d, user_id),
        not_connected_detail="Strava no está conectado o la sesión expiró — vuelve a conectar la integración",
    )


async def _stored_token(db: Session, user_id: int) -> str | None:
    """Stored Strava access token with transparent refresh."""
    return await its.get_valid_access_token(db, PROVIDER, ss.refresh_tokens, user_id)


def _map_strava_error(exc: httpx.HTTPStatusError) -> HTTPException:
    """Translate upstream Strava failures without leaking tokens/details."""
    status = exc.response.status_code
    if status == 401:
        return HTTPException(
            status_code=401,
            detail="Strava token inválido o expirado — reconecta la integración",
        )
    if status == 429:
        return HTTPException(status_code=429, detail="Strava rate limit excedido — reintenta más tarde")
    if status == 404:
        return HTTPException(status_code=404, detail="Recurso de Strava no encontrado")
    if 400 <= status < 500:
        return HTTPException(status_code=status, detail="Strava API error")
    return HTTPException(status_code=502, detail="Strava API error")


# ---------------------------------------------------------------------------
# OAuth flow
# ---------------------------------------------------------------------------


@router.get("/auth", response_model=StravaAuthUrl)
def get_strava_auth_url(user_id: int = Depends(get_current_user)) -> Any:
    """Return the Strava OAuth consent URL with a signed CSRF ``state`` (#1328)."""
    try:
        # The callback is an unauthenticated browser redirect, so the caller's
        # tenancy travels inside the signed state (#2594).
        state = oauth_state.generate_state("strava", extra=str(user_id))
        url = ss.get_auth_url(state=state)
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"url": url}


@router.get("/callback")
async def strava_oauth_callback(
    code: str = "",
    error: str = "",
    state: str = "",
    db: Session = Depends(get_db),
) -> Any:
    """Handle the OAuth callback from Strava.

    Public route (bare browser redirect — no JWT). Tokens are exchanged and
    persisted encrypted server-side; the response is a self-closing popup
    page, never the tokens themselves (#44).
    """
    # Tenancy travels in the verified state segment (#2594); states minted
    # before this field existed default to the bootstrap user.
    extra = oauth_state.get_state_extra(state, "strava")
    user_id = int(extra) if extra else 1
    return await oauth_flow.run_callback(
        provider="strava",
        provider_label="Strava",
        code=code,
        error=error,
        state=state,
        db=db,
        exchange=ss.exchange_code,
        persist=lambda d, t: _persist_tokens(d, t, user_id),
    )


async def _persist_tokens(db: Session, tokens: dict[str, Any], user_id: int) -> None:
    """Persist the exchanged Strava tokens (encrypted) — the athlete id lands
    in ``account_id``; extracted from the callback for the shared OAuth flow
    (#1530)."""
    athlete = tokens.get("athlete") or {}
    athlete_id = athlete.get("id")
    await asyncio.to_thread(
        its.store_tokens,
        db,
        PROVIDER,
        access_token=tokens.get("access_token", ""),
        refresh_token=tokens.get("refresh_token"),
        expires_in=tokens.get("expires_in") if isinstance(tokens.get("expires_in"), int) else None,
        expires_at=ss.expires_at_from(tokens),
        token_type=tokens.get("token_type", "Bearer"),
        account_id=str(athlete_id) if athlete_id is not None else None,
        user_id=user_id,
    )


# ---------------------------------------------------------------------------
# Status / connection management
# ---------------------------------------------------------------------------


@router.get("/status", response_model=StravaStatus)
async def strava_status(
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Any:
    """Connection status: configured flag, stored tokens, athlete summary."""
    connected = await asyncio.to_thread(its.is_connected, db, PROVIDER, user_id)
    athlete_summary: dict[str, Any] | None = None
    if connected:
        token = await its.get_valid_access_token(db, PROVIDER, ss.refresh_tokens, user_id)
        if token:
            try:
                athlete = await ss.get_athlete(token)
                athlete_summary = {
                    "id": athlete.get("id"),
                    "firstname": athlete.get("firstname"),
                    "lastname": athlete.get("lastname"),
                    "username": athlete.get("username"),
                    "profile": athlete.get("profile"),
                }
            except Exception:  # noqa: BLE001 — status must not fail on upstream errors
                logger.warning("[strava] status: athlete fetch failed", exc_info=True)
    return {"configured": _configured(), "connected": connected, "athlete": athlete_summary}


@router.post("/disconnect")
async def strava_disconnect(
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Any:
    """Disconnect Strava — deauthorizes at Strava (best-effort) and deletes tokens."""
    row = await asyncio.to_thread(its.get_stored_token, db, PROVIDER, user_id)
    if row and row.access_token:
        try:
            await ss.deauthorize(row.access_token)
        except Exception:  # noqa: BLE001 — local disconnect must succeed even if Strava is down
            logger.warning("[strava] deauthorize failed; clearing local tokens anyway", exc_info=True)
    await asyncio.to_thread(its.clear_tokens, db, PROVIDER, user_id)
    return {"status": "disconnected"}


# ---------------------------------------------------------------------------
# Data endpoints
# ---------------------------------------------------------------------------


@router.get("/activities")
async def get_strava_activities(
    per_page: int = Query(default=30, ge=1, le=200),
    page: int = Query(default=1, ge=1),
    before: int | None = Query(default=None),
    after: int | None = Query(default=None),
    sport_type: str | None = Query(default=None, description="Case-insensitive sport filter (e.g. run, ride, swim)"),
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Any:
    """List recent Strava activities.

    Uses the stored token (auto-refreshed server-side).
    """
    token = await _strava_token(db, user_id)
    try:
        activities = await ss.list_activities(token, per_page=per_page, page=page, before=before, after=after)
    except httpx.HTTPStatusError as exc:
        raise _map_strava_error(exc) from exc
    if sport_type:
        activities = [a for a in activities if ss.matches_sport_type(a, sport_type)]
    return activities


@router.get("/activities/{activity_id}")
async def get_strava_activity(
    activity_id: int,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Any:
    """Get a single activity's full detail (map, laps/splits, elevation, …)."""
    token = await _strava_token(db, user_id)
    try:
        return await ss.get_activity(token, activity_id)
    except httpx.HTTPStatusError as exc:
        raise _map_strava_error(exc) from exc


@router.get("/activities/{activity_id}/streams")
async def get_strava_activity_streams(
    activity_id: int,
    keys: str = Query(default=ss.DEFAULT_STREAM_KEYS, description="Comma-separated stream keys"),
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Any:
    """Get time-series streams (time, latlng, altitude, heartrate, …) for the
    activity detail view — map route + elevation chart."""
    token = await _strava_token(db, user_id)
    try:
        return await ss.get_activity_streams(token, activity_id, keys=keys)
    except httpx.HTTPStatusError as exc:
        raise _map_strava_error(exc) from exc


@router.get("/athlete")
async def get_strava_athlete(
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Any:
    """Get the authenticated Strava athlete profile."""
    token = await _strava_token(db, user_id)
    try:
        return await ss.get_athlete(token)
    except httpx.HTTPStatusError as exc:
        raise _map_strava_error(exc) from exc


@router.get("/stats")
async def get_strava_stats(
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Any:
    """Get athlete stats: recent totals, year-to-date and all-time."""
    token = await _strava_token(db, user_id)
    try:
        stored = await asyncio.to_thread(its.get_stored_token, db, PROVIDER, user_id)
        return await ss.get_stats(token, athlete_id=stored.account_id if stored else None)
    except httpx.HTTPStatusError as exc:
        raise _map_strava_error(exc) from exc


@router.get("/routes")
async def get_strava_routes(
    per_page: int = Query(default=30, ge=1, le=200),
    page: int = Query(default=1, ge=1),
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Any:
    """List the athlete's saved routes."""
    token = await _strava_token(db, user_id)
    try:
        return await ss.list_routes(token, per_page=per_page, page=page)
    except httpx.HTTPStatusError as exc:
        raise _map_strava_error(exc) from exc


# ---------------------------------------------------------------------------
# Sync + gamification
# ---------------------------------------------------------------------------


@router.post("/sync", response_model=StravaSyncResult)
async def strava_sync(
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Any:
    """Pull recent activities and award XP idempotently.

    +5 XP per activity (``strava:activity:<id>`` dedup key) plus a weekly
    bonus per ISO week present in the window (``strava:week:<year>-W<ww>``).
    Replays/re-syncs can never double-award.
    """
    token = await _strava_token(db, user_id)
    try:
        result = await ss.sync_recent_activities(db, token)
    except httpx.HTTPStatusError as exc:
        raise _map_strava_error(exc) from exc
    return StravaSyncResult(**result)


# ---------------------------------------------------------------------------
# Webhook (public — verify-token protected, disabled unless configured)
# ---------------------------------------------------------------------------


def _webhook_enabled() -> bool:
    return bool(settings.strava_webhook_verify_token)


def _webhook_token_ok(request: Request) -> bool:
    """Verify the ``?token=`` callback secret on POST deliveries (#2143).

    Strava push events carry no signature — the shared secret rides in the
    registered callback URL (``…/webhook?token=<STRAVA_WEBHOOK_VERIFY_TOKEN>``)
    and Strava echoes it back on every event. Compared in constant time.
    """
    expected = (settings.strava_webhook_verify_token or "").encode()
    supplied = request.query_params.get("token", "").encode()
    return bool(expected) and hmac.compare_digest(supplied, expected)


@router.get("/webhook")
def strava_webhook_verify(request: Request) -> Any:
    """Strava subscription handshake: echo ``hub.challenge`` only when
    ``hub.verify_token`` matches the configured secret (constant-time)."""
    if not _webhook_enabled():
        raise HTTPException(status_code=404, detail="Not found")

    params = request.query_params
    mode = params.get("hub.mode", "")
    verify_token = params.get("hub.verify_token", "")
    challenge = params.get("hub.challenge", "")

    expected = settings.strava_webhook_verify_token or ""
    if mode != "subscribe" or not challenge or not hmac.compare_digest(verify_token, expected):
        raise HTTPException(status_code=403, detail="Webhook verification failed")
    return JSONResponse({"hub.challenge": challenge})


@router.post("/webhook")
async def strava_webhook_event(request: Request, db: Session = Depends(get_db)) -> Any:
    """Receive Strava activity events and award XP idempotently.

    Strava push events carry no signature — protection is the ``?token=``
    shared secret embedded in the registered callback URL (#2143: forged
    events are rejected before any upstream fetch) plus the ``owner_id``
    check against the connected athlete as defense in depth. Always answers
    200 for ignorable events so Strava does not retry deliveries we already
    handled.
    """
    if not _webhook_enabled():
        raise HTTPException(status_code=404, detail="Not found")
    if not _webhook_token_ok(request):
        raise HTTPException(status_code=403, detail="Invalid webhook token")

    try:
        event = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON payload") from None
    if not isinstance(event, dict):
        raise HTTPException(status_code=400, detail="Invalid webhook payload")

    if event.get("object_type") != "activity" or event.get("aspect_type") != "create":
        return {"status": "ignored", "reason": "unsupported_event"}

    object_id = event.get("object_id")
    if object_id is None:
        return {"status": "ignored", "reason": "missing_object_id"}
    try:
        activity_id = int(object_id)
    except (TypeError, ValueError):
        return {"status": "ignored", "reason": "invalid_object_id"}

    # The delivery's ``owner_id`` is the provider-side athlete id — map it
    # to the owning user's grant so each tenant's events use their own token
    # (#2594). When no row matches, a grant existing at all means the event
    # belongs to a foreign athlete (owner_mismatch, #2143); otherwise the
    # integration is simply not connected.
    stored = await asyncio.to_thread(its.get_token_by_account, db, PROVIDER, event.get("owner_id") or "")
    if stored is None:
        from models.integration_token import IntegrationToken

        any_grant = await asyncio.to_thread(
            lambda: db.query(IntegrationToken.id).filter(IntegrationToken.provider == PROVIDER).first()
        )
        if any_grant is not None:
            return {"status": "ignored", "reason": "owner_mismatch"}
        return {"status": "ignored", "reason": "not_connected"}
    if not stored.refresh_token_encrypted:
        return {"status": "ignored", "reason": "not_connected"}
    if not ss.webhook_owner_matches(stored.account_id, event.get("owner_id")):
        return {"status": "ignored", "reason": "owner_mismatch"}

    token = await its.get_valid_access_token(db, PROVIDER, ss.refresh_tokens, stored.user_id)
    if not token:
        return {"status": "ignored", "reason": "not_connected"}

    try:
        activity = await ss.get_activity(token, activity_id)
    except httpx.HTTPStatusError as exc:
        # Gone/private/revoked — retrying won't help; ack so Strava stops.
        if exc.response.status_code in (401, 403, 404):
            return {"status": "ignored", "reason": "activity_unavailable"}
        raise

    result = await asyncio.to_thread(ss.award_single_activity, db, activity)
    return {"status": "ok", **result}
