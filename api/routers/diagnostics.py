"""Diagnostics router — Settings → Developer utilities (#2553).

Authenticated endpoints exposing per-service file logs, a redacted
diagnostics bundle, agent-discovery context and backend log-level control.
No docker socket involvement: log reads are confined to the bind-mounted
log dir (#1720 pattern) by services.diagnostics_service's filename
whitelist, and every payload that can contain user/env material is scrubbed
of secrets before it leaves the API.
"""

import logging
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel
from services import diagnostics_service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/diagnostics", tags=["diagnostics"])

# Whitelisted log sources — mirrored in services.diagnostics_service.LOG_FILES.
ServiceName = Literal["api", "worker", "ai-service"]
LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]


class LogLevelRequest(BaseModel):
    level: LogLevel


@router.get("/logs/services")
def log_services() -> Any:
    """List the whitelisted service logs with availability and size."""
    return {"services": diagnostics_service.list_log_files()}


@router.get("/logs")
def get_logs(
    service: ServiceName = "api",
    lines: int = Query(default=200, ge=1, le=diagnostics_service.MAX_LINES),
    level: LogLevel | None = None,
    search: str | None = Query(default=None, max_length=diagnostics_service.MAX_SEARCH_LEN),
) -> Any:
    """Tail a service log — ``level`` is a minimum severity, ``search`` a
    case-insensitive substring filter. Poll-on-open v1 (#2553)."""
    try:
        return diagnostics_service.tail_log(service, lines=lines, level=level, search=search)
    except FileNotFoundError:
        raise HTTPException(
            status_code=404,
            detail=f"No log file available for service '{service}' yet.",
        ) from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/bundle")
async def diagnostics_bundle() -> Any:
    """Redacted diagnostics export for bug reports — never contains secrets."""
    return await diagnostics_service.build_diagnostics_bundle()


@router.get("/agent-context")
def get_agent_context() -> Any:
    """Discovery payload for local AI agents: logs, ports, endpoints, docs."""
    return diagnostics_service.agent_context()


@router.get("/log-level")
def get_log_level() -> Any:
    """Effective and configured backend log level."""
    return diagnostics_service.get_backend_log_level()


@router.post("/log-level")
def set_log_level(req: LogLevelRequest) -> Any:
    """Apply a new api log level now and persist ``LOG_LEVEL`` for restart."""
    try:
        return diagnostics_service.set_backend_log_level(req.level)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
