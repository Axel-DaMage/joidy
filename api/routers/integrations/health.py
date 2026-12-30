"""Aggregated integration connection-health snapshot (#2515).

``GET /integrations/health`` returns the last sweep result persisted by the
periodic probe (``_integration_health_loop`` in ``main.py``): per-provider
``state`` (``connected``/``needs_reauth``/``error``/``not_configured``),
episode ``since`` timestamp and the ``notified`` dedup latch. Cheap by
contract — it serves the persisted row, never fans out to provider APIs;
the sweep itself is what pays the per-provider probe cost.

``POST /integrations/health/check`` runs a sweep on demand (users and the
internal service token) — used by tests, the CLI and any external scheduler
that wants a tighter cadence than the built-in loop.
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


@router.get("", dependencies=[Depends(get_current_user)])
async def integrations_health(db: Session = Depends(get_db)) -> Any:
    """Last connection-health snapshot per integration.

    Lazily runs the first sweep when the API has been up less than one
    interval (no snapshot yet) so early callers never see an empty map.
    """
    snapshot = ihs.get_health_snapshot(db)
    if snapshot is None:
        snapshot = await ihs.run_health_sweep(db)
    return snapshot


@router.post("/check", dependencies=[Depends(get_current_user_or_internal)])
async def integrations_health_check(db: Session = Depends(get_db)) -> Any:
    """Run a connection-health sweep now and return the fresh snapshot."""
    return await ihs.run_health_sweep(db)
