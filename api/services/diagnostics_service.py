"""Diagnostics service — log tails, redaction, bundle export (#2553).

Backs the Settings → Developer utilities: per-service file-log access, a
one-click redacted diagnostics bundle, the agent-context discovery payload
and backend log-level control.

Security posture:
  * every log read is confined to ``settings.log_dir`` through a fixed
    service → filename whitelist — callers never pass paths;
  * everything that can reach the bundle or an error line passes through
    ``scrub_text`` / ``is_sensitive_key`` so credentials never leave the API;
  * tail size and line count are capped so a huge or hostile log file cannot
    exhaust memory or the request budget.
"""

import json
import logging
import os
import re
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from config import settings
from services.env_file import read_env, validate_env_value, write_env

logger = logging.getLogger(__name__)

# ── Log access ──────────────────────────────────────────────────────────────
# Fixed service → filename whitelist: the only files the /diagnostics/logs
# endpoints may read. Rotated backups (api.log.1 …) are intentionally
# excluded. All three services write to the same bind-mounted dir
# (docker-compose.yml: ${JOIDY_DATA_DIR:-./data}/logs — worker #1720, api and
# ai-service since #2553).
LOG_FILES: dict[str, str] = {
    "api": "api.log",
    "worker": "worker.log",
    "ai-service": "ai-service.log",
}

# Host-side path of the shared log mount — surfaced in the agent-context
# payload so agents know where the files live outside the containers.
HOST_LOG_DIR_HINT = "${JOIDY_DATA_DIR:-./data}/logs"

# Bytes read from the END of a log file — enough for ~4000 average JSON lines
# while bounding worst-case memory per request.
MAX_TAIL_BYTES = 512 * 1024
MAX_LINES = 500
MAX_SEARCH_LEN = 200

LOG_LEVEL_ORDER: dict[str, int] = {
    "DEBUG": 10,
    "INFO": 20,
    "WARNING": 30,
    "ERROR": 40,
    "CRITICAL": 50,
}
LOG_LEVELS = tuple(LOG_LEVEL_ORDER)

REDACTED = "***REDACTED***"


def get_log_dir() -> Path:
    """The directory the api container's log mount is bound to."""
    return Path(settings.log_dir)


def resolve_log_path(service: str) -> Path:
    """Resolve a service's log file, pinned inside the log dir.

    Raises ``ValueError`` for unknown services and for any resolution that
    escapes the log dir. The whitelist already makes traversal unreachable —
    the resolve check additionally refuses a symlinked log file pointing
    outside the mount.
    """
    filename = LOG_FILES.get(service)
    if filename is None:
        raise ValueError(f"unknown log service: {service!r}")
    base = get_log_dir().resolve()
    candidate = (base / filename).resolve()
    if candidate.parent != base:
        raise ValueError(f"log path escapes log dir: {service!r}")
    return candidate


def list_log_files() -> list[dict[str, Any]]:
    """Availability + size of every whitelisted service log."""
    out: list[dict[str, Any]] = []
    for service, filename in LOG_FILES.items():
        try:
            stat = resolve_log_path(service).stat()
            out.append(
                {
                    "service": service,
                    "file": filename,
                    "available": True,
                    "size_bytes": stat.st_size,
                    "modified": datetime.fromtimestamp(stat.st_mtime, UTC).isoformat(),
                }
            )
        except (ValueError, OSError):
            out.append(
                {
                    "service": service,
                    "file": filename,
                    "available": False,
                    "size_bytes": None,
                    "modified": None,
                }
            )
    return out


def _parse_line(raw: str) -> dict[str, Any]:
    """Best-effort parse of one log line.

    File handlers write one JSON object per line (logging_config.py); dev
    output and exception continuations fall through as raw text.
    """
    entry: dict[str, Any] = {"raw": raw, "level": None, "ts": None, "message": raw.strip()}
    try:
        data = json.loads(raw)
    except ValueError:
        return entry
    if isinstance(data, dict):
        level = data.get("level")
        entry["level"] = str(level).upper() if level else None
        entry["ts"] = data.get("timestamp")
        entry["logger"] = data.get("logger")
        message = data.get("message")
        if message is not None:
            entry["message"] = str(message)
    return entry


def tail_log(
    service: str,
    lines: int = 200,
    level: str | None = None,
    search: str | None = None,
) -> dict[str, Any]:
    """Return the last ``lines`` entries of a service log.

    ``level`` is a minimum severity (INFO also keeps unparseable lines, which
    carry no level). ``search`` is a case-insensitive substring match on the
    raw line.

    Raises ``ValueError`` for unknown services and ``FileNotFoundError``
    when the log file does not exist (router maps to 404).
    """
    path = resolve_log_path(service)
    lines = max(1, min(int(lines), MAX_LINES))
    min_level = LOG_LEVEL_ORDER.get(level.upper()) if level else None
    needle = (search or "")[:MAX_SEARCH_LEN].lower() or None

    try:
        size = path.stat().st_size
        with path.open("rb") as fh:
            if size > MAX_TAIL_BYTES:
                fh.seek(-MAX_TAIL_BYTES, os.SEEK_END)
            chunk = fh.read(MAX_TAIL_BYTES)
    except OSError as exc:
        raise FileNotFoundError(f"log file not available: {service}") from exc

    raw_lines = [ln for ln in chunk.decode("utf-8", errors="replace").splitlines() if ln.strip()]
    # The first line of a truncated read can be a partial JSON object.
    truncated = size > MAX_TAIL_BYTES
    if truncated and raw_lines:
        raw_lines = raw_lines[1:]

    entries: list[dict[str, Any]] = []
    for raw in raw_lines:
        entry = _parse_line(raw)
        if min_level is not None:
            # Unparseable lines carry no level — treat them as INFO so an
            # ERROR filter drops them but an INFO/DEBUG filter keeps them.
            lvl = LOG_LEVEL_ORDER.get(entry["level"] or "INFO", LOG_LEVEL_ORDER["INFO"])
            if lvl < min_level:
                continue
        if needle and needle not in raw.lower():
            continue
        entries.append(entry)

    tail = entries[-lines:]
    return {
        "service": service,
        "file": path.name,
        "matched": len(entries),
        "truncated": truncated,
        "lines": tail,
    }


# ── Secret redaction ────────────────────────────────────────────────────────
# Denylist: an env key or inline ``KEY=VALUE`` whose name contains any of
# these tokens never leaves the API — neither via /diagnostics/bundle nor
# through scrubbed error lines. Deliberately broad (SESSION catches
# SESSION_SECRET, PRIVATE catches VAPID_PRIVATE_KEY, ...).
SENSITIVE_KEY_TOKENS = (
    "SECRET",
    "TOKEN",
    "PASSWORD",
    "PASSWD",
    "PASSPHRASE",
    "API_KEY",
    "APIKEY",
    "PRIVATE",
    "CREDENTIAL",
    "SESSION",
)

_SENSITIVE_NAMES = "|".join(SENSITIVE_KEY_TOKENS)

# KEY=value / KEY="value" pairs whose key looks sensitive (dotenv, shell,
# ``KEY=value`` inside logged command lines).
_ENV_PAIR_RE = re.compile(
    rf"\b([A-Za-z_][A-Za-z0-9_]*(?:{_SENSITIVE_NAMES})[A-Za-z0-9_]*)"
    r"\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s\"']+)",
    re.IGNORECASE,
)
# ``"secret_key": "abc"`` / ``token: abc`` inside JSON-ish or prose text.
_JSON_SECRET_RE = re.compile(
    rf"((?:{_SENSITIVE_NAMES.lower()})[a-z0-9_]*[\"'\s]*[:=][\"'\s]*)"
    r"[^\s\"',}]{8,}",
    re.IGNORECASE,
)
# Authorization headers echoed into log lines.
_BEARER_RE = re.compile(r"\b(Bearer\s+)[A-Za-z0-9._~+/=-]{8,}", re.IGNORECASE)
# Credentials embedded in URLs: scheme://user:password@host — keep the user,
# redact the password (DATABASE_URL, redis://, ...).
_URL_USERINFO_RE = re.compile(r"(://[^/\s:]+):([^@\s]+)@")


def is_sensitive_key(key: str) -> bool:
    """True when an env var name belongs on the redaction denylist."""
    upper = key.upper()
    return any(token in upper for token in SENSITIVE_KEY_TOKENS)


def scrub_text(text: str) -> str:
    """Strip credential-shaped material from arbitrary text (log lines)."""
    text = _ENV_PAIR_RE.sub(lambda m: f"{m.group(1)}={REDACTED}", text)
    text = _JSON_SECRET_RE.sub(lambda m: f"{m.group(1)}{REDACTED}", text)
    text = _BEARER_RE.sub(lambda m: f"{m.group(1)}{REDACTED}", text)
    text = _URL_USERINFO_RE.sub(lambda m: f"{m.group(1)}:{REDACTED}@", text)
    return text


def redacted_env() -> dict[str, str]:
    """``.env`` contents safe for the diagnostics bundle.

    Values under sensitive keys are replaced outright; remaining values are
    still scrubbed for secrets pasted inline (URLs with credentials, ...).
    Key names stay visible — they document which knobs are configured
    without disclosing their values.
    """
    try:
        env = read_env()
    except Exception:  # noqa: BLE001 — missing/unreadable .env must not fail the bundle
        logger.warning("diagnostics: could not read env file", exc_info=True)
        return {}
    return {key: REDACTED if is_sensitive_key(key) else scrub_text(str(value)) for key, value in sorted(env.items())}


# ── Diagnostics bundle ──────────────────────────────────────────────────────


def _app_version() -> str:
    """Joidy release version — repo-root VERSION file, else the app version."""
    for candidate in (
        Path(__file__).resolve().parents[2] / "VERSION",
        Path("/VERSION"),
    ):
        try:
            text = candidate.read_text(encoding="utf-8").strip()
            if text:
                return text
        except OSError:
            continue
    return "unknown"


async def probe_internal_services() -> dict[str, Any]:
    """Best-effort ``/health`` probes over the compose network.

    The docker socket stays exclusive to the power-management opt-in (#1278),
    so reachability is derived from plain HTTP probes with a short timeout.
    """
    from services.http_client import http_client, internal_headers

    targets = {
        "worker": f"{settings.worker_url}/health",
        "ai-service": f"{settings.ai_service_url}/health",
        "yjs": f"{settings.yjs_url}/health",
    }
    out: dict[str, Any] = {}
    for name, url in targets.items():
        try:
            async with http_client(timeout=2.0) as client:
                resp = await client.get(url, headers=internal_headers())
                out[name] = {
                    "reachable": resp.status_code == 200,
                    "status": "up" if resp.status_code == 200 else f"http_{resp.status_code}",
                }
        except Exception:  # noqa: BLE001 — an unreachable peer is data, not a failure
            out[name] = {"reachable": False, "status": "unreachable"}
    return out


def recent_errors(limit: int = 20) -> list[dict[str, Any]]:
    """Last ERROR/CRITICAL lines across all service logs, secrets scrubbed."""
    errors: list[dict[str, Any]] = []
    for service in LOG_FILES:
        try:
            data = tail_log(service, lines=MAX_LINES, level="ERROR")
        except (ValueError, OSError):
            continue
        for entry in data["lines"]:
            errors.append(
                {
                    "service": service,
                    "ts": entry.get("ts"),
                    "level": entry.get("level"),
                    "message": scrub_text(str(entry.get("message") or entry["raw"]))[:500],
                }
            )
    # ts is ISO-8601 for JSON lines — lexical sort approximates chronology.
    errors.sort(key=lambda e: str(e.get("ts") or ""))
    return errors[-limit:]


async def build_diagnostics_bundle() -> dict[str, Any]:
    """One-click diagnostics export — versions, redacted env, health, errors.

    Safe to hand to a bug report: every field is either non-sensitive by
    construction or passed through the denylist scrubber.
    """
    services = await probe_internal_services()
    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "joidy": {
            "version": _app_version(),
            "app_env": settings.app_env,
        },
        "python_version": sys.version.split()[0],
        "compose": {
            "services": {
                "api": {"status": "up"},  # the api answered this request
                **services,
            },
            "endpoints": {
                "worker_url": settings.worker_url,
                "ai_service_url": settings.ai_service_url,
                "yjs_url": settings.yjs_url,
            },
        },
        "logs": list_log_files(),
        "environment": redacted_env(),
        "recent_errors": recent_errors(),
    }


def agent_context() -> dict[str, Any]:
    """Machine-readable context for AI agents working on this instance.

    The in-app counterpart of ``joidy commands --json``: log locations,
    ports, useful endpoints and the docs index.
    """
    return {
        "purpose": "Machine-readable context for AI agents operating on this Joidy instance.",
        "instance": {
            "joidy_version": _app_version(),
            "app_env": settings.app_env,
        },
        "ports": {
            "api": 8000,
            "frontend": 3000,
            "ai-service": 8002,
            "worker": 8001,
            "yjs": 8003,
            "postgres": 5432,
        },
        "internal_urls": {
            "ai_service": settings.ai_service_url,
            "worker": settings.worker_url,
            "yjs": settings.yjs_url,
        },
        "logs": {
            "container_dir": str(get_log_dir()),
            "host_dir": HOST_LOG_DIR_HINT,
            "files": LOG_FILES,
            "endpoint": "GET /diagnostics/logs?service=<api|worker|ai-service>&lines=200&level=INFO&search=<text>",
        },
        "api_surface": {
            "docs": "/docs (development only)",
            "openapi": "/openapi.json (development only)",
            "debug": "/debug (development only)",
            "diagnostics": "GET /diagnostics/bundle",
            "agent_context": "GET /diagnostics/agent-context",
            "health": ["/health/live", "/health/ready"],
        },
        "cli": {
            "manifest": "joidy commands --json",
            "note": "Run on the host; emits the machine-readable CLI command tree.",
        },
        "docs": {
            "agents": "AGENTS.md",
            "troubleshooting": "docs/troubleshooting.md",
            "api_reference": "docs/api.md",
            "architecture": "docs/architecture.md",
        },
    }


# ── Backend log level ───────────────────────────────────────────────────────


def get_backend_log_level() -> dict[str, Any]:
    """Current effective + configured log level of the api process."""
    return {
        "level": logging.getLevelName(logging.getLogger().getEffectiveLevel()),
        "configured": (settings.log_level or "INFO").upper(),
        "levels": list(LOG_LEVELS),
    }


def set_backend_log_level(level: str) -> dict[str, Any]:
    """Set the api log level at runtime and persist ``LOG_LEVEL`` to .env.

    Runtime application is always attempted; persistence is best-effort —
    a read-only env mount (AUR installs) still gets the in-memory change and
    ``persisted=False`` tells the UI the value will not survive a restart.
    Other services pick the persisted value up on their next start.
    """
    normalized = level.strip().upper()
    if normalized not in LOG_LEVEL_ORDER:
        raise ValueError(f"invalid log level: {level!r}")

    logging.getLogger().setLevel(LOG_LEVEL_ORDER[normalized])
    settings.log_level = normalized

    persisted = False
    try:
        write_env({"LOG_LEVEL": validate_env_value("LOG_LEVEL", normalized)})
        persisted = True
    except (ValueError, OSError):
        logger.warning("Could not persist LOG_LEVEL to the env file", exc_info=True)

    return {"level": normalized, "persisted": persisted}
