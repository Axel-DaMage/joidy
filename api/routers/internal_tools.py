# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Internal agent-tool execution endpoints (#2549).

The ai-service agent loop executes registered tools by POSTing validated
arguments here, authenticated with ``X-Internal-Secret`` (same posture as the
Yjs ``/internal/collab`` routes). ``read`` tools execute immediately;
``write`` tools dry-run into a pending ``AgentAction`` that only the
user-facing ``/agent-tools`` confirm endpoint can execute (or a per-tool
``auto_confirm`` allowlist — still audited). The agent layer can never
mutate state without passing that gate (#2552).
"""

from __future__ import annotations

import secrets
from typing import Any

from config import settings
from database import get_db
from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from pydantic import BaseModel, Field, ValidationError
from services import agent_tools
from services.auth_service import _connection_host, _is_loopback, verify_internal_token
from services.collab_service import effective_internal_secret
from sqlalchemy.orm import Session

router = APIRouter(prefix="/internal/agent-tools", tags=["agent-tools-internal"])


class ToolExecuteIn(BaseModel):
    # Bound the opaque arguments envelope: tool args are small by design and
    # key-count is the cheapest sanity bound on an untyped dict.
    arguments: dict[str, Any] = Field(default_factory=dict, max_length=512)
    # Asserted by the trusted internal caller (ai-service), which resolves it
    # from the requesting user's JWT — never taken from model-produced
    # arguments (#2591, #2552).
    user_id: int = Field(default=1, ge=1)
    # Browser origin the user-facing caller observed (#2742) — forwarded
    # out-of-band like user_id so tools that build user-facing URLs (the
    # joidy-pair:// QR payload) resolve the same base the UI would.
    client_origin: str | None = Field(default=None, max_length=2048)


def _require_internal_auth(
    request: Request,
    x_internal_secret: str | None = Header(default=None, alias="X-Internal-Secret"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> None:
    """Verify that the caller is an internal service (e.g. ``ai-service``).

    Mirrors ``routers.collaboration._require_internal_auth``: shared secret →
    internal bearer token → dev-loopback bypass.
    """
    expected_secret = effective_internal_secret()
    if x_internal_secret and expected_secret and secrets.compare_digest(x_internal_secret, expected_secret):
        return
    if authorization and authorization.startswith("Bearer "):
        token = authorization[len("Bearer ") :].strip()
        if verify_internal_token(token):
            return
    # Dev loopback bypass when neither internal secret is configured yet.
    # Not offered under "desktop" (#2315) — see routers.collaboration.
    if (
        not expected_secret
        and settings.app_env not in ("production", "desktop")
        and _is_loopback(_connection_host(request))
    ):
        return
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid internal service credentials",
    )


@router.get("", dependencies=[Depends(_require_internal_auth)])
def list_agent_tools() -> dict[str, Any]:
    """Advertise the registered tool specs (name → JSON schema)."""
    return {"tools": agent_tools.list_tool_specs()}


@router.post("/{tool_name}", dependencies=[Depends(_require_internal_auth)])
def execute_agent_tool(
    tool_name: str,
    payload: ToolExecuteIn,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Validate arguments and run a registered read-only tool (#2549)."""
    if tool_name not in agent_tools.TOOL_SPECS:
        raise HTTPException(status_code=404, detail=f"Unknown tool '{tool_name}'")
    try:
        result = agent_tools.execute_tool(
            db, tool_name, payload.arguments, user_id=payload.user_id, request_origin=payload.client_origin
        )
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=exc.errors(include_url=False)) from exc
    return {"status": "ok", "tool": tool_name, "result": result}
