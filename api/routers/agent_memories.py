# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Agent memory management API (#2551).

User-facing CRUD + controls for ``agent_memories``: list, create, edit,
forget (single and bulk), export, per-category toggles and opt-in note
distillation. All rows are scoped by ``user_id`` — a user can never see or
mutate another user's memories, and nothing leaves the instance except the
distill call to the internal ai-service (same trust boundary as /ai/chat).
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Literal

import httpx
from config import settings
from database import get_db
from fastapi import APIRouter, Depends, HTTPException, Query
from models.agent_memory import AgentMemory
from models.note import Note
from pydantic import BaseModel, Field
from services import agent_memory_service as svc
from services.ai_status import ai_module_available
from services.auth_service import get_current_user
from services.http_client import http_client, internal_headers
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/ai/memories", tags=["ai-memories"])

MemoryKindLiteral = Literal["fact", "preference", "commitment", "person"]

# Distillation sends at most this many chars of note content to the
# ai-service extractor — bounded so huge notes cannot burn provider quota.
_DISTILL_MAX_NOTE_CHARS = 20_000


class MemoryCreateIn(BaseModel):
    kind: MemoryKindLiteral
    content: str = Field(min_length=1, max_length=svc.MAX_CONTENT_CHARS)
    expires_at: datetime | None = None


class MemoryUpdateIn(BaseModel):
    kind: MemoryKindLiteral | None = None
    content: str | None = Field(default=None, min_length=1, max_length=svc.MAX_CONTENT_CHARS)
    expires_at: datetime | None = None
    # Explicit flag to clear expiry — ``expires_at=None`` alone is ambiguous
    # between "leave as-is" and "make it permanent".
    clear_expires_at: bool = False


class MemorySettingsIn(BaseModel):
    enabled: bool | None = None
    extraction_enabled: bool | None = None
    categories: dict[str, bool] | None = None


class MemoryDistillIn(BaseModel):
    note_id: int = Field(ge=1)


def _get_or_404(db: Session, user_id: int, memory_id: int) -> AgentMemory:
    memory = svc.get_memory(db, user_id, memory_id)
    if memory is None:
        raise HTTPException(status_code=404, detail="Memory not found")
    return memory


@router.get("")
def list_memories(
    kind: MemoryKindLiteral | None = Query(default=None),
    include_expired: bool = Query(default=False),
    user_id: int = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Any:
    """List the caller's memories (active by default) + control settings."""
    rows = svc.list_memories(db, user_id, kind=kind, include_expired=include_expired)
    return {
        "memories": [svc.serialize(m) for m in rows],
        "settings": svc.get_memory_settings(db, user_id),
    }


@router.get("/export")
def export_memories(
    user_id: int = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Any:
    """Full export — every memory including expired ones, plus settings."""
    rows = svc.list_memories(db, user_id, include_expired=True)
    return {
        "memories": [svc.serialize(m) for m in rows],
        "settings": svc.get_memory_settings(db, user_id),
        "exported_at": datetime.now().isoformat(),
    }


@router.post("", status_code=201)
def create_memory(
    req: MemoryCreateIn,
    user_id: int = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Any:
    """Create a memory manually (source ``manual``). Content is redacted for
    secret shapes before persisting."""
    memory = svc.create_memory(
        db,
        user_id,
        kind=req.kind,
        content=req.content,
        source="manual",
        expires_at=req.expires_at,
    )
    if memory is None:
        raise HTTPException(
            status_code=422,
            detail="Memory is empty after secret redaction or duplicates an existing memory",
        )
    db.commit()
    return svc.serialize(memory)


@router.patch("/{memory_id}")
def update_memory(
    memory_id: int,
    req: MemoryUpdateIn,
    user_id: int = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Any:
    """Edit a memory's content, kind or expiry."""
    memory = _get_or_404(db, user_id, memory_id)
    expires: datetime | None | object = svc._UNSET
    if req.clear_expires_at:
        expires = None
    elif req.expires_at is not None:
        expires = req.expires_at
    svc.update_memory(db, memory, content=req.content, kind=req.kind, expires_at=expires)
    db.commit()
    return svc.serialize(memory)


@router.delete("/{memory_id}")
def delete_memory(
    memory_id: int,
    user_id: int = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Any:
    """Forget a single memory."""
    memory = _get_or_404(db, user_id, memory_id)
    svc.delete_memory(db, memory)
    db.commit()
    return {"status": "deleted", "id": memory_id}


@router.delete("")
def clear_memories(
    kind: MemoryKindLiteral | None = Query(default=None),
    user_id: int = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Any:
    """Forget every memory, optionally only one category."""
    deleted = svc.delete_all_memories(db, user_id, kind=kind)
    db.commit()
    return {"status": "deleted", "deleted": deleted}


@router.put("/settings")
def update_settings(
    req: MemorySettingsIn,
    user_id: int = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Any:
    """Update the master switch, extraction flag and per-category toggles."""
    merged = svc.update_memory_settings(
        db,
        user_id,
        enabled=req.enabled,
        extraction_enabled=req.extraction_enabled,
        categories=req.categories,
    )
    return {"settings": merged}


@router.post("/distill")
async def distill_note(
    req: MemoryDistillIn,
    user_id: int = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Any:
    """Opt-in distillation of a note's content into typed memories (#2551).

    The note body goes to the internal ai-service ``/extract-memories``
    endpoint (LLM); returned candidates flow through the same
    redact/dedupe/category-gating store path as conversation extraction.
    """
    if not await ai_module_available():
        return {"status": "disabled", "created": 0, "memories": []}
    # Scope to the caller's notes: Note gets real ``user_id`` scoping with
    # #2554 — filter only when the column exists so the endpoint is correct
    # on both sides of that migration and can never leak another user's
    # note body to the extractor.
    note_query = db.query(Note).filter(Note.id == req.note_id)
    note_user_id = getattr(Note, "user_id", None)
    if note_user_id is not None:
        note_query = note_query.filter(note_user_id == user_id)
    note = note_query.first()
    if note is None:
        raise HTTPException(status_code=404, detail="Note not found")

    payload = {
        "turns": [{"role": "user", "content": (note.content or "")[:_DISTILL_MAX_NOTE_CHARS]}],
        "existing": svc.recent_memory_contents(db, user_id),
        "mode": "note",
    }
    async with http_client(timeout=60.0) as client:
        try:
            r = await client.post(
                f"{settings.ai_service_url}/extract-memories",
                json=payload,
                headers=internal_headers(),
            )
            r.raise_for_status()
            data = r.json()
        except httpx.HTTPError as exc:
            logger.warning("ai-service /extract-memories request failed: %s", exc)
            return {"status": "unavailable", "created": 0, "memories": []}

    candidates = data.get("memories") or []
    stored = svc.store_candidates(
        db,
        user_id,
        candidates,
        source="note",
        source_ref=f"note:{note.id}",
        source_label=note.title,
    )
    db.commit()
    return {
        "status": "success",
        "created": len(stored),
        "memories": [svc.serialize(m) for m in stored],
    }
