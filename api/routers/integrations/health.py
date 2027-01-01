"""Aggregated integration connection-health snapshot (#2515).

``GET /integrations/health`` returns the last sweep result persisted by the
periodic probe (``_integration_health_loop`` in ``main.py``): per-provider
``state`` (``connected``/``needs_reauth``/``error``/``not_configured``),
episode ``since`` timestamp and the ``notified`` dedup latch. Cheap by
contract — it serves the persisted row, never fans out to provider APIs;
the sweep itself is what pays the per-provider probe cost.

``POST /integrations/health/check`` runs a sweep on demand (users and the
internal service token) — used by tests, the CLI and any external scheduler
that wants a tighter cadence than the built-in loop. It is throttled by
``MANUAL_SWEEP_MIN_INTERVAL_SECONDS`` (#2612): a sweep fans out to provider
token endpoints, so inside the window the persisted snapshot is served
instead of re-probing.
"""

import logging
from typing import Any

from database import get_db
from fastapi import APIRouter, Depends
from services import integration_health_service as ihs
from services.auth_service import get_current_user, get_current_user_or_internal
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/integrations/health", tags=["integrations"])

# Minimum age a persisted snapshot must reach before an on-demand sweep may
# re-run (#2612). POST /check is reachable by any JWT holder and each sweep
# fans out to provider token endpoints (GitHub/Google/Spotify/Strava), so a
# scripted caller could hammer them without this guard.
MANUAL_SWEEP_MIN_INTERVAL_SECONDS = 60.0


@router.get("", dependencies=[Depends(get_current_user)])
async def integrations_health(db: Session = Depends(get_db)) -> Any:
    """Last connection-health snapshot per integration.

    Lazily runs the first sweep when the API has been up less than one
    interval (no snapshot yet) so early callers never see an empty map. The
    sweep lock serializes this against the lifespan loop's startup pass —
    a GET queued behind it is served the just-written snapshot instead of
    re-probing providers (#2612).
    """
    snapshot = ihs.get_health_snapshot(db)
    if snapshot is None:
        snapshot = await ihs.run_health_sweep(db, min_interval_seconds=MANUAL_SWEEP_MIN_INTERVAL_SECONDS)
    return snapshot


@router.post("/check", dependencies=[Depends(get_current_user_or_internal)])
async def integrations_health_check(db: Session = Depends(get_db)) -> Any:
    """Run a connection-health sweep now and return the snapshot.

    Throttled (#2612): when the last sweep finished less than
    ``MANUAL_SWEEP_MIN_INTERVAL_SECONDS`` ago the persisted snapshot is
    returned unchanged instead of re-running provider probes.
    """
    return await ihs.run_health_sweep(db, min_interval_seconds=MANUAL_SWEEP_MIN_INTERVAL_SECONDS)
