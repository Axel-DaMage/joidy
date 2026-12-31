# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Agent memory domain logic (#2551).

Single write path for ``agent_memories``: every entry point (manual create,
edit, opt-in note distillation, conversation extraction candidates) flows
through here so redaction, deduplication, category gating and the per-user
cap are applied consistently.

Privacy model: everything stays inside the instance — memories live in the
shared Postgres database, are scoped by ``user_id``, and are only ever sent
to the configured LLM provider as part of the chat system prompt (same trust
boundary as personal context and RAG note snippets today). ``redact_text``
is the redaction hook: provider-key/bearer/secret patterns are scrubbed
before anything is persisted, so a pasted credential cannot become a
permanent memory.

Boundary vs ``note_embeddings``: embeddings index raw note *content* for
semantic retrieval (RAG). Memories are distilled, typed facts *about the
user* — inspectable, editable and deletable one by one. Note distillation
into memories is strictly opt-in (``POST /ai/memories/distill``).
"""

from __future__ import annotations

import json
import logging
import re
from datetime import UTC, datetime
from typing import Any

from models.agent_memory import AgentMemory, AgentMemoryKind, AgentMemorySource
from repositories import ConfigRepository
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

# ── Tunables ────────────────────────────────────────────────────────────────

# system_config key for the user-facing memory controls. Namespaced under the
# ``user_settings:`` prefix used by routers/user_settings.py so it can never
# collide with system keys. Read by BOTH services: api via this module, the
# ai-service recall path via raw SQL (same key, same JSON shape — keep in
# sync with ai-service/agent_memory.py).
MEMORY_SETTINGS_KEY = "user_settings:agent_memory"

MEMORY_KINDS: tuple[str, ...] = tuple(k.value for k in AgentMemoryKind)
MEMORY_SOURCES: tuple[str, ...] = tuple(s.value for s in AgentMemorySource)

MAX_CONTENT_CHARS = 1_000
MAX_SOURCE_LABEL_CHARS = 200
MAX_CANDIDATES_PER_BATCH = 10
# Upper bound on stored memories per user — past the cap the oldest rows are
# evicted on insert so extraction cannot grow the table without limit.
MAX_MEMORIES_PER_USER = 500
# How many existing contents are fed back to the extractor as a dedupe hint.
EXISTING_DEDUPE_HINT_LIMIT = 100

DEFAULT_SETTINGS: dict[str, Any] = {
    "enabled": True,
    "extraction_enabled": True,
    "categories": dict.fromkeys(MEMORY_KINDS, True),
}

# ── Redaction hook ──────────────────────────────────────────────────────────
# Patterns matched case-insensitively (unless noted) and replaced in-place so
# a memory keeps its surrounding context. New secret shapes belong here —
# this is the hook every write path calls before persisting.
_REDACTION_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(p, re.IGNORECASE)
    for p in (
        r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----",
        r"\bsk-[A-Za-z0-9_-]{16,}\b",  # OpenAI-style keys
        r"\bAIza[0-9A-Za-z_-]{20,}\b",  # Google API keys
        r"\bgh[pousr]_[A-Za-z0-9]{20,}\b",  # GitHub tokens
        r"\bxox[baprs]-[\w-]{10,}\b",  # Slack tokens
        r"\bAKIA[0-9A-Z]{16}\b",  # AWS access key ids
        r"\bBearer\s+[A-Za-z0-9._~+/=-]{10,}",  # Authorization headers
        # "password = hunter2" style assignments in pasted config/snippets.
        r"\b(?:password|passwd|secret|api[_-]?key|token)\s*[:=]\s*[^\s]{4,}",
    )
)
_REDACTED = "[REDACTED]"


def redact_text(text: str) -> str:
    """Scrub known secret shapes from ``text`` before it becomes a memory."""
    redacted = text
    for pattern in _REDACTION_PATTERNS:
        redacted = pattern.sub(_REDACTED, redacted)
    return redacted.strip()


def _normalize_content(text: str) -> str:
    """Canonical form for exact-duplicate detection (case/space-insensitive)."""
    return " ".join(text.split()).casefold()


def _trim_content(text: str) -> str:
    return text.strip()[:MAX_CONTENT_CHARS]


# ── Settings (master switch + per-category toggles) ────────────────────────


def get_memory_settings(db: Session) -> dict[str, Any]:
    """Return the memory control map merged over defaults.

    Shape: ``{"enabled": bool, "extraction_enabled": bool, "categories":
    {"fact": bool, "preference": bool, "commitment": bool, "person": bool}}``.
    """
    raw = ConfigRepository(db).get(MEMORY_SETTINGS_KEY)
    merged: dict[str, Any] = {
        "enabled": DEFAULT_SETTINGS["enabled"],
        "extraction_enabled": DEFAULT_SETTINGS["extraction_enabled"],
        "categories": dict(DEFAULT_SETTINGS["categories"]),
    }
    if raw:
        try:
            stored = json.loads(raw)
        except json.JSONDecodeError:
            stored = None
        if isinstance(stored, dict):
            if isinstance(stored.get("enabled"), bool):
                merged["enabled"] = stored["enabled"]
            if isinstance(stored.get("extraction_enabled"), bool):
                merged["extraction_enabled"] = stored["extraction_enabled"]
            cats = stored.get("categories")
            if isinstance(cats, dict):
                for kind in MEMORY_KINDS:
                    if isinstance(cats.get(kind), bool):
                        merged["categories"][kind] = cats[kind]
    return merged


def update_memory_settings(
    db: Session,
    *,
    enabled: bool | None = None,
    extraction_enabled: bool | None = None,
    categories: dict[str, bool] | None = None,
) -> dict[str, Any]:
    """Merge a settings patch and persist it; returns the effective map."""
    current = get_memory_settings(db)
    if enabled is not None:
        current["enabled"] = enabled
    if extraction_enabled is not None:
        current["extraction_enabled"] = extraction_enabled
    if categories:
        for kind, flag in categories.items():
            if kind in current["categories"] and isinstance(flag, bool):
                current["categories"][kind] = flag
    ConfigRepository(db).set(MEMORY_SETTINGS_KEY, json.dumps(current))
    db.commit()
    return current


# ── Serialization ───────────────────────────────────────────────────────────


def is_expired(memory: AgentMemory) -> bool:
    return memory.expires_at is not None and memory.expires_at <= datetime.now(UTC).replace(tzinfo=None)


def serialize(memory: AgentMemory) -> dict[str, Any]:
    return {
        "id": memory.id,
        "kind": memory.kind.value if isinstance(memory.kind, AgentMemoryKind) else memory.kind,
        "content": memory.content,
        "source": memory.source.value if isinstance(memory.source, AgentMemorySource) else memory.source,
        "source_ref": memory.source_ref,
        "source_label": memory.source_label,
        "expires_at": memory.expires_at.isoformat() if memory.expires_at else None,
        "expired": is_expired(memory),
        "created_at": memory.created_at.isoformat() if memory.created_at else None,
        "updated_at": memory.updated_at.isoformat() if memory.updated_at else None,
    }


# ── CRUD ────────────────────────────────────────────────────────────────────

# Sentinel for update_memory's expires_at: distinguishes "leave untouched"
# from an explicit ``None`` (clear the expiry).
_UNSET: object = object()


def _find_duplicate(db: Session, user_id: int, normalized: str) -> AgentMemory | None:
    """Exact-content duplicate check for ``user_id`` (normalized compare)."""
    candidates = db.query(AgentMemory).filter(AgentMemory.user_id == user_id).all()
    for mem in candidates:
        if _normalize_content(mem.content) == normalized:
            return mem
    return None


def _enforce_cap(db: Session, user_id: int, incoming: int) -> None:
    """Evict the oldest memories so ``count + incoming <= MAX_MEMORIES_PER_USER``."""
    overflow = db.query(AgentMemory).filter(AgentMemory.user_id == user_id).count() + incoming - MAX_MEMORIES_PER_USER
    if overflow <= 0:
        return
    oldest_ids = (
        db.query(AgentMemory.id)
        .filter(AgentMemory.user_id == user_id)
        .order_by(AgentMemory.updated_at.asc(), AgentMemory.id.asc())
        .limit(overflow)
        .all()
    )
    for (mid,) in oldest_ids:
        db.query(AgentMemory).filter(AgentMemory.id == mid).delete(synchronize_session=False)


def create_memory(
    db: Session,
    user_id: int,
    *,
    kind: str,
    content: str,
    source: str = AgentMemorySource.MANUAL.value,
    source_ref: str | None = None,
    source_label: str | None = None,
    expires_at: datetime | None = None,
) -> AgentMemory | None:
    """Persist one memory. Returns ``None`` when redaction left nothing worth
    storing or an identical memory already exists (dedupe)."""
    redacted = redact_text(_trim_content(content))
    if not redacted:
        return None
    if _find_duplicate(db, user_id, _normalize_content(redacted)) is not None:
        return None
    _enforce_cap(db, user_id, incoming=1)
    memory = AgentMemory(
        user_id=user_id,
        kind=AgentMemoryKind(kind),
        content=redacted,
        source=AgentMemorySource(source),
        source_ref=source_ref,
        source_label=(source_label or "")[:MAX_SOURCE_LABEL_CHARS] or None,
        expires_at=expires_at,
    )
    db.add(memory)
    db.flush()
    return memory


def update_memory(
    db: Session,
    memory: AgentMemory,
    *,
    content: str | None = None,
    kind: str | None = None,
    expires_at: datetime | None | object = _UNSET,
) -> AgentMemory:
    """Patch a memory. ``expires_at=_UNSET`` (default) leaves the field
    untouched; pass ``None`` explicitly to clear the expiry."""
    if content is not None:
        redacted = redact_text(_trim_content(content))
        if redacted:
            memory.content = redacted
    if kind is not None:
        memory.kind = AgentMemoryKind(kind)
    if expires_at is not _UNSET:
        memory.expires_at = expires_at  # type: ignore[assignment]
    db.flush()
    return memory


def list_memories(
    db: Session,
    user_id: int,
    *,
    kind: str | None = None,
    include_expired: bool = False,
) -> list[AgentMemory]:
    query = db.query(AgentMemory).filter(AgentMemory.user_id == user_id)
    if kind is not None:
        query = query.filter(AgentMemory.kind == AgentMemoryKind(kind))
    rows = query.order_by(AgentMemory.updated_at.desc(), AgentMemory.id.desc()).all()
    if include_expired:
        return rows
    return [m for m in rows if not is_expired(m)]


def get_memory(db: Session, user_id: int, memory_id: int) -> AgentMemory | None:
    return db.query(AgentMemory).filter(AgentMemory.id == memory_id, AgentMemory.user_id == user_id).first()


def delete_memory(db: Session, memory: AgentMemory) -> None:
    db.delete(memory)


def delete_all_memories(db: Session, user_id: int, *, kind: str | None = None) -> int:
    query = db.query(AgentMemory).filter(AgentMemory.user_id == user_id)
    if kind is not None:
        query = query.filter(AgentMemory.kind == AgentMemoryKind(kind))
    count = query.delete(synchronize_session=False)
    db.flush()
    return count


def recent_memory_contents(db: Session, user_id: int, limit: int = EXISTING_DEDUPE_HINT_LIMIT) -> list[str]:
    """Existing contents fed to the extractor as a dedupe hint."""
    rows = (
        db.query(AgentMemory.content)
        .filter(AgentMemory.user_id == user_id)
        .order_by(AgentMemory.updated_at.desc(), AgentMemory.id.desc())
        .limit(limit)
        .all()
    )
    return [r[0] for r in rows]


def store_candidates(
    db: Session,
    user_id: int,
    candidates: list[dict[str, Any]],
    *,
    source: str,
    source_ref: str | None,
    source_label: str | None,
) -> list[AgentMemory]:
    """Store extractor-produced candidates (#2551).

    Per candidate: kind must be valid and enabled in the category toggles,
    content is trimmed + redacted, exact duplicates are skipped, and the
    batch is capped at ``MAX_CANDIDATES_PER_BATCH`` so a single turn cannot
    flood the store.
    """
    settings = get_memory_settings(db)
    if not settings["enabled"]:
        return []
    categories: dict[str, bool] = settings["categories"]
    stored: list[AgentMemory] = []
    for cand in candidates[:MAX_CANDIDATES_PER_BATCH]:
        if not isinstance(cand, dict):
            continue
        kind = cand.get("kind")
        content = cand.get("content")
        if kind not in MEMORY_KINDS or not categories.get(kind, True):
            continue
        if not isinstance(content, str) or not content.strip():
            continue
        expires_at = _parse_expiry(cand.get("expires_at"))
        memory = create_memory(
            db,
            user_id,
            kind=kind,
            content=content,
            source=source,
            source_ref=source_ref,
            source_label=source_label,
            expires_at=expires_at,
        )
        if memory is not None:
            stored.append(memory)
    return stored


def _parse_expiry(raw: Any) -> datetime | None:
    """Best-effort ISO date/datetime parse for extractor-provided expiry."""
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        parsed = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(UTC).replace(tzinfo=None)
    return parsed
