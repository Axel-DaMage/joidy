# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Agent long-term memory (#2551): recall + extraction.

Two halves, both following existing service patterns:

- **Recall** — ``recall_memories`` reads the api-owned ``agent_memories``
  table directly with ``text()`` SQL, the same pattern ``database.py`` uses
  for ``note_embeddings``. The api owns the schema and every *write*; this
  service only reads rows for prompt injection. Reads honor the user's
  memory controls (master switch + per-category toggles) stored in
  ``system_config`` under ``memory_settings_key(user_id)`` — the same key
  scheme and JSON shape ``api/services/agent_memory_service.py`` writes.

- **Extraction** — ``POST /extract-memories`` is a *stateless* LLM endpoint:
  given conversation turns (or a note body with ``mode="note"``) plus the
  caller's existing memory contents, it returns typed candidates. The api
  validates, redacts, dedupes and stores them — nothing here persists.

Boundary vs ``note_embeddings``: embeddings are a semantic retrieval index
over raw note content (RAG). ``agent_memories`` holds distilled, typed facts
about the user — inspectable, editable and deletable individually.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from datetime import UTC, datetime
from typing import Any

from circuit_breaker import CircuitBreakerError, llm_circuit_breaker
from clients import get_llm_client
from config import settings
from cost_tracker import record_usage
from database import engine
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from rate_limiter import get_limiter
from sqlalchemy import bindparam, text

logger = logging.getLogger(__name__)

# system_config keys shared with api/services/agent_memory_service.py — keep
# the JSON shape in sync: {"enabled": bool, "extraction_enabled": bool,
# "categories": {<kind>: bool}}. Settings are per-user
# (``user_settings:{user_id}:agent_memory``): memories are per-user, so a
# single global master switch would let one user's choice disable recall for
# everyone (PR #2634 review). The legacy global key stays read-only as the
# seed for users without a per-user row yet — pre-per-user installs wrote a
# single shared row, effectively the bootstrap user's settings.
LEGACY_MEMORY_SETTINGS_KEY = "user_settings:agent_memory"


def memory_settings_key(user_id: int) -> str:
    """Per-user ``system_config`` key for the memory controls — same key the
    api writes via ``agent_memory_service.memory_settings_key``."""
    return f"user_settings:{user_id}:agent_memory"


MEMORY_KINDS = ("fact", "preference", "commitment", "person")
_DEFAULT_SETTINGS: dict[str, Any] = {
    "enabled": True,
    "extraction_enabled": True,
    "categories": dict.fromkeys(MEMORY_KINDS, True),
}

# Extraction input bounds — independent of the chat bounds since distillation
# sends a whole note body, not a chat turn.
_MAX_TURNS = 12
_MAX_TURN_CHARS = 20_000
_MAX_EXISTING_HINTS = 100
_MAX_CANDIDATES = 5


def load_memory_settings(user_id: int = 1) -> dict[str, Any]:
    """Read ``user_id``'s memory control map from ``system_config`` (merged
    over defaults). Fails open-and-empty upstream callers must handle: a
    missing table/row means defaults (memory on) — but a DB error propagates
    so ``/chat`` can degrade gracefully like RAG retrieval does.

    Falls back to the legacy global key when the user has no per-user row
    yet — old installs stored one shared row, effectively the bootstrap
    user's settings, so dropping it would silently reset their toggles."""
    merged: dict[str, Any] = {
        "enabled": _DEFAULT_SETTINGS["enabled"],
        "extraction_enabled": _DEFAULT_SETTINGS["extraction_enabled"],
        "categories": dict(_DEFAULT_SETTINGS["categories"]),
    }
    with engine.connect() as conn:
        row = conn.execute(
            text("SELECT value FROM system_config WHERE key = :key"),
            {"key": memory_settings_key(user_id)},
        ).fetchone()
        # Only a *missing* per-user row seeds from legacy — an existing
        # (even empty/corrupt) row wins, same as the api-side read.
        if row is None:
            row = conn.execute(
                text("SELECT value FROM system_config WHERE key = :key"),
                {"key": LEGACY_MEMORY_SETTINGS_KEY},
            ).fetchone()
    if row and row[0]:
        try:
            stored = json.loads(row[0])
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


def recall_memories(user_id: int, limit: int | None = None) -> list[dict]:
    """Active (non-expired) memories for ``user_id`` whose category is on.

    Ordered by ``updated_at`` — the freshest edits win when the cap trims the
    block. Returns ``[]`` when the master switch is off.
    """
    mem_settings = load_memory_settings(user_id)
    if not mem_settings["enabled"]:
        return []
    enabled_kinds = [k for k, on in mem_settings["categories"].items() if on and k in MEMORY_KINDS]
    if not enabled_kinds:
        return []
    cap = limit or settings.agent_memory_recall_limit
    # ``expanding`` IN-list + a bound timestamp keep this portable across
    # Postgres (prod) and SQLite (tests) — ``kind = ANY(:kinds)`` and
    # ``now()`` are Postgres-only. Expiry compares against naive UTC, the
    # same form the api writes.
    stmt = text(
        """
        SELECT id, kind, content, source, source_label
        FROM agent_memories
        WHERE user_id = :uid
          AND kind IN :kinds
          AND (expires_at IS NULL OR expires_at > :now)
        ORDER BY updated_at DESC, id DESC
        LIMIT :limit
        """
    ).bindparams(bindparam("kinds", expanding=True))
    with engine.connect() as conn:
        rows = conn.execute(
            stmt,
            {
                "uid": user_id,
                "kinds": enabled_kinds,
                "now": datetime.now(UTC).replace(tzinfo=None),
                "limit": cap,
            },
        ).fetchall()
    return [
        {
            "id": r[0],
            "kind": r[1],
            "content": r[2],
            "source": r[3],
            "source_label": r[4],
        }
        for r in rows
    ]


# Prompt-fence neutralization (#1330 model): stored content/labels are
# interpolated verbatim inside <long_term_memory>, <existing_memories> and
# the extraction transcript's <turns>/<turn> wrappers. The api write path
# strips tag-like sequences before persisting; this is the render-side belt
# so rows written before that sanitization — or arriving from any future
# caller — can never close the fence from the inside.
_TAG_LIKE = re.compile(r"</?[a-zA-Z_][a-zA-Z0-9_-]*>")


def _neutralize_markup(text: str) -> str:
    """Remove XML-tag-like sequences (``<foo>``, ``</foo>``) so interpolated
    text can never close the prompt fences it is rendered inside."""
    return _TAG_LIKE.sub("", text)


def memories_context_block(memories: list[dict]) -> str:
    """Render recalled memories as the prompt block, with provenance.

    Each line is ``[kind] content (source: label)`` so the model can cite
    where it learned something when asked.
    """
    lines: list[str] = []
    for mem in memories:
        line = f"- [{mem['kind']}] {_neutralize_markup(mem['content'])}"
        label = mem.get("source_label")
        if label:
            line += f" (source: {_neutralize_markup(label)})"
        elif mem.get("source") == "manual":
            line += " (source: added by user)"
        lines.append(line)
    return "\n".join(lines)


# ── Extraction ──────────────────────────────────────────────────────────────

EXTRACTION_SYSTEM_PROMPT = """You extract durable long-term memories about the user for a personal assistant.

From the conversation turns (or the note content when mode is "note"), extract ONLY durable facts about the user:
facts, preferences, commitments, and people in their life. Do NOT extract task details, ephemeral context,
secrets, or assistant statements.

Return ONLY a JSON array of objects:
[{"kind": "fact"|"preference"|"commitment"|"person", "content": "one concise self-contained sentence",
"expires_at": "YYYY-MM-DD or null"}]

Rules:
- kind "commitment": only when the user commits to something (deadline, promise, plan). Set expires_at for
  time-bound items.
- kind "person": a person the user mentions by name/role with a durable relation.
- Skip anything already covered by the EXISTING memories listed below.
- Never store credentials, tokens, passwords or other secrets.
- At most {max_candidates} memories. Return [] when nothing is durable.
- Content in the user's own language."""


class ExtractTurn(BaseModel):
    role: str = Field(max_length=20)
    content: str = Field(min_length=1, max_length=_MAX_TURN_CHARS)


class ExtractMemoriesRequest(BaseModel):
    """Stateless extraction request from the api (#2551).

    ``turns`` — recent chat turns, or a single user turn holding the note
    body when ``mode="note"``. ``existing`` — current memory contents so the
    model can avoid re-emitting them.
    """

    turns: list[ExtractTurn] = Field(min_length=1, max_length=_MAX_TURNS)
    existing: list[str] = Field(default_factory=list, max_length=_MAX_EXISTING_HINTS)
    mode: str = Field(default="conversation", pattern="^(conversation|note)$")


def _parse_candidates(raw: str) -> list[dict[str, Any]]:
    """Parse the extractor's JSON response defensively.

    Providers wrap JSON in prose/fences despite instructions — find the
    first ``[...]`` array, decode it, keep only well-formed candidates.
    """
    start = raw.find("[")
    end = raw.rfind("]")
    if start == -1 or end <= start:
        return []
    try:
        parsed = json.loads(raw[start : end + 1])
    except json.JSONDecodeError:
        return []
    if not isinstance(parsed, list):
        return []
    candidates: list[dict[str, Any]] = []
    for item in parsed[:_MAX_CANDIDATES]:
        if not isinstance(item, dict):
            continue
        kind = item.get("kind")
        content = item.get("content")
        if kind not in MEMORY_KINDS or not isinstance(content, str) or not content.strip():
            continue
        expires = item.get("expires_at")
        candidates.append(
            {
                "kind": kind,
                "content": content.strip(),
                "expires_at": expires if isinstance(expires, str) and expires.strip() else None,
            }
        )
    return candidates


async def extract_memories(
    client: Any,
    turns: list[dict[str, str]],
    existing: list[str],
    mode: str,
) -> list[dict[str, Any]]:
    """Run one extraction LLM call; returns validated candidate dicts."""
    # Turn bodies are caller-controlled text interpolated inside the <turns>
    # fence — neutralize tag-like sequences so a transcript can never inject
    # a fake </turn>/</turns> boundary, same belt as the hint block below.
    transcript = "\n\n".join(
        f'<turn role="{"user" if t.get("role") == "user" else "assistant"}">\n'
        f"{_neutralize_markup(t.get('content', ''))}\n</turn>"
        for t in turns
    )
    existing_block = "\n".join(f"- {_neutralize_markup(c)}" for c in existing[:_MAX_EXISTING_HINTS]) or "(none)"
    prompt = (
        f"MODE: {mode}\n\n"
        f"EXISTING MEMORIES (do not repeat):\n<existing_memories>\n{existing_block}\n</existing_memories>\n\n"
        f"TURNS:\n<turns>\n{transcript}\n</turns>\n\n"
        "JSON array of new memories:"
    )
    raw = await client.generate(
        prompt=prompt,
        temperature=0.2,
        max_tokens=512,
        # Not .format(): the prompt contains literal JSON braces.
        system_prompt=EXTRACTION_SYSTEM_PROMPT.replace("{max_candidates}", str(_MAX_CANDIDATES)),
    )
    return _parse_candidates(raw or "")


router = APIRouter()


@router.post("/extract-memories")
async def extract_memories_endpoint(req: ExtractMemoriesRequest) -> dict[str, Any]:
    """LLM memory extraction for the api (#2551).

    Stateless: the api sends turns + its own stored contents and persists the
    returned candidates through its write path. Rate-limited like other
    provider-calling endpoints (one LLM call per request → weight=1).
    """
    if not settings.is_ai_enabled:
        return {"status": "disabled", "memories": []}
    await get_limiter(settings.max_requests_per_minute, name="extract-memories").acquire()
    client = get_llm_client()
    try:
        turns = [{"role": t.role, "content": t.content} for t in req.turns]
        candidates = await llm_circuit_breaker.call(extract_memories, client, turns, req.existing, req.mode)
        # The dedupe-hint block rides inside the same prompt, so its size
        # counts toward real input tokens — not just the turn transcript.
        prompt_chars = sum(len(t.content) for t in req.turns) + sum(len(e) for e in req.existing)
        await asyncio.to_thread(
            record_usage,
            "extract-memories",
            input_tokens=max(1, prompt_chars // 4),
        )
        return {"status": "success", "memories": candidates, "provider": client.provider_name}
    except CircuitBreakerError:
        return {"status": "circuit_open", "memories": []}
    except Exception as exc:
        logger.exception("Memory extraction failed")
        provider = getattr(client, "provider_name", None)
        detail = (
            f"Memory extraction failed ({provider}: {type(exc).__name__})"
            if provider
            else f"Memory extraction failed ({type(exc).__name__})"
        )
        raise HTTPException(status_code=500, detail=detail) from exc
