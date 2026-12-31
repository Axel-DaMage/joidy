# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Agent documentation corpus (#2550, epic #2548).

Serves the bundled agent docs — skill packs, ``docs/*.md``, ADRs and
``AGENTS.md`` — to the AI agent (#2549) and to user-facing clients.

The corpus lives in ``api/agent_docs/``, a **generated** bundle produced and
verified by ``scripts/check_agent_skills.py`` (``--update`` regenerates it;
the docs-check CI job fails when it drifts from the canonical sources:
``ai-service/skills/packs/*.md``, ``docs/**/*.md``, ``AGENTS.md``). Bundling
into the api image is what makes the corpus reachable on every install
channel — the api container does not mount the repo checkout.

Auth: registered in ``main.py`` with ``get_current_user_or_internal``, so the
agent loop reaches it with ``Authorization: Bearer <INTERNAL_API_TOKEN>``
exactly like the worker does.

The manifest is the allowlist: a document can only be fetched by an ``id``
that the generated manifest declares, so no filesystem path ever crosses the
API surface.
"""

import json
import logging
from pathlib import Path
from typing import Annotated, Any, Literal, cast

from fastapi import APIRouter, HTTPException, Query, Response, status

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/agent", tags=["agent"])

BUNDLE_ROOT = Path(__file__).resolve().parent.parent / "agent_docs"
_MANIFEST_PATH = BUNDLE_ROOT / "manifest.json"


def _load_manifest() -> dict[str, Any]:
    """Parse the bundle manifest. Missing/corrupt → 503 (honest failure)."""
    try:
        data: Any = json.loads(_MANIFEST_PATH.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="agent docs bundle is not installed (run scripts/check_agent_skills.py --update)",
        ) from exc
    except (OSError, json.JSONDecodeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="agent docs bundle manifest is unreadable",
        ) from exc
    if not isinstance(data, dict):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="agent docs bundle manifest is unreadable",
        )
    return cast(dict[str, Any], data)


def _entry_index(manifest: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {str(e.get("id")): e for e in manifest.get("entries", []) if isinstance(e, dict)}


def _resolve_bundle_file(entry: dict[str, Any]) -> Path:
    """Resolve a manifest entry to a file strictly inside the bundle root.

    The manifest itself is generated, but defense in depth is cheap: confine
    with realpath + commonpath, reject non-``.md`` targets — same discipline
    as ``services/vault_paths.resolve_confined_source_path``.
    """
    rel = str(entry.get("path", ""))
    root = BUNDLE_ROOT.resolve()
    resolved = (root / rel).resolve()
    try:
        resolved.relative_to(root)
    except ValueError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="document not found") from exc
    if resolved.suffix != ".md" or not resolved.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="document not found")
    return resolved


@router.get("/docs")
def list_agent_docs(kind: Literal["skill", "doc", "adr", "root"] | None = None) -> dict[str, Any]:
    """Index of every document the agent can retrieve, optionally filtered."""
    manifest = _load_manifest()
    entries = manifest.get("entries", [])
    if kind is not None:
        entries = [e for e in entries if e.get("kind") == kind]
    return {"format": manifest.get("format"), "count": len(entries), "entries": entries}


@router.get("/skills")
def list_agent_skills() -> dict[str, Any]:
    """The skill-pack index — the injection/registry surface for #2549."""
    manifest = _load_manifest()
    entries = [e for e in manifest.get("entries", []) if e.get("kind") == "skill"]
    return {"format": manifest.get("format"), "count": len(entries), "entries": entries}


@router.get("/docs/{doc_id:path}", response_model=None)
def get_agent_doc(
    doc_id: str,
    format: Annotated[Literal["json", "raw"], Query()] = "json",
) -> Any:
    """Fetch one document by manifest id (e.g. ``skills/obsidian-vault``).

    ``?format=raw`` returns the Markdown body as ``text/markdown`` — the shape
    a prompt-injection call site wants; the default JSON envelope carries the
    manifest metadata plus the content.
    """
    manifest = _load_manifest()
    entry = _entry_index(manifest).get(doc_id.removesuffix(".md"))
    if entry is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="document not found")
    path = _resolve_bundle_file(entry)
    try:
        content = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="document not found") from exc
    if format == "raw":
        return Response(content=content, media_type="text/markdown; charset=utf-8")
    return {
        "id": entry["id"],
        "kind": entry.get("kind"),
        "path": entry.get("path"),
        "source": entry.get("source"),
        "sha256": entry.get("sha256"),
        "content": content,
    }
