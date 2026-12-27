"""Daily Startup shortlist endpoint (#1810, epic #1807).

``GET /ritual/shortlist`` — the deterministic, ranked candidate list the
Startup "choose" step offers: 1 primary + N secondary + unlimited light
tasks, with per-pick reasons and the resolved secondary limit
(``limit_source``: manual | base | adaptive | capacity).

Temporary mount: kept in its own router because ``routers/ritual.py`` is
owned by the parallel daily-session work (#1808). Both routers share the
``/ritual`` prefix with disjoint routes — no conflict; the route can be
folded into ``ritual.py`` at integration if preferred.
"""

from typing import Any

from database import get_db
from fastapi import APIRouter, Depends, Query
from services import shortlist_service
from services.auth_service import get_current_user
from sqlalchemy.orm import Session

router = APIRouter(prefix="/ritual", tags=["ritual"])


@router.get("/shortlist")
def get_shortlist(
    context: str = Query("auto", pattern="^(auto|morning|night)$"),
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Any:
    """Ranked shortlist for the current ritual day.

    ``context`` mirrors the execution queue's override (#1198): ``auto``
    resolves MORNING/NIGHT by local hour. Read-only — no evaluation, no
    vault writes, no AI calls.
    """
    return shortlist_service.build_shortlist(db, user_id=user_id, context=context)
