"""Learning Paths REST API (#2716, epic #2713).

Read surface is ttl_cache'd per user (``ignore_params={"db"}``) and every
mutation invalidates the ``"learn"`` cache group — the same pattern
``routers/skills.py`` established. Domain errors raised by
``services/learn_service`` translate to HTTP through the global
``DomainError`` handler in ``main.py`` (#2049): 404 for invisible/missing
resources, 403 for mutations against the system catalog or foreign-owned
content, 409 for locked-state and slug conflicts, 400 for validation
(bounds, cycles, cross-path edges, malformed slugs).
"""

from typing import Any

from database import get_db
from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, Field
from services import learn_service
from services.auth_service import get_current_user
from services.response_cache import invalidate_cache_groups, register_cache_clearer, ttl_cache
from sqlalchemy.orm import Session

router = APIRouter(prefix="/learn", tags=["learn"])

# Catalogs are small (a handful of paths, tens of concepts) — a bound on the
# frontier list is a sanity cap, not pagination.
MAX_FRONTIER_LIMIT = 100


class PathCreate(BaseModel):
    slug: str | None = Field(default=None, max_length=100)
    title: str = Field(min_length=1, max_length=200)
    description: str | None = None
    domain: str | None = Field(default=None, max_length=100)
    icon: str | None = Field(default=None, max_length=50)


class PathUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = None
    domain: str | None = Field(default=None, max_length=100)
    icon: str | None = Field(default=None, max_length=50)
    sort_order: int | None = None


class ConceptCreate(BaseModel):
    slug: str | None = Field(default=None, max_length=150)
    title: str = Field(min_length=1, max_length=300)
    summary: str | None = None
    study_items: list[str] | None = Field(default=None, max_length=learn_service.MAX_STUDY_ITEMS)
    sort_order: int | None = None


class ConceptUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=300)
    summary: str | None = None
    study_items: list[str] | None = Field(default=None, max_length=learn_service.MAX_STUDY_ITEMS)
    sort_order: int | None = None


class ItemsUpdate(BaseModel):
    """Checklist state: indices into the concept's ``study_items``."""

    done: list[int] = Field(default_factory=list, max_length=learn_service.MAX_STUDY_ITEMS)


class RequiresCreate(BaseModel):
    prerequisite_id: int


# ─── Cached reads (cleared by any learn mutation) ────────────────────────────


@ttl_cache(ignore_params={"db"})
def _cached_list_paths(db: Session, user_id: int) -> Any:
    return learn_service.list_path_summaries(db, user_id)


register_cache_clearer(_cached_list_paths.cache_clear, groups={"learn"})


@ttl_cache(ignore_params={"db"})
def _cached_path_detail(db: Session, user_id: int, slug: str) -> Any:
    return learn_service.get_path_detail(db, user_id, slug)


register_cache_clearer(_cached_path_detail.cache_clear, groups={"learn"})


@ttl_cache(ignore_params={"db"})
def _cached_path_graph(db: Session, user_id: int, slug: str) -> Any:
    return learn_service.get_path_graph(db, user_id, slug)


register_cache_clearer(_cached_path_graph.cache_clear, groups={"learn"})


@ttl_cache(ignore_params={"db"})
def _cached_global_graph(db: Session, user_id: int) -> Any:
    return learn_service.get_global_graph(db, user_id)


register_cache_clearer(_cached_global_graph.cache_clear, groups={"learn"})


@ttl_cache(ignore_params={"db"})
def _cached_frontier(db: Session, user_id: int, limit: int) -> Any:
    return learn_service.get_frontier(db, user_id, limit)


register_cache_clearer(_cached_frontier.cache_clear, groups={"learn"})


def _invalidate() -> None:
    invalidate_cache_groups("learn")


# ─── Catalog & graph (read) ──────────────────────────────────────────────────


@router.get("/paths")
def list_paths(db: Session = Depends(get_db), user_id: int = Depends(get_current_user)) -> Any:
    """Visible learning paths (system catalog + own) with progress aggregates."""
    return _cached_list_paths(db, user_id)


@router.get("/graph")
def global_graph(db: Session = Depends(get_db), user_id: int = Depends(get_current_user)) -> Any:
    """Cheap global overview: per-path aggregates + rolled-up totals."""
    return _cached_global_graph(db, user_id)


@router.get("/next")
def next_frontier(
    limit: int = Query(default=20, ge=1, le=MAX_FRONTIER_LIMIT),
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Any:
    """The study frontier: ``available`` concepts across visible paths."""
    return _cached_frontier(db, user_id, limit)


@router.get("/paths/{slug}")
def get_path(slug: str, db: Session = Depends(get_db), user_id: int = Depends(get_current_user)) -> Any:
    """Path detail with each concept's per-user effective state."""
    return _cached_path_detail(db, user_id, slug)


@router.get("/paths/{slug}/graph")
def get_path_graph(slug: str, db: Session = Depends(get_db), user_id: int = Depends(get_current_user)) -> Any:
    """Nodes/edges for the canvas; ``edge.source`` requires ``edge.target``."""
    return _cached_path_graph(db, user_id, slug)


# ─── Custom content (user-authored) ──────────────────────────────────────────


@router.post("/paths", status_code=201)
def create_path(data: PathCreate, db: Session = Depends(get_db), user_id: int = Depends(get_current_user)) -> Any:
    """Create a user-authored path; ``slug`` auto-derives from the title."""
    result = learn_service.create_path(
        db,
        user_id,
        slug=data.slug,
        title=data.title,
        description=data.description,
        domain=data.domain,
        icon=data.icon,
    )
    _invalidate()
    return result


@router.patch("/paths/{path_id}")
def update_path(
    path_id: int,
    data: PathUpdate,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Any:
    """Update mutable fields of a user-owned path (``slug`` is immutable)."""
    result = learn_service.update_path(
        db,
        user_id,
        path_id,
        title=data.title,
        description=data.description,
        domain=data.domain,
        icon=data.icon,
        sort_order=data.sort_order,
    )
    _invalidate()
    return result


@router.delete("/paths/{path_id}", status_code=204)
def delete_path(
    path_id: int,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Response:
    """Delete a user-owned path — cascades concepts, edges and progress."""
    learn_service.delete_path(db, user_id, path_id)
    _invalidate()
    return Response(status_code=204)


@router.post("/paths/{path_id}/concepts", status_code=201)
def create_concept(
    path_id: int,
    data: ConceptCreate,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Any:
    """Add a concept to a user-owned path (403 on the system catalog)."""
    result = learn_service.create_concept(
        db,
        user_id,
        path_id,
        slug=data.slug,
        title=data.title,
        summary=data.summary,
        study_items=data.study_items,
        sort_order=data.sort_order,
    )
    _invalidate()
    return result


@router.patch("/concepts/{concept_id}")
def update_concept(
    concept_id: int,
    data: ConceptUpdate,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Any:
    """Update mutable fields of a concept inside a user-owned path."""
    result = learn_service.update_concept(
        db,
        user_id,
        concept_id,
        title=data.title,
        summary=data.summary,
        study_items=data.study_items,
        sort_order=data.sort_order,
    )
    _invalidate()
    return result


@router.delete("/concepts/{concept_id}", status_code=204)
def delete_concept(
    concept_id: int,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Response:
    """Delete a concept — cascades its edges and progress rows."""
    learn_service.delete_concept(db, user_id, concept_id)
    _invalidate()
    return Response(status_code=204)


@router.post("/concepts/{concept_id}/requires")
def add_requirement(
    concept_id: int,
    data: RequiresCreate,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Any:
    """Add a prerequisite edge; rejects self-edges, cycles and cross-path links."""
    result = learn_service.add_requirement(db, user_id, concept_id, data.prerequisite_id)
    _invalidate()
    return result


@router.delete("/concepts/{concept_id}/requires/{prerequisite_id}", status_code=204)
def remove_requirement(
    concept_id: int,
    prerequisite_id: int,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Response:
    """Drop one prerequisite edge; removing it can unlock the dependent."""
    learn_service.remove_requirement(db, user_id, concept_id, prerequisite_id)
    _invalidate()
    return Response(status_code=204)


# ─── Progress & study ────────────────────────────────────────────────────────


@router.post("/concepts/{concept_id}/open")
def open_concept(
    concept_id: int,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Any:
    """Idempotent open: materializes the progress row and returns the checklist."""
    result = learn_service.open_concept(db, user_id, concept_id)
    _invalidate()
    return result


@router.put("/concepts/{concept_id}/items")
def set_items(
    concept_id: int,
    data: ItemsUpdate,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Any:
    """Persist checked ``study_items`` indices; rejected while ``locked``."""
    result = learn_service.set_done_items(db, user_id, concept_id, data.done)
    _invalidate()
    return result


@router.post("/concepts/{concept_id}/master")
def master_concept(
    concept_id: int,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Any:
    """Mark the concept mastered and propagate availability to dependents.

    Emits the evidence-scaled ``concept_mastered_tN`` XP award (and the
    one-shot ``learning_path_completed`` bonus on full-path mastery, #2720);
    the response's ``gamification`` key carries the award result.
    """
    result = learn_service.master_concept(db, user_id, concept_id)
    _invalidate()
    return result


@router.post("/concepts/{concept_id}/reset")
def reset_concept(
    concept_id: int,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Any:
    """Un-master a concept; dependents that are merely ``available`` re-lock."""
    result = learn_service.reset_concept(db, user_id, concept_id)
    _invalidate()
    return result


@router.delete("/concepts/{concept_id}/progress", status_code=204)
def delete_progress(
    concept_id: int,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Response:
    """Drop the user's progress row; state re-derives on the next read."""
    learn_service.delete_progress(db, user_id, concept_id)
    _invalidate()
    return Response(status_code=204)
