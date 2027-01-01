# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Managed vault notes for Learning Paths (#2717, epic #2713).

Every concept node owns exactly one Joidy-managed note inside the user's
vault — created lazily on the first ``POST /learn/concepts/{id}/open`` (or
any study mutation) and regenerated inside ``<!-- joidy:begin/end -->``
sections on every state change. The note is *exclusively* managed: an
external user note is never linked into a concept, and
``_write_generated_note``'s collision guard means a non-Joidy file sitting
at the target path is never clobbered.

Folder layout — a DAG → tree projection (primary-parent rule):

    <vault_learn_folder>/<path-slug>/<ancestor-chain>/<concept-slug>.md
    <vault_learn_folder>/<path-slug>/_index.md

A concept's folder derives from its *primary parent* — the prerequisite
with the lowest ``sort_order`` (ties: lowest id) — plus one level; root
concepts (no prerequisites) sit directly at the path root. The chain is
recomputed on every sync, so an edge change on a custom path (or a
``vault_learn_folder`` rename) relocates the file on the next write via
``os.replace`` — user edits travel with the file and nobody renames
anything by hand.

The root folder is a DB-backed, per-user setting (``vault_learn_folder``
in ``system_config`` — the ``vault_templates_folder``/``vault_inbox_folder``
pattern, #2595 scoping), editable through ``POST /config`` with no
container restart. ``Aprendizaje`` is the default, consistent with the
other Spanish managed folders (``Objetivos``/``Diario``/``Habilidades``).

Both markers ride on every file: ``joidy_generated`` keeps the vault
watcher from importing learning notes as user notes (no note-count or XP
inflation, no fighting the debounced watcher — acceptance criterion),
while ``joidy_managed`` documents the user-editable contract of
``docs/vault-format.md``: Joidy owns the marked sections and the
frontmatter keys it controls; everything else in the file is the user's.
"""

from __future__ import annotations

import logging
import os
import re
from pathlib import Path
from typing import Any

from models.learn import Concept, ConceptProgress, LearningPath
from repositories import ConceptProgressRepository, ConceptRepository, ConfigRepository, scoped_config_key
from services.joidy_vault_writer import (
    _write_generated_note,
    get_vault_path,
    validate_managed_folder,
)
from services.locale_service import get_user_locale
from services.vault_paths import resolve_confined_source_path
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

# ``system_config`` key for the learn folder (#2717). DB-backed (not .env)
# so a rename applies immediately without container recreation.
LEARN_FOLDER_CONFIG_KEY = "vault_learn_folder"
DEFAULT_LEARN_FOLDER = "Aprendizaje"

# Per-path index note regenerated on every progress mutation (#2717).
INDEX_FILENAME = "_index.md"

# Defensive bound for the primary-parent walk. The DAG is acyclic by
# construction (seed validator + add_requirement both enforce it); the cap
# only guards the pathological case of a hand-edited edge table.
_MAX_CHAIN_DEPTH = 32

_STATE_VALUES = ("locked", "available", "mastered")

# Generated-note copy follows the user's UI locale at write time (#2571,
# same convention as ``joidy_vault_writer._VAULT_STRINGS``).
_LEARN_STRINGS: dict[str, dict[str, str]] = {
    "es": {
        "sec_overview": "## Resumen",
        "sec_prereqs": "### Prerequisitos",
        "sec_checklist": "## Checklist de estudio",
        "sec_progress": "## Progreso",
        "no_items": "- (sin items)",
        "state": "- Estado: **{state}**",
        "checklist_progress": "- Checklist: {done}/{total} ({pct}%)",
        "mastered_at": "- Completado: {value}",
        "not_mastered": "- Completado: —",
        "resets": "- Resets: {count}",
        "sec_concepts": "## Conceptos",
        "index_states": "- Estado: `{state}`",
    },
    "en": {
        "sec_overview": "## Summary",
        "sec_prereqs": "### Prerequisites",
        "sec_checklist": "## Study checklist",
        "sec_progress": "## Progress",
        "no_items": "- (no items)",
        "state": "- State: **{state}**",
        "checklist_progress": "- Checklist: {done}/{total} ({pct}%)",
        "mastered_at": "- Mastered: {value}",
        "not_mastered": "- Mastered: —",
        "resets": "- Resets: {count}",
        "sec_concepts": "## Concepts",
        "index_states": "- State: `{state}`",
    },
}


def _ls(locale: str) -> dict[str, str]:
    """Learn-note string catalog for ``locale`` (already normalized)."""
    return _LEARN_STRINGS.get(locale, _LEARN_STRINGS["es"])


class LearnFolderValidationError(ValueError):
    """Bad client input for the learn folder setting → 400."""


def _learn_config_key(user_id: int | None) -> str:
    """Per-user ``system_config`` key for the learn folder (#2595)."""
    return scoped_config_key(LEARN_FOLDER_CONFIG_KEY, user_id)


def get_learn_folder(db: Session, user_id: int | None = 1) -> str:
    """Configured learning-notes folder (vault-relative), default ``Aprendizaje``.

    A corrupted stored value can never reach the filesystem: it is
    re-validated on read and falls back to the default — loudly, via
    ``validate_managed_folder``'s warning log (#2481). Per-user key (#2595).
    """
    raw = ConfigRepository(db).get(_learn_config_key(user_id))
    return validate_managed_folder(raw, DEFAULT_LEARN_FOLDER)


def set_learn_folder(db: Session, raw_name: str, user_id: int | None = 1) -> dict[str, Any]:
    """Apply a new ``vault_learn_folder`` value.

    Empty resets to the default; an invalid name is rejected with
    ``LearnFolderValidationError`` — the same strict check POST /config
    applies to the env-backed managed folders. No rename/adopt matrix:
    each note re-derives (and physically moves to) its location on the
    next sync, so the user's only job is studying — never file moves.
    """
    clean = (raw_name or "").strip() or DEFAULT_LEARN_FOLDER
    if validate_managed_folder(clean, DEFAULT_LEARN_FOLDER) != clean:
        raise LearnFolderValidationError(
            "Invalid value for 'vault_learn_folder': folder must be a safe vault-relative path"
        )

    repo = ConfigRepository(db)
    old_rel = get_learn_folder(db, user_id)
    if clean == old_rel:
        return {"action": "unchanged", "folder": clean}

    repo.set(_learn_config_key(user_id), clean)
    db.commit()
    return {"action": "saved", "folder": clean, "previous": old_rel}


# ─── Folder derivation (primary-parent projection) ──────────────────────────


def _primary_parent(concept_id: int, prereqs: dict[int, list[Concept]]) -> Concept | None:
    """The prerequisite that owns ``concept_id``'s folder level.

    A DAG node can have several prerequisites; the tree projection picks a
    single deterministic primary parent — the earliest prerequisite in
    curriculum order (``sort_order``, then id) — so every concept lands on
    exactly one folder and the layout is stable across runs.
    """
    parents = prereqs.get(concept_id, [])
    if not parents:
        return None
    return min(parents, key=lambda c: (c.sort_order, c.id))


def _ancestor_chain(concept: Concept, prereqs: dict[int, list[Concept]]) -> list[Concept]:
    """Root-first primary-parent ancestors of ``concept`` (``[]`` for roots)."""
    chain: list[Concept] = []
    seen = {concept.id}
    current = concept
    while len(chain) < _MAX_CHAIN_DEPTH:
        primary = _primary_parent(current.id, prereqs)
        if primary is None or primary.id in seen:
            break
        seen.add(primary.id)
        chain.append(primary)
        current = primary
    chain.reverse()
    return chain


def concept_note_relpath(
    learn_folder: str,
    path: LearningPath,
    concept: Concept,
    prereqs: dict[int, list[Concept]],
) -> str:
    """Vault-relative path of ``concept``'s managed note.

    ``<learn>/<path-slug>/<root-ancestor>/…/<primary-parent>/<slug>.md`` —
    the path slug roots every concept of the curriculum, and each ancestor
    of the primary-parent chain adds one directory level.
    """
    dirs = [ancestor.slug for ancestor in _ancestor_chain(concept, prereqs)]
    return "/".join([learn_folder, path.slug, *dirs, f"{concept.slug}.md"])


def index_note_relpath(learn_folder: str, path: LearningPath) -> str:
    """Vault-relative path of the per-path ``_index.md``."""
    return "/".join([learn_folder, path.slug, INDEX_FILENAME])


# ─── Rendering ───────────────────────────────────────────────────────────────


def _safe_title(title: str | None) -> str:
    """Single-line heading text — a newline would break the generated H1."""
    return re.sub(r"\s+", " ", title or "").strip() or "Untitled"


def _safe_link_label(title: str | None) -> str:
    """A wikilink alias cannot carry ``[`` ``]`` or ``|`` — strip them."""
    return re.sub(r"[\[\]|]", "", title or "").strip() or "note"


def _wikilink(concept: Concept) -> str:
    """``[[slug|Title]]`` — the note filename is the concept slug."""
    return f"[[{concept.slug}|{_safe_link_label(concept.title)}]]"


def _resolve_note_abs(vault: Path, rel: str, user_id: int | None) -> str | None:
    """Confined absolute path for a vault-relative note path, or ``None``."""
    return resolve_confined_source_path(os.path.join(str(vault), rel), require_markdown=True, user_id=user_id)


def _existing_note_rel(
    vault: Path,
    concept: Concept,
    prereqs: dict[int, list[Concept]],
    progress_map: dict[int, ConceptProgress],
    learn_folder: str,
    path: LearningPath,
    user_id: int | None,
) -> str | None:
    """Vault-relative location where ``concept``'s note exists, if it does.

    The stored ``note_path`` wins (it reflects where the file actually was
    written, across folder renames); the freshly derived path is the
    fallback for files materialized before a config/edge change.
    """
    prog = progress_map.get(concept.id)
    if prog is not None and prog.note_path:
        resolved = _resolve_note_abs(vault, prog.note_path, user_id)
        if resolved is not None and os.path.isfile(resolved):
            return prog.note_path
    derived = concept_note_relpath(learn_folder, path, concept, prereqs)
    resolved = _resolve_note_abs(vault, derived, user_id)
    if resolved is not None and os.path.isfile(resolved):
        return derived
    return None


def _note_sections(
    concept: Concept,
    prog: ConceptProgress | None,
    prereqs: dict[int, list[Concept]],
    existing_notes: dict[int, bool],
    S: dict[str, str],
) -> dict[str, str]:
    """The managed sections of one concept note.

    ``existing_notes[cid]`` tells whether concept ``cid`` already has a
    note on disk — prerequisite wikilinks are emitted only for notes that
    exist (#2717 spec), so the vault never grows dangling link spam.
    """
    overview_lines = [S["sec_overview"], ""]
    if concept.summary:
        overview_lines.extend([concept.summary.strip(), ""])
    parents = sorted(prereqs.get(concept.id, []), key=lambda c: (c.sort_order, c.id))
    linked = [p for p in parents if existing_notes.get(p.id)]
    if linked:
        overview_lines.extend([S["sec_prereqs"], "", *[f"- {_wikilink(p)}" for p in linked]])
    overview = "\n".join(overview_lines).rstrip()

    items = concept.study_items or []
    done = set(prog.done_items or []) if prog else set()
    if items:
        checklist_lines = [f"- [{'x' if i in done else ' '}] {item}" for i, item in enumerate(items)]
    else:
        checklist_lines = [S["no_items"]]
    checklist = "\n".join([S["sec_checklist"], "", *checklist_lines])

    total = len(items)
    pct = round(100 * len(done) / total) if total else 0
    state = prog.state if prog and prog.state in _STATE_VALUES else "available"
    mastered_line = (
        S["mastered_at"].format(value=prog.mastered_at.isoformat()) if prog and prog.mastered_at else S["not_mastered"]
    )
    progress = "\n".join(
        [
            S["sec_progress"],
            "",
            S["state"].format(state=state),
            S["checklist_progress"].format(done=len(done), total=total, pct=pct),
            mastered_line,
            S["resets"].format(count=prog.reset_count if prog else 0),
        ]
    )
    return {"overview": overview, "checklist": checklist, "progress": progress}


def _note_frontmatter(concept: Concept, prog: ConceptProgress | None, path: LearningPath) -> dict[str, Any]:
    items = concept.study_items or []
    done = len(prog.done_items or []) if prog else 0
    return {
        "joidy_generated": True,
        "joidy_managed": True,
        "concept_id": concept.id,
        "path": path.slug,
        "state": prog.state if prog else "available",
        "progress_pct": round(100 * done / len(items)) if items else 0,
    }


# ─── Sync entry points ───────────────────────────────────────────────────────


def _load_path_context(
    db: Session, path_id: int, user_id: int
) -> tuple[list[Concept], dict[int, list[Concept]], dict[int, ConceptProgress]]:
    """Concepts + prerequisite map (as ORM objects) + user progress, 3 queries."""
    repo = ConceptRepository(db)
    concepts = repo.list_by_path(path_id)
    edges = repo.list_edges(path_id)
    by_id = {c.id: c for c in concepts}
    prereqs: dict[int, list[Concept]] = {}
    for cid, pid in edges:
        parent = by_id.get(pid)
        if parent is not None:
            prereqs.setdefault(cid, []).append(parent)
    referenced = list(by_id)
    progress_map = ConceptProgressRepository(db).get_many(user_id, referenced)
    return concepts, prereqs, progress_map


def sync_concept_note(
    db: Session,
    user_id: int,
    concept: Concept,
    prog: ConceptProgress | None,
    path: LearningPath | None = None,
) -> str | None:
    """Materialize/refresh ``concept``'s managed note + the path index.

    Returns the vault-relative note path on success, ``None`` when no vault
    is reachable or confinement refuses the target. Never raises for vault
    problems — callers treat note sync as best-effort side output.

    Move semantics: when the stored ``note_path`` no longer matches the
    derived location (folder rename, primary-parent change), the existing
    file is relocated with ``os.replace`` so user edits survive, then the
    managed sections regenerate in place.
    """
    vault = get_vault_path(user_id)
    if vault is None:
        return None
    if path is None:
        path = db.get(LearningPath, concept.path_id)
        if path is None:  # pragma: no cover — FK makes this unreachable
            return None

    concepts, prereqs, progress_map = _load_path_context(db, path.id, user_id)
    learn_folder = get_learn_folder(db, user_id)
    S = _ls(get_user_locale(db, user_id))
    rel = concept_note_relpath(learn_folder, path, concept, prereqs)

    # Move-on-rederive: relocate a note written under a previous derived
    # path (config rename or edge change) so its user content travels.
    if prog is not None and prog.note_path and prog.note_path != rel:
        old_abs = _resolve_note_abs(vault, prog.note_path, user_id)
        new_abs = _resolve_note_abs(vault, rel, user_id)
        if old_abs and new_abs and os.path.isfile(old_abs) and old_abs != new_abs:
            try:
                Path(new_abs).parent.mkdir(parents=True, exist_ok=True)
                os.replace(old_abs, new_abs)
            except OSError:
                logger.warning("Could not relocate learn note %s -> %s", prog.note_path, rel)

    resolved = _resolve_note_abs(vault, rel, user_id)
    if resolved is None:
        logger.warning("Refusing learn note outside confinement: %s", rel)
        return None
    filepath = Path(resolved)
    try:
        filepath.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        logger.warning("Could not create learn note folder for %s", rel)
        return None

    existing_notes = {
        c.id: bool(_existing_note_rel(vault, c, prereqs, progress_map, learn_folder, path, user_id))
        for c in prereqs.get(concept.id, [])
    }
    written = _write_generated_note(
        filepath,
        title=_safe_title(concept.title),
        frontmatter=_note_frontmatter(concept, prog, path),
        sections=_note_sections(concept, prog, prereqs, existing_notes, S),
    )
    if not written:
        return None
    if prog is not None:
        prog.note_path = rel
    sync_path_index(
        db,
        user_id,
        path,
        concepts=concepts,
        prereqs=prereqs,
        progress_map=progress_map,
        learn_folder=learn_folder,
        vault=vault,
    )
    return rel


def sync_path_index(
    db: Session,
    user_id: int,
    path: LearningPath,
    *,
    concepts: list[Concept] | None = None,
    prereqs: dict[int, list[Concept]] | None = None,
    progress_map: dict[int, ConceptProgress] | None = None,
    learn_folder: str | None = None,
    vault: Path | None = None,
) -> str | None:
    """Regenerate ``<learn>/<path>/_index.md`` — one index note per path.

    Lists every concept of the path with its per-user effective state,
    indented by primary-parent depth so the tree mirrors the folder
    layout; wikilinks are emitted only for concepts whose note exists on
    disk. Machine-owned inside a ``concepts`` section — user text outside
    the markers is preserved on regeneration.
    """
    if vault is None:
        vault = get_vault_path(user_id)
        if vault is None:
            return None
    if concepts is None or prereqs is None or progress_map is None:
        concepts, prereqs, progress_map = _load_path_context(db, path.id, user_id)
    if learn_folder is None:
        learn_folder = get_learn_folder(db, user_id)

    # Lazy import — learn_service already imports this module, so a
    # top-level dependency would be circular.
    from services import learn_service

    S = _ls(get_user_locale(db, user_id))
    existing = {
        c.id: bool(_existing_note_rel(vault, c, prereqs, progress_map, learn_folder, path, user_id)) for c in concepts
    }
    lines = [S["sec_concepts"], ""]
    for concept in concepts:
        prereq_ids = [p.id for p in prereqs.get(concept.id, [])]
        state = learn_service.effective_state(concept.id, prereq_ids, progress_map)
        depth = len(_ancestor_chain(concept, prereqs))
        label = _wikilink(concept) if existing.get(concept.id) else _safe_title(concept.title)
        mark = "x" if state == "mastered" else " "
        lines.append(f"{'  ' * depth}- [{mark}] {label} — `{state}`")

    rel = index_note_relpath(learn_folder, path)
    resolved = _resolve_note_abs(vault, rel, user_id)
    if resolved is None:
        logger.warning("Refusing learn index outside confinement: %s", rel)
        return None
    filepath = Path(resolved)
    try:
        filepath.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        logger.warning("Could not create learn index folder for %s", rel)
        return None
    written = _write_generated_note(
        filepath,
        title=_safe_title(path.title),
        frontmatter={
            "joidy_generated": True,
            "joidy_managed": True,
            "path": path.slug,
            "path_id": path.id,
        },
        sections={"concepts": "\n".join(lines)},
    )
    return rel if written else None


__all__ = [
    "DEFAULT_LEARN_FOLDER",
    "INDEX_FILENAME",
    "LEARN_FOLDER_CONFIG_KEY",
    "LearnFolderValidationError",
    "concept_note_relpath",
    "get_learn_folder",
    "index_note_relpath",
    "set_learn_folder",
    "sync_concept_note",
    "sync_path_index",
]
