"""Learning Paths domain service — catalog reads, progress state machine and
the mastery unlock engine (#2716, epic #2713).

State machine — ``locked → available → mastered`` (``models.learn``):

- A concept with **no** ``ConceptProgress`` row can never be ``mastered``;
  it derives ``available`` iff every prerequisite has a *mastered* progress
  row for the user, else ``locked``. Concepts without prerequisites are
  therefore always available — they are the frontier.
- ``mastered`` is sticky: only an explicit ``reset`` un-masters a concept,
  never a prerequisite change (a learner keeps earned mastery even when a
  dependency is reset).
- ``ConceptProgress.state`` is the denormalized mirror of
  :func:`effective_state`, refreshed in batch by
  :func:`refresh_availability` after every mutation that can change it
  (master/reset, edge additions, concept deletes). Checklist edits
  (``done_items``) never change state.

``progress_pct`` convention (documented per #2716's spec): per concept it is
``round(100 * done / total)`` over the ``study_items`` checklist — ``0`` when
the checklist is empty. Per path it is ``round(100 * mastered / total)``
over the concept count. The two are deliberately *not* blended: checklist
fraction measures effort inside a concept, mastery fraction measures
coverage across the path.

Edges are intra-path by construction (the seed validator and
:func:`add_requirement` both enforce it); readers still tolerate a stray
cross-path edge by loading progress for every referenced id, so one can
never crash or mis-derive a state.

Errors are transport-agnostic ``DomainError`` subclasses (#2049):
``ResourceNotFoundError`` → 404, ``ValidationError`` → 400,
``ConflictError`` → 409, ``ForbiddenError`` → 403.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from models.focus import FOCUS_COMPLETED, FocusSession
from models.gamification import XPEvent
from models.learn import Concept, ConceptProgress, LearningPath
from models.note import Note
from repositories import ConceptProgressRepository, ConceptRepository, LearningPathRepository
from services import learn_vault_service
from services.exceptions import (
    ConflictError,
    ForbiddenError,
    ResourceNotFoundError,
    ValidationError,
)
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

if TYPE_CHECKING:
    from collections.abc import Iterable

    from services.gamification_engine import GamificationResult
logger = logging.getLogger(__name__)

# Same shape the seed validator enforces on slugs (lowercase kebab-case,
# leading alphanumeric) so API-authored content validates identically.
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")

MAX_SLUG_LENGTH = 100
MAX_CONCEPT_SLUG_LENGTH = 150
MAX_STUDY_ITEMS = 200


def _slugify(title: str) -> str:
    """Derive a kebab-case slug candidate from a title (may be empty)."""
    return re.sub(r"-+", "-", re.sub(r"[^a-z0-9]+", "-", title.lower())).strip("-")


def _require_slug(raw: str | None, *, title: str, max_length: int, what: str) -> str:
    """Validate an explicit slug or derive one from ``title``."""
    slug = (raw or "").strip() or _slugify(title)
    if not slug or len(slug) > max_length or not SLUG_RE.match(slug):
        raise ValidationError(
            f"Invalid {what} slug {slug!r} — expected lowercase kebab-case "
            f"(≤{max_length} chars); provide one explicitly"
        )
    return slug


# ─── Unlock engine ───────────────────────────────────────────────────────────


def _prereqs_mastered(prereq_ids: Iterable[int], progress_map: dict[int, ConceptProgress]) -> bool:
    """True iff every prerequisite has a *mastered* progress row.

    A concept without a progress row is never mastered — absence is not
    mastery (the lazy-materialization contract).
    """
    for pid in prereq_ids:
        prog = progress_map.get(pid)
        if prog is None or prog.state != "mastered":
            return False
    return True


def effective_state(
    concept_id: int,
    prereq_ids: list[int],
    progress_map: dict[int, ConceptProgress],
) -> str:
    """Derive the caller's effective state for one concept.

    ``mastered`` iff the progress row says so (sticky, per the state machine);
    else ``available`` iff every prerequisite is mastered; else ``locked``.
    """
    prog = progress_map.get(concept_id)
    if prog is not None and prog.state == "mastered":
        return "mastered"
    return "available" if _prereqs_mastered(prereq_ids, progress_map) else "locked"


def refresh_availability(db: Session, user_id: int, path_id: int) -> None:
    """Recompute denormalized ``state`` for the user's progress rows in a path.

    ``mastered`` rows are left alone (mastery is sticky); every other row is
    recomputed as ``available`` iff its prerequisites are mastered, else
    ``locked``. Loads concepts, edges and progress once and mutates in memory
    so the caller pays one flush. Called after master/reset, edge additions
    and concept deletes — the only operations that can shift availability.
    """
    concept_repo = ConceptRepository(db)
    concepts = concept_repo.list_by_path(path_id)
    edges = concept_repo.list_edges(path_id)

    # Load progress for every referenced id — a hypothetical cross-path edge
    # would otherwise mis-derive its foreign prerequisite as unmastered.
    referenced = {c.id for c in concepts}
    for cid, pid in edges:
        referenced.add(cid)
        referenced.add(pid)
    progress_map = ConceptProgressRepository(db).get_many(user_id, list(referenced))

    prereqs: dict[int, list[int]] = {}
    for cid, pid in edges:
        prereqs.setdefault(cid, []).append(pid)

    for concept in concepts:
        prog = progress_map.get(concept.id)
        if prog is None or prog.state == "mastered":
            continue
        new_state = "available" if _prereqs_mastered(prereqs.get(concept.id, []), progress_map) else "locked"
        if prog.state != new_state:
            prog.state = new_state
    db.flush()


# ─── Serialization ───────────────────────────────────────────────────────────


def _progress_pct(done_items: list | None, study_items: list | None) -> int:
    """Checklist fraction — see the module docstring for the convention."""
    total = len(study_items or [])
    if not total:
        return 0
    return round(100 * len(done_items or []) / total)


def _path_summary(
    path: LearningPath,
    concepts: list[Concept],
    prereqs: dict[int, list[int]],
    progress_map: dict[int, ConceptProgress],
) -> dict[str, Any]:
    states = [effective_state(c.id, prereqs.get(c.id, []), progress_map) for c in concepts]
    total = len(states)
    mastered = sum(1 for s in states if s == "mastered")
    return {
        "id": path.id,
        "slug": path.slug,
        "title": path.title,
        "domain": path.domain,
        "icon": path.icon,
        "description": path.description,
        "sort_order": path.sort_order,
        "is_custom": not path.is_system,
        "total_concepts": total,
        "mastered_count": mastered,
        "available_count": sum(1 for s in states if s == "available"),
        # Path pct = mastered fraction of the concept count (0 on empty paths).
        "progress_pct": round(100 * mastered / total) if total else 0,
    }


def _concept_node(
    concept: Concept,
    prereqs: dict[int, list[int]],
    progress_map: dict[int, ConceptProgress],
) -> dict[str, Any]:
    """Compact graph-node payload — no checklist content."""
    prog = progress_map.get(concept.id)
    items = concept.study_items or []
    done = sorted(prog.done_items or []) if prog else []
    return {
        "id": concept.id,
        "slug": concept.slug,
        "title": concept.title,
        "summary": concept.summary,
        "state": effective_state(concept.id, prereqs.get(concept.id, []), progress_map),
        "progress_pct": _progress_pct(done, items),
        "done_items": done,
        "total_items": len(items),
        "is_custom": not concept.is_system,
    }


def _concept_detail(
    concept: Concept,
    prereqs: dict[int, list[int]],
    progress_map: dict[int, ConceptProgress],
) -> dict[str, Any]:
    """Full concept payload — checklist + progress bookkeeping."""
    node = _concept_node(concept, prereqs, progress_map)
    prog = progress_map.get(concept.id)
    node.update(
        {
            "path_id": concept.path_id,
            "sort_order": concept.sort_order,
            "study_items": concept.study_items or [],
            "prerequisite_ids": sorted(prereqs.get(concept.id, [])),
            # Vault-relative managed-note path, populated lazily by the
            # first open/study mutation (#2717) — null until then.
            "note_path": prog.note_path if prog else None,
            "mastered_at": prog.mastered_at.isoformat() if prog and prog.mastered_at else None,
            "reset_count": prog.reset_count if prog else 0,
        }
    )
    return node


# ─── Catalog loading (O(1) in catalog size: one query per table) ─────────────


def _prereq_index(edges: list[tuple[int, int]]) -> dict[int, list[int]]:
    prereqs: dict[int, list[int]] = {}
    for cid, pid in edges:
        prereqs.setdefault(cid, []).append(pid)
    return prereqs


def _load_catalog(
    db: Session, user_id: int
) -> tuple[list[LearningPath], list[Concept], dict[int, list[int]], dict[int, ConceptProgress]]:
    """Visible paths + their concepts/edges/progress in exactly 4 queries."""
    path_repo = LearningPathRepository(db)
    concept_repo = ConceptRepository(db)
    paths = path_repo.list_visible(user_id)
    path_ids = [p.id for p in paths]
    concepts = concept_repo.list_by_paths(path_ids)
    edges = concept_repo.list_edges_for_paths(path_ids)
    referenced = {c.id for c in concepts}
    for cid, pid in edges:
        referenced.add(cid)
        referenced.add(pid)
    progress_map = ConceptProgressRepository(db).get_many(user_id, list(referenced))
    return paths, concepts, _prereq_index(edges), progress_map


def _load_path_graph(
    db: Session, path: LearningPath, user_id: int
) -> tuple[list[Concept], dict[int, list[int]], dict[int, ConceptProgress]]:
    """Concepts/edges/progress for one path in exactly 3 queries."""
    concept_repo = ConceptRepository(db)
    concepts = concept_repo.list_by_path(path.id)
    edges = concept_repo.list_edges(path.id)
    referenced = {c.id for c in concepts}
    for cid, pid in edges:
        referenced.add(cid)
        referenced.add(pid)
    progress_map = ConceptProgressRepository(db).get_many(user_id, list(referenced))
    return concepts, _prereq_index(edges), progress_map


def _get_visible_path_by_slug(db: Session, user_id: int, slug: str) -> LearningPath:
    path = LearningPathRepository(db).get_by_slug(slug)
    if path is None or (path.user_id is not None and path.user_id != user_id):
        raise ResourceNotFoundError("Learning path not found")
    return path


def _get_visible_concept(db: Session, user_id: int, concept_id: int) -> Concept:
    """Catalog or own-path concept — anything else is a 404, not a 403."""
    concept = db.get(Concept, concept_id)
    if concept is None:
        raise ResourceNotFoundError("Concept not found")
    path = db.get(LearningPath, concept.path_id)
    if path is None or (path.user_id is not None and path.user_id != user_id):
        raise ResourceNotFoundError("Concept not found")
    return concept


def _get_owned_path(db: Session, user_id: int, path_id: int) -> LearningPath:
    """Path the caller may mutate: 404 outside their scope, 403 for catalog."""
    path = db.get(LearningPath, path_id)
    if path is None or (path.user_id is not None and path.user_id != user_id):
        raise ResourceNotFoundError("Learning path not found")
    if path.user_id is None:
        raise ForbiddenError("System catalog paths are read-only")
    return path


def _get_owned_concept(db: Session, user_id: int, concept_id: int) -> Concept:
    """Concept the caller may mutate — its parent path must be theirs."""
    concept = db.get(Concept, concept_id)
    if concept is None:
        raise ResourceNotFoundError("Concept not found")
    path = db.get(LearningPath, concept.path_id)
    if path is None or (path.user_id is not None and path.user_id != user_id):
        raise ResourceNotFoundError("Concept not found")
    if path.user_id is None:
        raise ForbiddenError("System catalog concepts are read-only")
    return concept


def _concept_with_context(db: Session, user_id: int, concept: Concept) -> dict[str, Any]:
    """Detail payload for one concept — loads its path graph context once."""
    concepts, prereqs, progress_map = _load_path_graph(db, _path_of(db, concept), user_id)
    del concepts  # the caller already holds the ORM row
    return _concept_detail(concept, prereqs, progress_map)


def _path_of(db: Session, concept: Concept) -> LearningPath:
    path = db.get(LearningPath, concept.path_id)
    if path is None:  # pragma: no cover — FK makes this unreachable
        raise ResourceNotFoundError("Learning path not found")
    return path


# ─── Read payloads ───────────────────────────────────────────────────────────


def list_path_summaries(db: Session, user_id: int) -> list[dict[str, Any]]:
    """GET /learn/paths — every visible path with aggregate progress."""
    paths, concepts, prereqs, progress_map = _load_catalog(db, user_id)
    by_path: dict[int, list[Concept]] = {}
    for concept in concepts:
        by_path.setdefault(concept.path_id, []).append(concept)
    return [_path_summary(p, by_path.get(p.id, []), prereqs, progress_map) for p in paths]


def get_path_detail(db: Session, user_id: int, slug: str) -> dict[str, Any]:
    """GET /learn/paths/{slug} — path metadata + per-concept effective state."""
    path = _get_visible_path_by_slug(db, user_id, slug)
    concepts, prereqs, progress_map = _load_path_graph(db, path, user_id)
    detail = _path_summary(path, concepts, prereqs, progress_map)
    detail["concepts"] = [_concept_detail(c, prereqs, progress_map) for c in concepts]
    return detail


def get_path_graph(db: Session, user_id: int, slug: str) -> dict[str, Any]:
    """GET /learn/paths/{slug}/graph — nodes/edges for the canvas.

    Edge direction: ``source`` is the dependent concept, ``target`` the
    prerequisite it requires — i.e. ``source`` cannot unlock before
    ``target`` is mastered.
    """
    path = _get_visible_path_by_slug(db, user_id, slug)
    concepts, prereqs, progress_map = _load_path_graph(db, path, user_id)
    nodes = [_concept_node(c, prereqs, progress_map) for c in concepts]
    edges = [{"source": cid, "target": pid} for cid, pids in prereqs.items() for pid in pids]
    return {"path": _path_summary(path, concepts, prereqs, progress_map), "nodes": nodes, "edges": edges}


def get_global_graph(db: Session, user_id: int) -> dict[str, Any]:
    """GET /learn/graph — cheap catalog-wide overview.

    Per-path aggregates plus rolled-up totals only; the full node/edge graph
    stays per-path (``/learn/paths/{slug}/graph``) so this stays O(1) in
    queries and light on the wire.
    """
    summaries = list_path_summaries(db, user_id)
    return {
        "paths": summaries,
        "totals": {
            "paths": len(summaries),
            "concepts": sum(p["total_concepts"] for p in summaries),
            "mastered": sum(p["mastered_count"] for p in summaries),
            "available": sum(p["available_count"] for p in summaries),
        },
    }


def get_frontier(db: Session, user_id: int, limit: int) -> list[dict[str, Any]]:
    """GET /learn/next — the user's study frontier.

    Every concept whose effective state is ``available`` across all visible
    paths, ordered by path ``sort_order`` then concept ``sort_order``.
    """
    paths, concepts, prereqs, progress_map = _load_catalog(db, user_id)
    path_by_id = {p.id: p for p in paths}
    available = [c for c in concepts if effective_state(c.id, prereqs.get(c.id, []), progress_map) == "available"]
    available.sort(key=lambda c: (path_by_id[c.path_id].sort_order, c.sort_order, c.id))
    return [
        {
            **_concept_node(c, prereqs, progress_map),
            "path_slug": path_by_id[c.path_id].slug,
            "path_title": path_by_id[c.path_id].title,
        }
        for c in available[:limit]
    ]


# ─── Progress & study mutations ──────────────────────────────────────────────


def _sync_vault_note(db: Session, user_id: int, concept: Concept, prog: ConceptProgress | None) -> None:
    """Best-effort managed-note + index sync (#2717).

    Every study-facing mutation refreshes the concept's vault note (or
    materializes it lazily) so the file's managed sections mirror the row.
    A missing/readonly vault must never fail the API call — the failure is
    logged and ``note_path`` simply stays unset.
    """
    try:
        learn_vault_service.sync_concept_note(db, user_id, concept, prog)
    except Exception:
        logger.warning("Learn vault note sync failed for concept %s", concept.id, exc_info=True)


def _sync_vault_index(db: Session, user_id: int, concept: Concept) -> None:
    """Index-only refresh for mutations that leave no concept to write."""
    try:
        path = db.get(LearningPath, concept.path_id)
        if path is not None:
            learn_vault_service.sync_path_index(db, user_id, path)
    except Exception:
        logger.warning("Learn vault index sync failed for concept %s", concept.id, exc_info=True)


def _get_or_create_progress(db: Session, user_id: int, concept_id: int, state: str) -> ConceptProgress:
    """Materialize the progress row exactly once (race-safe insert).

    Mirrors ``StreakRecordRepository.get_or_create_today``: the INSERT runs
    in a SAVEPOINT so a losing concurrent insert is translated into re-reading
    the winner under the ``uq_concept_progress_user_concept`` backstop.
    """
    repo = ConceptProgressRepository(db)
    prog = repo.get_for(user_id, concept_id)
    if prog is not None:
        return prog
    prog = ConceptProgress(user_id=user_id, concept_id=concept_id, state=state)
    try:
        with db.begin_nested():
            db.add(prog)
            db.flush()
    except IntegrityError:
        if prog in db:
            db.expunge(prog)
        winner = repo.get_for(user_id, concept_id)
        if winner is None:
            raise
        return winner
    return prog


def open_concept(db: Session, user_id: int, concept_id: int) -> dict[str, Any]:
    """POST …/open — idempotent materialization + checklist detail."""
    concept = _get_visible_concept(db, user_id, concept_id)
    prereqs = _prereq_index(ConceptRepository(db).list_edges(concept.path_id))
    progress_map = ConceptProgressRepository(db).get_many(user_id, [concept_id, *prereqs.get(concept_id, [])])
    state = effective_state(concept_id, prereqs.get(concept_id, []), progress_map)
    prog = _get_or_create_progress(db, user_id, concept_id, state)
    # Keep the denormalized state honest on first touch — the row may have
    # been materialized before a prerequisite was mastered.
    if prog.state != "mastered" and prog.state != state:
        prog.state = state
    progress_map[concept_id] = prog
    _sync_vault_note(db, user_id, concept, prog)
    db.commit()
    return _concept_detail(concept, prereqs, progress_map)


def set_done_items(db: Session, user_id: int, concept_id: int, done: list[int]) -> dict[str, Any]:
    """PUT …/items — persist checked ``study_items`` indices.

    Allowed on ``available`` and ``mastered`` (re-checking post-mastery is
    harmless); ``locked`` concepts reject with 409 — their state must be
    earned through prerequisites first.
    """
    concept = _get_visible_concept(db, user_id, concept_id)
    prereqs = _prereq_index(ConceptRepository(db).list_edges(concept.path_id))
    progress_map = ConceptProgressRepository(db).get_many(user_id, [concept_id, *prereqs.get(concept_id, [])])
    state = effective_state(concept_id, prereqs.get(concept_id, []), progress_map)
    if state == "locked":
        raise ConflictError("Concept is locked — master its prerequisites first")
    items = concept.study_items or []
    unique = sorted(set(done))
    if unique and (unique[0] < 0 or unique[-1] >= len(items)):
        raise ValidationError(f"Item indices must be within [0, {len(items)}) for this checklist")
    prog = _get_or_create_progress(db, user_id, concept_id, state)
    prog.done_items = unique
    if prog.state != "mastered" and prog.state != state:
        prog.state = state
    progress_map[concept_id] = prog
    _sync_vault_note(db, user_id, concept, prog)
    db.commit()
    return _concept_detail(concept, prereqs, progress_map)


# ─── Gamification (XP economy #1828 + achievements #1320) ────────────────────
#
# Mastery XP is evidence-scaled, never flat (#2720): completing a concept is
# always allowed — the system never gates the action — but the award scales
# with *server-verifiable* study evidence:
#
# - ``concept_progress.done_items`` — the persisted study checklist state;
# - concept-linked focus sessions — ``FocusSession.concept_id`` rows that
#   pass ``focus_service.session_is_study_evidence`` (completed + elapsed);
# - edits to the concept's managed vault note — ``note_edited`` ledger rows
#   attributed to the ``notes`` row whose ``source_path`` equals
#   ``ConceptProgress.note_path`` (populated by the vault child #2717).
#
# Every award flows through ``services.gamification_engine.process_event`` —
# the same ledger, level curve and within-day decay as the rest of the
# economy (no side channel). Mastery is a one-shot per (user, concept): a
# shared dedup key across the tier event types plus an explicit cross-tier
# check make a reset → re-master cycle pay nothing. The achievement unlocks
# use the server-verified catalog in ``achievement_service`` — the same
# anti-cheat contract as #1320, never client-asserted state.

CONCEPT_STUDY_SESSION_EVENT = "concept_study_session"
CONCEPT_MASTERED_EVENT_TYPES = ("concept_mastered_t1", "concept_mastered_t2", "concept_mastered_t3")
LEARNING_PATH_COMPLETED_EVENT = "learning_path_completed"

# Tier-2 checklist threshold from the #2720 spec ("checklist ≥50% or one
# focus session").
_MASTERY_CHECKLIST_BASE_FRACTION = 0.5


@dataclass(frozen=True)
class MasteryEvidence:
    """Server-verified study evidence backing a mastery award (#2720)."""

    checklist_done: int
    checklist_total: int
    checklist_ratio: float
    checklist_complete: bool
    focus_sessions: int
    note_edits: int
    depth: int


def concept_mastery_dedup_key(concept_id: int) -> str:
    """One mastery award per (user, concept) — shared across evidence tiers."""
    return f"learn:concept_mastered:{concept_id}"


def path_completed_dedup_key(path_id: int) -> str:
    """One path-completion bonus per (user, path)."""
    return f"learn:path_completed:{path_id}"


def _concept_note_edit_count(db: Session, user_id: int, prog: ConceptProgress) -> int:
    """``note_edited`` awards on the concept's managed note, 0 until linked.

    ``note_path`` stays null until the vault child (#2717) lands, so the
    no-link case short-circuits before touching ``notes``. Edits below the
    #1828 substance floor never minted a ledger row, so every counted row is
    already substantive.
    """
    if not prog.note_path:
        return 0
    note_row = db.query(Note.id).filter(Note.user_id == user_id, Note.source_path == prog.note_path).first()
    if note_row is None:
        return 0
    return int(
        db.query(func.count(XPEvent.id))
        .filter(
            XPEvent.user_id == user_id,
            XPEvent.event_type == "note_edited",
            XPEvent.note_id == note_row.id,
            XPEvent.xp > 0,
        )
        .scalar()
        or 0
    )


def _linked_study_session_count(db: Session, user_id: int, concept_id: int) -> int:
    """Completed concept-linked focus sessions meeting the evidence floor."""
    from services import focus_service  # lazy: focus_service links back lazily

    sessions = (
        db.query(FocusSession)
        .filter(
            FocusSession.user_id == user_id,
            FocusSession.concept_id == concept_id,
            FocusSession.status == FOCUS_COMPLETED,
        )
        .all()
    )
    return sum(1 for s in sessions if focus_service.session_is_study_evidence(s))


def _concept_depth(concept_id: int, prereqs: dict[int, list[int]]) -> int:
    """Longest prerequisite chain above the concept (0 = frontier root).

    Recorded in the mastery ledger metadata — the #2720 spec leaves the
    depth/difficulty weighting of the full award to the #1828 economy tuning,
    so the raw depth is persisted for that calibration to consume.
    """
    memo: dict[int, int] = {}

    def depth(cid: int, visiting: frozenset[int]) -> int:
        if cid in memo:
            return memo[cid]
        parents = prereqs.get(cid, [])
        if not parents:
            memo[cid] = 0
            return 0
        best = 0
        for pid in parents:
            if pid in visiting:
                continue  # defensive; the DAG is validated acyclic
            best = max(best, depth(pid, visiting | {cid}) + 1)
        memo[cid] = best
        return best

    return depth(concept_id, frozenset())


def _mastery_evidence(
    db: Session,
    user_id: int,
    concept: Concept,
    prog: ConceptProgress,
    prereqs: dict[int, list[int]],
) -> MasteryEvidence:
    items = concept.study_items or []
    total = len(items)
    # done_items indices are bounds-validated by set_done_items; clamp anyway
    # so a checklist shortened after progress can never exceed 100%.
    done_n = min(len(prog.done_items or []), total)
    return MasteryEvidence(
        checklist_done=done_n,
        checklist_total=total,
        checklist_ratio=done_n / total if total else 0.0,
        # A concept without a checklist is "complete" — there was nothing to
        # check; the tier-3 gate still demands session + note evidence.
        checklist_complete=total == 0 or done_n >= total,
        focus_sessions=_linked_study_session_count(db, user_id, concept.id),
        note_edits=_concept_note_edit_count(db, user_id, prog),
        depth=_concept_depth(concept.id, prereqs),
    )


def _mastery_tier(evidence: MasteryEvidence) -> int:
    """Evidence tier per the #2720 spec.

    - 3: full study loop — checklist complete + linked session(s) + note edits;
    - 2: partial evidence — checklist ≥50% or at least one linked session;
    - 1: bare click — allowed, but pays the floor.
    """
    if evidence.checklist_complete and evidence.focus_sessions >= 1 and evidence.note_edits >= 1:
        return 3
    if evidence.checklist_ratio >= _MASTERY_CHECKLIST_BASE_FRACTION or evidence.focus_sessions >= 1:
        return 2
    return 1


def _mastery_already_awarded(db: Session, user_id: int, concept_id: int) -> bool:
    """True iff ANY tier of the concept's mastery award already exists.

    The three tier event types share one dedup key — a same-tier replay is
    also caught by the engine's own dedup, but a reset → re-master at a
    different evidence tier would slip past it, so the cross-tier check is
    what keeps the one-shot contract.
    """
    key = concept_mastery_dedup_key(concept_id)
    return (
        db.query(XPEvent.id)
        .filter(
            XPEvent.user_id == user_id,
            XPEvent.event_type.in_(CONCEPT_MASTERED_EVENT_TYPES),
            XPEvent.dedup_key == key,
        )
        .first()
        is not None
    )


def _path_fully_mastered(db: Session, user_id: int, path_id: int) -> bool:
    """Every concept in the path has a mastered progress row for the user."""
    concepts = ConceptRepository(db).list_by_path(path_id)
    if not concepts:
        return False
    progress_map = ConceptProgressRepository(db).get_many(user_id, [c.id for c in concepts])
    return all((prog := progress_map.get(c.id)) is not None and prog.state == "mastered" for c in concepts)


def _try_unlock_achievement(db: Session, user_id: int, achievement_key: str) -> None:
    """Server-side unlock attempt — the catalog verifier re-checks the
    precondition, so calling it is safe even when the criteria regressed
    between the caller's check and the write."""
    from services.achievement_service import AchievementCriteriaNotMetError, unlock_achievement

    try:
        unlock_achievement(db, user_id, achievement_key)
    except AchievementCriteriaNotMetError:
        pass


def _award_mastery_gamification(
    db: Session,
    user_id: int,
    concept: Concept,
    prog: ConceptProgress,
) -> GamificationResult | None:
    """Emit the evidence-scaled mastery award + path-completion bonus (#2720).

    Returns the mastery ``GamificationResult``, or ``None`` when the award
    was already granted in a previous mastery (one-shot per concept per
    user). Path-completion bonus and achievement unlocks are idempotent and
    always evaluated — they cannot double-fire thanks to their dedup keys /
    the achievements unique constraint.
    """
    from services.gamification_engine import process_event

    prereqs = _prereq_index(ConceptRepository(db).list_edges(concept.path_id))
    evidence = _mastery_evidence(db, user_id, concept, prog, prereqs)
    tier = _mastery_tier(evidence)

    gami: GamificationResult | None = None
    if not _mastery_already_awarded(db, user_id, concept.id):
        gami = process_event(
            db,
            CONCEPT_MASTERED_EVENT_TYPES[tier - 1],
            {
                "concept_id": concept.id,
                "path_id": concept.path_id,
                "evidence_tier": tier,
                "checklist_done": evidence.checklist_done,
                "checklist_total": evidence.checklist_total,
                "focus_sessions": evidence.focus_sessions,
                "note_edits": evidence.note_edits,
                "depth": evidence.depth,
            },
            dedup_key=concept_mastery_dedup_key(concept.id),
            user_id=user_id,
        )

    if _path_fully_mastered(db, user_id, concept.path_id):
        process_event(
            db,
            LEARNING_PATH_COMPLETED_EVENT,
            {"path_id": concept.path_id, "concept_id": concept.id},
            dedup_key=path_completed_dedup_key(concept.path_id),
            user_id=user_id,
        )
        _try_unlock_achievement(db, user_id, "path_complete")

    _try_unlock_achievement(db, user_id, "first_concept_mastered")
    mastered_total = int(
        db.query(func.count(ConceptProgress.id))
        .filter(ConceptProgress.user_id == user_id, ConceptProgress.state == "mastered")
        .scalar()
        or 0
    )
    if mastered_total >= 10:
        _try_unlock_achievement(db, user_id, "ten_concepts_mastered")
    return gami


def ensure_concept_study_linkable(db: Session, user_id: int, concept_id: int) -> Concept:
    """Validate ``concept_id`` for binding a focus session (#2720).

    ``focus_service.start_session`` calls this when the client links a
    session to a concept: the concept must be visible to the user and not
    ``locked`` — study evidence may only accrue on concepts the learner can
    actually reach. Raises ``ResourceNotFoundError`` for invisible/foreign
    concepts and ``ConflictError`` for locked ones.
    """
    concept = _get_visible_concept(db, user_id, concept_id)
    prereqs = _prereq_index(ConceptRepository(db).list_edges(concept.path_id))
    progress_map = ConceptProgressRepository(db).get_many(user_id, [concept_id, *prereqs.get(concept_id, [])])
    if effective_state(concept_id, prereqs.get(concept_id, []), progress_map) == "locked":
        raise ConflictError("Concept is locked — master its prerequisites first")
    return concept


def master_concept(db: Session, user_id: int, concept_id: int) -> dict[str, Any]:
    """POST …/master — mark mastered, then propagate availability.

    Idempotent (already-mastered is a 200 no-op). A ``locked`` concept cannot
    be mastered — the state machine only advances ``available → mastered``,
    so mastery can never leapfrog unmet prerequisites.

    A fresh mastery emits the evidence-scaled ``concept_mastered_tN`` XP
    award plus, when the path completes, the one-shot
    ``learning_path_completed`` bonus and catalog achievement unlocks
    (#2720). The response carries ``gamification`` — the award's
    ``GamificationResult`` as a dict, ``None`` on a no-op or re-award.
    """
    concept = _get_visible_concept(db, user_id, concept_id)
    prereqs = _prereq_index(ConceptRepository(db).list_edges(concept.path_id))
    progress_map = ConceptProgressRepository(db).get_many(user_id, [concept_id, *prereqs.get(concept_id, [])])
    state = effective_state(concept_id, prereqs.get(concept_id, []), progress_map)
    if state == "mastered":
        detail = _concept_detail(concept, prereqs, progress_map)
        detail["gamification"] = None
        return detail
    if state == "locked":
        raise ConflictError("Concept is locked — master its prerequisites first")
    prog = _get_or_create_progress(db, user_id, concept_id, state)
    prog.state = "mastered"
    prog.mastered_at = datetime.now(UTC).replace(tzinfo=None)
    refresh_availability(db, user_id, concept.path_id)
    _sync_vault_note(db, user_id, concept, prog)
    db.commit()
    gami = _award_mastery_gamification(db, user_id, concept, prog)
    progress_map[concept_id] = prog
    detail = _concept_detail(concept, prereqs, progress_map)
    detail["gamification"] = vars(gami) if gami is not None else None
    return detail


def reset_concept(db: Session, user_id: int, concept_id: int) -> dict[str, Any]:
    """POST …/reset — un-master a concept and re-propagate.

    Mastered → ``available`` when prerequisites are still mastered else
    ``locked``; ``mastered_at`` cleared, ``reset_count`` bumped. Dependents
    that were merely ``available`` re-lock; mastered dependents keep their
    mastery (sticky). Not-mastered is a 200 no-op.
    """
    concept = _get_visible_concept(db, user_id, concept_id)
    prereqs = _prereq_index(ConceptRepository(db).list_edges(concept.path_id))
    progress_map = ConceptProgressRepository(db).get_many(user_id, [concept_id, *prereqs.get(concept_id, [])])
    prog = progress_map.get(concept_id)
    if prog is None or prog.state != "mastered":
        return _concept_detail(concept, prereqs, progress_map)
    prog.reset_count += 1
    prog.mastered_at = None
    # Un-stick the row first so refresh recomputes it like any dependent.
    prog.state = "locked"
    refresh_availability(db, user_id, concept.path_id)
    _sync_vault_note(db, user_id, concept, prog)
    db.commit()
    progress_map[concept_id] = prog
    return _concept_detail(concept, prereqs, progress_map)


def delete_progress(db: Session, user_id: int, concept_id: int) -> None:
    """DELETE …/progress — drop the user's progress row entirely.

    The managed note file is deliberately left on disk (it may hold user
    edits); only the index regenerates so the concept's entry re-derives.
    """
    concept = _get_visible_concept(db, user_id, concept_id)
    prog = ConceptProgressRepository(db).get_for(user_id, concept_id)
    if prog is None:
        raise ResourceNotFoundError("No progress for this concept")
    db.delete(prog)
    _sync_vault_index(db, user_id, concept)
    db.commit()


# ─── Custom content (user-authored paths & concepts) ─────────────────────────


def create_path(
    db: Session,
    user_id: int,
    *,
    slug: str | None,
    title: str,
    description: str | None,
    domain: str | None,
    icon: str | None,
) -> dict[str, Any]:
    """POST /learn/paths — user-authored path (``is_system=False``)."""
    path_repo = LearningPathRepository(db)
    final_slug = _require_slug(slug, title=title, max_length=MAX_SLUG_LENGTH, what="path")
    if path_repo.get_by_slug(final_slug) is not None:
        raise ConflictError(f"Learning path slug {final_slug!r} already exists")
    # Custom paths sort after the seed catalog by default.
    sort_order = (db.query(func.max(LearningPath.sort_order)).scalar() or 0) + 10
    path = LearningPath(
        slug=final_slug,
        title=title.strip(),
        description=description,
        domain=domain,
        icon=icon,
        sort_order=sort_order,
        is_system=False,
        user_id=user_id,
    )
    db.add(path)
    db.commit()
    db.refresh(path)
    return _path_summary(path, [], {}, {})


def update_path(
    db: Session,
    user_id: int,
    path_id: int,
    *,
    title: str | None,
    description: str | None,
    domain: str | None,
    icon: str | None,
    sort_order: int | None,
) -> dict[str, Any]:
    """PATCH /learn/paths/{id} — owner-only; ``slug`` is immutable identity."""
    path = _get_owned_path(db, user_id, path_id)
    if title is not None:
        path.title = title.strip()
    if description is not None:
        path.description = description
    if domain is not None:
        path.domain = domain
    if icon is not None:
        path.icon = icon
    if sort_order is not None:
        path.sort_order = sort_order
    db.commit()
    concepts, prereqs, progress_map = _load_path_graph(db, path, user_id)
    return _path_summary(path, concepts, prereqs, progress_map)


def delete_path(db: Session, user_id: int, path_id: int) -> None:
    """DELETE /learn/paths/{id} — cascades concepts, edges and progress."""
    path = _get_owned_path(db, user_id, path_id)
    db.delete(path)
    db.commit()


def create_concept(
    db: Session,
    user_id: int,
    path_id: int,
    *,
    slug: str | None,
    title: str,
    summary: str | None,
    study_items: list[str] | None,
    sort_order: int | None,
) -> dict[str, Any]:
    """POST /learn/paths/{id}/concepts — add a node to an owned path."""
    path = _get_owned_path(db, user_id, path_id)
    final_slug = _require_slug(slug, title=title, max_length=MAX_CONCEPT_SLUG_LENGTH, what="concept")
    concept_repo = ConceptRepository(db)
    if concept_repo.get_by_path_and_slug(path_id, final_slug) is not None:
        raise ConflictError(f"Concept slug {final_slug!r} already exists in this path")
    items = study_items or []
    if len(items) > MAX_STUDY_ITEMS:
        raise ValidationError(f"study_items may hold at most {MAX_STUDY_ITEMS} entries")
    if sort_order is None:
        sort_order = (db.query(func.max(Concept.sort_order)).filter(Concept.path_id == path_id).scalar() or -1) + 1
    concept = Concept(
        path_id=path.id,
        slug=final_slug,
        title=title.strip(),
        summary=summary,
        study_items=list(items),
        sort_order=sort_order,
        is_system=False,
        user_id=user_id,
    )
    db.add(concept)
    db.commit()
    db.refresh(concept)
    return _concept_detail(concept, {}, {})


def update_concept(
    db: Session,
    user_id: int,
    concept_id: int,
    *,
    title: str | None,
    summary: str | None,
    study_items: list[str] | None,
    sort_order: int | None,
) -> dict[str, Any]:
    """PATCH /learn/concepts/{id} — owner-only mutable fields."""
    concept = _get_owned_concept(db, user_id, concept_id)
    if title is not None:
        concept.title = title.strip()
    if summary is not None:
        concept.summary = summary
    if study_items is not None:
        if len(study_items) > MAX_STUDY_ITEMS:
            raise ValidationError(f"study_items may hold at most {MAX_STUDY_ITEMS} entries")
        concept.study_items = list(study_items)
    if sort_order is not None:
        concept.sort_order = sort_order
    db.commit()
    return _concept_with_context(db, user_id, concept)


def delete_concept(db: Session, user_id: int, concept_id: int) -> None:
    """DELETE /learn/concepts/{id} — ORM-cascades edges and progress rows,
    then recomputes availability: dropping a prerequisite can unlock
    dependents, dropping a dependent removes its edges."""
    concept = _get_owned_concept(db, user_id, concept_id)
    path_id = concept.path_id
    db.delete(concept)
    db.flush()
    refresh_availability(db, user_id, path_id)
    db.commit()


def add_requirement(db: Session, user_id: int, concept_id: int, prerequisite_id: int) -> dict[str, Any]:
    """POST …/requires — add a prerequisite edge inside an owned path.

    Rejects self-edges, cross-path edges (the DAG is intra-path by design)
    and any edge that would close a cycle — checked by walking the
    prerequisite's ancestor chain, the same approach ``tags.set_parent``
    uses for its parent chain. Re-adding an existing edge is a 200 no-op.
    """
    concept = _get_owned_concept(db, user_id, concept_id)
    if prerequisite_id == concept_id:
        raise ValidationError("A concept cannot require itself")
    prereq = db.get(Concept, prerequisite_id)
    if prereq is None:
        raise ResourceNotFoundError("Prerequisite concept not found")
    if prereq.path_id != concept.path_id:
        raise ValidationError("Prerequisites must reference a concept in the same path")

    edges = ConceptRepository(db).list_edges(concept.path_id)
    prereqs = _prereq_index(edges)
    if prerequisite_id in prereqs.get(concept_id, []):
        return _concept_with_context(db, user_id, concept)  # idempotent

    # Cycle check: the new edge closes a loop iff ``concept`` is reachable
    # from ``prerequisite`` by walking ancestors (requires edges).
    visited = {concept_id}
    stack = [prerequisite_id]
    while stack:
        current = stack.pop()
        if current in visited:
            raise ValidationError("This requirement would create a prerequisite cycle")
        visited.add(current)
        stack.extend(prereqs.get(current, []))

    concept.prerequisites.append(prereq)
    db.flush()
    refresh_availability(db, user_id, concept.path_id)
    db.commit()
    return _concept_with_context(db, user_id, concept)


def remove_requirement(db: Session, user_id: int, concept_id: int, prerequisite_id: int) -> None:
    """DELETE …/requires/{prerequisite_id} — drop one edge in an owned path.

    Removing a prerequisite can unlock the dependent (and transitively its
    dependents), so availability refreshes exactly like edge additions and
    concept deletes. A missing edge is a 404 — re-removing is not idempotent.
    """
    concept = _get_owned_concept(db, user_id, concept_id)
    if not ConceptRepository(db).remove_edge(concept_id, prerequisite_id):
        raise ResourceNotFoundError("Prerequisite edge not found")
    refresh_availability(db, user_id, concept.path_id)
    db.commit()


__all__ = [
    "CONCEPT_MASTERED_EVENT_TYPES",
    "CONCEPT_STUDY_SESSION_EVENT",
    "LEARNING_PATH_COMPLETED_EVENT",
    "MAX_STUDY_ITEMS",
    "SLUG_RE",
    "MasteryEvidence",
    "add_requirement",
    "concept_mastery_dedup_key",
    "create_concept",
    "create_path",
    "delete_concept",
    "delete_path",
    "delete_progress",
    "effective_state",
    "ensure_concept_study_linkable",
    "get_frontier",
    "get_global_graph",
    "get_path_detail",
    "get_path_graph",
    "list_path_summaries",
    "master_concept",
    "open_concept",
    "path_completed_dedup_key",
    "refresh_availability",
    "remove_requirement",
    "reset_concept",
    "set_done_items",
    "update_concept",
    "update_path",
]
