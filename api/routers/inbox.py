"""Unified inbox endpoints (#1811).

``GET /inbox`` merges the three inbox sources (``inbox``-tagged notes,
INBOX-state goals, ``.md`` files inside the managed vault inbox folder) into
one list; ``POST /inbox/triage`` applies a triage action to a single item.
The ritual-step UI (#1807, wave 2) consumes this surface — the router lives
at ``/inbox`` so it stays usable outside the ritual flow.

Domain errors raised by ``services.inbox_service`` map onto HTTP codes:
validation → 400, missing item → 404, filesystem/DB conflict → 409.
"""

from typing import Any, Literal

from database import get_db
from fastapi import APIRouter, Depends, HTTPException
from models.goal import GoalContext
from pydantic import BaseModel, field_validator
from services import inbox_service
from services.auth_service import get_current_user_or_internal
from services.inbox_service import (
    InboxConflictError,
    InboxError,
    InboxNotFoundError,
    InboxValidationError,
)
from sqlalchemy.orm import Session

from routers.goals import GOAL_PRIORITY_MAX

router = APIRouter(prefix="/inbox", tags=["inbox"])


class TriageRequest(BaseModel):
    """One triage action on one inbox item.

    ``kind`` selects the item source: ``note``/``goal`` carry ``ref_id`` (the
    note/goal id), ``file`` carries ``rel_path`` (vault-relative, must live
    inside the managed inbox folder). ``target_folder`` is the vault-relative
    destination for file moves (``""``/omitted = vault root).
    """

    kind: Literal["note", "goal", "file"]
    action: Literal["task_today", "goal", "keep_note", "delete"]
    ref_id: int | None = None
    rel_path: str | None = None
    target_folder: str | None = None
    context: GoalContext = GoalContext.ANY
    priority: int = 0

    @field_validator("priority")
    @classmethod
    def validate_priority(cls, v: int) -> int:
        if not 0 <= v <= GOAL_PRIORITY_MAX:
            raise ValueError(f"Priority must be between 0 and {GOAL_PRIORITY_MAX}")
        return v


def _http_error(exc: InboxError) -> HTTPException:
    if isinstance(exc, InboxNotFoundError):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, InboxConflictError):
        return HTTPException(status_code=409, detail=str(exc))
    if isinstance(exc, InboxValidationError):
        return HTTPException(status_code=400, detail=str(exc))
    return HTTPException(status_code=400, detail=str(exc))


@router.get("")
def get_inbox(db: Session = Depends(get_db), user_id: int = Depends(get_current_user_or_internal)) -> Any:
    """Unified inbox: merged items from all three sources, each with origin(s).

    ``folder`` is the configured managed inbox folder (``vault_inbox_folder``
    setting, default ``0 - Inbox``); ``vault_configured`` tells clients
    whether filesystem items can appear at all — without a vault the folder
    logic is a no-op and DB-only items still show.
    """
    return inbox_service.list_inbox(db, user_id=user_id)


@router.post("/triage")
def triage(
    data: TriageRequest,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user_or_internal),
) -> Any:
    """Apply a triage action to a single inbox item. Untouched items stay."""
    if data.kind in ("note", "goal") and data.ref_id is None:
        raise HTTPException(status_code=400, detail="ref_id is required for note/goal items")
    if data.kind == "file" and not (data.rel_path or "").strip():
        raise HTTPException(status_code=400, detail="rel_path is required for file items")
    try:
        return inbox_service.triage_item(
            db,
            kind=data.kind,
            ref_id=data.ref_id,
            rel_path=data.rel_path,
            action=data.action,
            target_folder=data.target_folder,
            context=data.context,
            priority=data.priority,
            user_id=user_id,
        )
    except InboxError as exc:
        raise _http_error(exc) from exc
