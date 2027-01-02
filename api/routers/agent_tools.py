# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later

"""User-facing agent-tools router (#2552).

The ai-service agent loop executes tools through ``/internal/agent-tools``;
this router is the *user* side of the write-tool contract:

- ``GET  /agent-tools``            — tool catalogue + per-tool enabled state
- ``GET  /agent-tools/settings``   — enable map + auto-confirm allowlist
- ``PUT  /agent-tools/settings``   — update them (validated tool names)
- ``GET  /agent-tools/actions``    — audit trail of pending/resolved writes
- ``POST /agent-tools/actions/confirm`` — batch-approve pending writes
- ``POST /agent-tools/actions/{id}/reject`` — dismiss a pending write
- ``POST /agent-tools/chat``       — agent chat: forwards to ai-service
  ``/agent`` (bounded tool loop), persists the session and returns the new
  pending confirmations alongside the reply.

Write tools always dry-run first — execution happens only through confirm
(auto-confirm allowlist excepted). All endpoints ride the global
RateLimitMiddleware like every other authenticated route.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any
from urllib.parse import urlsplit

import httpx
from config import settings
from database import get_db
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from services import agent_tools
from services.ai_status import ai_module_available
from services.auth_service import get_current_user
from services.http_client import http_client, internal_headers
from services.locale_service import get_user_locale, tr
from sqlalchemy.orm import Session

from routers.ai import ChatRequest

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/agent-tools", tags=["agent-tools"])

_MAX_CONFIRM_BATCH = 25


class ToolSettingsIn(BaseModel):
    """Partial settings update — absent keys keep stored values."""

    enabled: dict[str, bool] | None = None
    auto_confirm: list[str] | None = Field(default=None, max_length=64)


class ConfirmActionsIn(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=_MAX_CONFIRM_BATCH)


def _check_tool_names(names: list[str]) -> None:
    unknown = [n for n in names if n not in agent_tools.TOOL_SPECS]
    if unknown:
        raise HTTPException(status_code=422, detail=f"Unknown tools: {', '.join(sorted(unknown))}")


def _request_origin(request: Request) -> str | None:
    """Browser origin for user-facing URL building (#2742).

    Browsers attach ``Origin`` to POSTs — for the split-port dev layout it is
    exactly the ``window.location.origin`` the pairing QR contract uses as
    its base fallback. ``Referer`` is the same-origin fallback. Returns a
    normalized http(s) origin or ``None``.
    """
    origin = (request.headers.get("origin") or "").strip().rstrip("/")
    if origin.startswith(("http://", "https://")):
        return origin
    referer = (request.headers.get("referer") or "").strip()
    if referer.startswith(("http://", "https://")):
        parsed = urlsplit(referer)
        if parsed.netloc:
            return f"{parsed.scheme}://{parsed.netloc}"
    return None


@router.get("", dependencies=[Depends(get_current_user)])
def list_tools(db: Session = Depends(get_db)) -> dict[str, Any]:
    """Registered tools + effective enabled/auto-confirm state."""
    cfg = agent_tools.get_tool_settings(db)
    return {
        "tools": [
            {
                **spec,
                "enabled": bool(cfg["enabled"].get(spec["name"], True)),
                "auto_confirm": spec["name"] in cfg["auto_confirm"],
            }
            for spec in agent_tools.list_tool_specs()
        ]
    }


@router.get("/settings", dependencies=[Depends(get_current_user)])
def get_settings(db: Session = Depends(get_db)) -> dict[str, Any]:
    return agent_tools.get_tool_settings(db)


@router.put("/settings", dependencies=[Depends(get_current_user)])
def put_settings(payload: ToolSettingsIn, db: Session = Depends(get_db)) -> dict[str, Any]:
    _check_tool_names(list(payload.enabled or {}) + list(payload.auto_confirm or []))
    return agent_tools.save_tool_settings(
        db,
        enabled=payload.enabled,
        auto_confirm=payload.auto_confirm,
    )


@router.get("/actions")
def get_actions(
    status: str | None = None,
    limit: int = 50,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> dict[str, Any]:
    """Audit trail: pending confirmations + resolved write actions, scoped to
    the authenticated owner (#2552)."""
    if status and status not in {
        "pending",
        "executed",
        "rejected",
        "failed",
        "expired",
    }:
        raise HTTPException(status_code=422, detail=f"Invalid status '{status}'")
    return {"actions": agent_tools.list_actions(db, status=status, limit=limit, user_id=user_id)}


@router.post("/actions/confirm")
def confirm_actions(
    payload: ConfirmActionsIn,
    request: Request,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> dict[str, Any]:
    """Execute pending actions after explicit user approval.

    Batch semantics: one confirmation click can resolve every action the
    agent staged in a turn ("create a goal AND schedule focus time" = one
    approval). Each result reports independently.
    """
    return {
        "results": agent_tools.confirm_actions(
            db,
            payload.ids,
            actor=f"user:{user_id}",
            user_id=user_id,
            request_origin=_request_origin(request),
        )
    }


@router.post("/actions/{action_id}/reject")
def reject_action(
    action_id: int,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> dict[str, Any]:
    row = agent_tools.reject_action(db, action_id, actor=f"user:{user_id}", user_id=user_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Action not found")
    return {"action": row}


# ── Agent chat passthrough ─────────────────────────────────────────────────


@router.post("/chat")
async def agent_chat(
    req: ChatRequest,
    request: Request,
    user_id: int = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Any:
    """Tool-calling chat: forwards the conversation to ai-service ``/agent``.

    Same session persistence contract as ``POST /ai/chat`` — the helpers are
    reused verbatim so history, titles and usage events stay consistent. The
    response carries ``tool_calls`` (per-call audit) and ``pending_actions``
    (write confirmations the UI must render as cards).
    """
    # Local import: keeps the dependency on the chat pipeline explicit and
    # avoids a module-level edge services → routers cycle.
    from routers.ai import (
        _CHAT_ERROR_MESSAGE,
        _ai_disabled_response,
        _chat_preamble,
        _gather_chat_context,
        _persist_chat_reply,
        _record_ai_service_failure,
        _record_chat_usage,
        _upstream_error_detail,
        _validate_chat_messages,
    )

    user_locale = await asyncio.to_thread(get_user_locale, db, user_id)
    if not await ai_module_available():
        return {
            **_ai_disabled_response("agent-chat"),
            "response": tr(
                user_locale,
                {
                    "es": "El asistente de IA está deshabilitado en este modo.",
                    "en": "The AI assistant is disabled in this mode.",
                },
            ),
            "suggestions": [],
            "tool_calls": [],
            "pending_actions": [],
        }
    _validate_chat_messages(req)

    session = await asyncio.to_thread(_chat_preamble, db, user_id, req)
    context = await asyncio.to_thread(_gather_chat_context, db, user_id)
    pending_before = {a["id"] for a in agent_tools.pending_actions(db, user_id=user_id)}

    async with http_client(timeout=90.0) as client:
        try:
            r = await client.post(
                f"{settings.ai_service_url}/agent",
                json={
                    "messages": [m.model_dump() for m in req.messages],
                    "context": context,
                    # Scopes agent-memory recall to the calling user (#2551);
                    # ignored by ai-service builds that predate the field.
                    "user_id": user_id,
                    "locale": user_locale,
                    # The browser origin, forwarded to tool callbacks so the
                    # pairing QR resolves the same base the UI would (#2742).
                    "client_origin": _request_origin(request),
                },
                headers=internal_headers(),
            )
            r.raise_for_status()
            data = r.json()
        except httpx.HTTPError as exc:
            upstream_detail = _upstream_error_detail(exc)
            _record_ai_service_failure("agent-chat", exc, detail=upstream_detail)
            await asyncio.to_thread(
                _persist_chat_reply,
                db,
                session,
                tr(user_locale, _CHAT_ERROR_MESSAGE),
                {"error": True, "status": "unavailable"},
            )
            return {
                "status": "unavailable",
                "response": tr(
                    user_locale,
                    {
                        "es": "El asistente no está disponible en este momento. "
                        "Verifica la configuración de IA e inténtalo de nuevo.",
                        "en": "The assistant is unavailable right now. Check the AI configuration and try again.",
                    },
                ),
                "error": upstream_detail or type(exc).__name__,
                "suggestions": [],
                "tool_calls": [],
                "pending_actions": [],
                "session_id": session.id,
            }

    answer = data.get("response") or ""
    tool_calls = data.get("tool_calls") or []
    extra: dict[str, Any] | None = {"tool_calls": tool_calls} if tool_calls else None
    if data.get("status") == "success" and answer:
        await asyncio.to_thread(_persist_chat_reply, db, session, answer, extra)
        await asyncio.to_thread(_record_chat_usage, db, user_id, session.id)
    else:
        await asyncio.to_thread(
            _persist_chat_reply,
            db,
            session,
            answer or tr(user_locale, _CHAT_ERROR_MESSAGE),
            {"error": True, "status": data.get("status") or "error", **(extra or {})},
        )

    new_pending = [a for a in agent_tools.pending_actions(db, user_id=user_id) if a["id"] not in pending_before]
    return {
        **data,
        "session_id": session.id,
        "pending_actions": new_pending,
    }
