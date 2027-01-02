"""Focus Mode v2 router (#1912, Phase 1).

Sessions are client-keyed and idempotent; distraction events trigger a
best-effort nag (web push) that can never fail the request. The
ruleset endpoints serve the deterministic filter contract — rules are data
for the future Tauri enforcement layer, not traffic the API filters.
"""

import asyncio
import json
import logging
from datetime import datetime
from typing import Any

from database import get_db
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from models.focus import FocusRuleSet, FocusSession
from pydantic import BaseModel, Field, field_validator
from services import focus_service
from services.auth_service import get_current_user
from services.focus_service import FocusError
from services.pagination import add_pagination_headers
from services.sync_service import to_utc_naive
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/focus", tags=["focus"])

MAX_IMPORT_BODY_BYTES = focus_service.MAX_IMPORT_BYTES


class SessionStart(BaseModel):
    client_session_id: str = Field(min_length=1, max_length=64)
    note_id: int | None = None
    # Learning Paths (#2720): optional link to the concept being studied —
    # server-verified at start time (visible to the user, not locked).
    concept_id: int | None = None
    planned_minutes: int = Field(default=25, ge=1, le=24 * 60)


class FocusEventIn(BaseModel):
    type: str = Field(min_length=1, max_length=32)
    occurred_at: datetime | None = None
    metadata: dict[str, Any] | None = None

    @field_validator("metadata")
    @classmethod
    def _bound_metadata(cls, v: dict[str, Any] | None) -> dict[str, Any] | None:
        if v is not None and len(json.dumps(v, default=str)) > focus_service.MAX_EVENT_METADATA_BYTES:
            raise ValueError("metadata exceeds size limit")
        return v


class SessionFinish(BaseModel):
    status: str = Field(min_length=1, max_length=16)
    elapsed_seconds: int = Field(ge=0, le=7 * 24 * 3600)
    pomodoros_done: int | None = Field(default=None, ge=0, le=10_000)


class RuleSetUpdate(BaseModel):
    mode: str = Field(min_length=1, max_length=16)
    rules: list[dict[str, Any]] = Field(default_factory=list, max_length=focus_service.MAX_RULES)
    enabled: bool = True
    name: str = Field(default="Default", max_length=focus_service.MAX_RULESET_NAME_LEN)
    preset: str | None = Field(default=None, max_length=32)


def _serialize_session(s: FocusSession) -> dict:
    return {
        "id": s.id,
        "user_id": s.user_id,
        "note_id": s.note_id,
        "concept_id": s.concept_id,
        "client_session_id": s.client_session_id,
        "started_at": s.started_at.isoformat() if s.started_at else None,
        "ended_at": s.ended_at.isoformat() if s.ended_at else None,
        "planned_minutes": s.planned_minutes,
        "elapsed_seconds": s.elapsed_seconds,
        "pomodoros_done": s.pomodoros_done,
        "status": s.status,
        "distraction_count": s.distraction_count,
        "distraction_events": s.distraction_events or [],
        "created_at": s.created_at.isoformat() if s.created_at else None,
        "updated_at": s.updated_at.isoformat() if s.updated_at else None,
    }


def _serialize_ruleset(r: FocusRuleSet) -> dict:
    return {
        "id": r.id,
        "user_id": r.user_id,
        "mode": r.mode,
        "rules": r.rules or [],
        "enabled": r.enabled,
        "name": r.name,
        "preset": r.preset,
        "updated_at": r.updated_at.isoformat() if r.updated_at else None,
    }


@router.post("/sessions")
def start_session(
    data: SessionStart,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Any:
    """Start (or idempotently re-fetch) a focus session."""
    try:
        session, _created = focus_service.start_session(
            db, user_id, data.client_session_id, data.note_id, data.planned_minutes, data.concept_id
        )
    except FocusError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return _serialize_session(session)


@router.get("/sessions")
def get_sessions(
    response: Response,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    updated_since: datetime | None = Query(None),
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Any:
    """Session history, newest first. Counts ride along as headers (#579).

    ``updated_since`` (ISO-8601, inclusive) turns this into the incremental
    sync pull (#2793): only sessions changed since the cursor, ordered
    oldest→newest by ``updated_at``.
    """
    items, total = focus_service.list_sessions(db, user_id, limit, offset, to_utc_naive(updated_since))
    add_pagination_headers(response, total=total, limit=limit, offset=offset)
    return [_serialize_session(s) for s in items]


@router.post("/sessions/{session_id}/events")
async def record_event(
    session_id: int,
    data: FocusEventIn,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Any:
    """Record a distraction/return/heartbeat event; nag on distractions."""
    try:
        session, is_distraction = await asyncio.to_thread(
            focus_service.record_event, db, user_id, session_id, data.type, data.occurred_at, data.metadata
        )
    except FocusError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    nag_sent = False
    if is_distraction:
        nag_sent = await focus_service.send_distraction_nag(db, user_id, session)
    return {
        "session_id": session.id,
        "distraction_count": session.distraction_count,
        "nag_sent": nag_sent,
    }


@router.post("/sessions/{session_id}/finish")
def finish_session(
    session_id: int,
    data: SessionFinish,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Any:
    """Close a session. Clean completions award ``focus_clean_session`` XP;
    concept-linked completions also award ``concept_study_session`` (#2720)."""
    try:
        session, awards = focus_service.finish_session(
            db, user_id, session_id, data.status, data.elapsed_seconds, data.pomodoros_done
        )
    except FocusError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return {
        **_serialize_session(session),
        "xp_awarded": sum(gami.xp_awarded for _event, gami in awards),
        "xp_events": [event for event, gami in awards if gami.xp_awarded],
        "message": " · ".join(gami.message for _event, gami in awards if gami.message),
    }


@router.get("/stats")
def get_stats(
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Any:
    """Aggregated focus stats: totals, streak, per-day heatmap, best hours."""
    return focus_service.get_stats(db, user_id)


@router.get("/rules")
def get_rules(
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Any:
    """The user's ruleset — created with the open-work default if absent."""
    return _serialize_ruleset(focus_service.get_or_create_ruleset(db, user_id))


@router.put("/rules")
def put_rules(
    data: RuleSetUpdate,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Any:
    """Replace the ruleset after deterministic validation."""
    try:
        ruleset = focus_service.replace_ruleset(
            db,
            user_id,
            mode=data.mode,
            rules=data.rules,
            enabled=data.enabled,
            name=data.name,
            preset=data.preset,
        )
    except FocusError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return _serialize_ruleset(ruleset)


@router.get("/rules/presets")
def get_presets(user_id: int = Depends(get_current_user)) -> Any:
    """Deterministic presets: deep-work, study, open-work."""
    return focus_service.get_presets()


@router.get("/rules/export")
def export_rules(
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Any:
    """Export the ruleset as a portable versioned JSON document."""
    return focus_service.export_ruleset(db, user_id)


@router.post("/rules/import")
async def import_rules(
    request: Request,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Any:
    """Import a ruleset document — bounded body, strict validation."""
    body = await request.body()
    if len(body) > MAX_IMPORT_BODY_BYTES:
        raise HTTPException(status_code=413, detail="Import payload too large")
    try:
        payload = json.loads(body)
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=422, detail="Import payload is not valid JSON") from exc
    try:
        ruleset = await asyncio.to_thread(focus_service.import_ruleset, db, user_id, payload)
    except FocusError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return _serialize_ruleset(ruleset)
