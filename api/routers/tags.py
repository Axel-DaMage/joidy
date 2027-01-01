from typing import Any

from database import get_db
from fastapi import APIRouter, Depends, HTTPException, Response
from models.note import Note, NoteLink, NoteTag, Tag, TagCooccurrence
from pydantic import BaseModel, Field, field_validator
from services.auth_service import get_current_user
from services.gamification_engine import process_event
from services.response_cache import invalidate_cache_groups, register_cache_clearer, ttl_cache
from services.sanitizer import MAX_TAG_LENGTH, sanitize_tag
from sqlalchemy import func
from sqlalchemy.orm import Session

router = APIRouter(prefix="/tags", tags=["tags"])


class TagCreate(BaseModel):
    name: str = Field(min_length=1, max_length=MAX_TAG_LENGTH)
    parent_id: int | None = None

    @field_validator("name")
    @classmethod
    def name_is_sanitized(cls, v: str) -> str:
        cleaned = sanitize_tag(v)
        if not cleaned:
            raise ValueError("Tag name is empty after sanitization")
        return cleaned


@ttl_cache(ignore_params={"db"})
def _tags_with_note_counts(db: Session, user_id: int) -> Any:
    # user_id joins the cache key via ttl_cache params — per-owner snapshots
    # (#2591).
    return (
        db.query(Tag, func.count(NoteTag.tag_id).label("note_count"))
        .outerjoin(NoteTag, NoteTag.tag_id == Tag.id)
        .filter(Tag.user_id == user_id)
        .group_by(Tag.id)
        .order_by(Tag.name)
        .all()
    )


register_cache_clearer(_tags_with_note_counts.cache_clear, groups={"tags", "notes"})


@router.get("/")
def list_tags(db: Session = Depends(get_db), user_id: int = Depends(get_current_user)) -> Any:
    return [
        {
            "id": tag.id,
            "name": tag.name,
            "parent_id": tag.parent_id,
            "note_count": note_count,
        }
        for tag, note_count in _tags_with_note_counts(db, user_id)
    ]


@router.post("/", status_code=201)
def create_tag(data: TagCreate, db: Session = Depends(get_db), user_id: int = Depends(get_current_user)) -> Any:
    existing = db.query(Tag).filter(Tag.user_id == user_id, Tag.name == data.name).first()
    if existing:
        raise HTTPException(status_code=409, detail="Tag already exists")
    # A brand-new tag can't form a cycle (it has no id yet), but the parent
    # must still exist. set_parent already enforces cycles for updates.
    if data.parent_id is not None:
        parent = db.query(Tag).filter(Tag.id == data.parent_id, Tag.user_id == user_id).first()
        if not parent:
            raise HTTPException(status_code=400, detail="Parent tag no existe")
    tag = Tag(name=data.name, parent_id=data.parent_id, user_id=user_id)
    db.add(tag)
    db.commit()
    db.refresh(tag)
    invalidate_cache_groups("tags")
    if data.parent_id is not None:
        # #1320 — topic_connected is awarded once per (child, parent) pair.
        process_event(
            db,
            "topic_connected",
            {"child_id": tag.id, "parent_id": data.parent_id},
            dedup_key=f"tag_parent:{tag.id}:{data.parent_id}",
            user_id=user_id,
        )
    return {"id": tag.id, "name": tag.name, "parent_id": tag.parent_id}


@router.put("/{tag_id}/parent")
def set_parent(
    tag_id: int,
    parent_id: int | None,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Any:
    tag = db.query(Tag).filter(Tag.id == tag_id, Tag.user_id == user_id).first()
    if not tag:
        raise HTTPException(status_code=404, detail="Tag not found")

    # Prevent self-referencing
    if parent_id == tag_id:
        raise HTTPException(status_code=400, detail="A tag cannot be its own parent")

    # The parent must belong to the caller too — without this scoped check a
    # foreign tag id would sail through the owned-only cycle-walk below and
    # persist a cross-tenant parent edge (#2591).
    if parent_id is not None:
        parent = db.query(Tag).filter(Tag.id == parent_id, Tag.user_id == user_id).first()
        if not parent:
            raise HTTPException(status_code=404, detail="Parent tag not found")

    # Detect cycles: walk up the parent chain from parent_id
    if parent_id is not None:
        visited = {tag_id}
        current: int | None = parent_id
        while current is not None:
            if current in visited:
                raise HTTPException(status_code=400, detail="Setting this parent would create a circular hierarchy")
            visited.add(current)
            parent_tag = db.query(Tag).filter(Tag.id == current, Tag.user_id == user_id).first()
            current = parent_tag.parent_id if parent_tag else None

    old_parent_id = tag.parent_id
    tag.parent_id = parent_id
    db.commit()
    invalidate_cache_groups("tags")
    if parent_id is not None and parent_id != old_parent_id:
        # #1320 — re-parent toggling must not farm XP: each distinct
        # (child, parent) connection awards once, ever.
        process_event(
            db,
            "topic_connected",
            {"child_id": tag.id, "parent_id": parent_id},
            dedup_key=f"tag_parent:{tag.id}:{parent_id}",
            user_id=user_id,
        )
    return {"id": tag.id, "name": tag.name, "parent_id": tag.parent_id}


@ttl_cache(ignore_params={"db"})
def _cached_tag_graph(db: Session, user_id: int) -> Any:
    """Returns nodes + edges for the knowledge graph (tags + notes).

    ``user_id`` joins the ttl_cache key — each owner gets an isolated
    graph snapshot (#2591).
    """
    import re

    from sqlalchemy.orm import selectinload

    nodes = []
    edges = []

    # Tags as nodes (negative IDs to distinguish from notes)
    for tag, note_count in _tags_with_note_counts(db, user_id):
        nodes.append(
            {
                "id": -tag.id,
                "type": "tag",
                "name": tag.name,
                "note_count": note_count,
                "parent_id": -tag.parent_id if tag.parent_id else None,
                "group": "tag",
            }
        )
        if tag.parent_id:
            edges.append({"source": -tag.parent_id, "target": -tag.id, "type": "hierarchy", "weight": 1})

    # Notes as nodes (positive IDs)
    from sqlalchemy.orm import defer

    notes = (
        db.query(Note)
        .options(defer(Note.content), selectinload(Note.tags).selectinload(NoteTag.tag))
        .filter(Note.user_id == user_id)
        .all()
    )
    note_links = db.query(NoteLink).filter(NoteLink.user_id == user_id).all()

    for note in notes:
        nodes.append(
            {
                "id": note.id,
                "type": "note",
                "title": note.title,
                "path": note.source_path,
                # Exposed so the frontend timeline filter can compare against
                # a real date field — the old path-prefix compare was a
                # lexicographic no-op (#1305).
                "updated_at": note.updated_at.isoformat() if note.updated_at else None,
                "tags": [nt.tag.name for nt in note.tags if nt.tag],
                "group": "note",
            }
        )

    # Gather all existing note titles (case-insensitive) for unresolved wikilinks detection
    existing_titles = {n.title.lower().strip() for n in notes}
    unresolved_nodes = {}

    from sqlalchemy import inspect

    for note in notes:
        if "content" in inspect(note).unloaded:
            continue
        # Regex to find WikiLinks [[Link Title]]
        links = re.findall(r"\[\[\s*([^\]|]+?)\s*(?:\|[^\]]+)?\]\]", note.content)
        for link_title in set(links):
            link_title_strip = link_title.strip()
            if not link_title_strip:
                continue
            link_title_lower = link_title_strip.lower()
            if link_title_lower not in existing_titles:
                unresolved_id = f"unresolved:{link_title_lower}"
                if unresolved_id not in unresolved_nodes:
                    unresolved_nodes[unresolved_id] = {
                        "id": unresolved_id,
                        "type": "unresolved",
                        "title": link_title_strip,
                        "group": "unresolved",
                    }
                edges.append(
                    {
                        "source": note.id,
                        "target": unresolved_id,
                        "type": "linked",
                        "weight": 1,
                    }
                )

    nodes.extend(unresolved_nodes.values())

    # Note-to-note links (wikilinks)
    for link in note_links:
        edges.append(
            {
                "source": link.source_note_id,
                "target": link.target_note_id,
                "type": "linked",
                "weight": 1,
            }
        )

    # Note-to-tag relations (tagged) — read from the already-loaded
    # ``note.tags`` association; a separate ``NoteTag`` table scan would
    # fetch the exact same rows a second time (#2019).
    for note in notes:
        for nt in note.tags:
            edges.append(
                {
                    "source": nt.note_id,
                    "target": -nt.tag_id,
                    "type": "tagged",
                    "weight": 1,
                }
            )

    # Tag cooccurrences
    cooccurrence_edges = db.query(TagCooccurrence).filter(TagCooccurrence.user_id == user_id).all()
    for edge in cooccurrence_edges:
        edges.append(
            {
                "source": -edge.tag_a_id,
                "target": -edge.tag_b_id,
                "type": "cooccurrence",
                "weight": edge.weight,
            }
        )

    return {"nodes": nodes, "edges": edges}


register_cache_clearer(_cached_tag_graph.cache_clear, groups={"tags", "notes"})


@router.get("/graph")
def get_tag_graph(
    response: Response,
    db: Session = Depends(get_db),
    user_id: int = Depends(get_current_user),
) -> Any:
    data = _cached_tag_graph(db, user_id)
    if response is not None:
        response.headers["X-Total-Nodes"] = str(len(data.get("nodes", [])))
        response.headers["X-Total-Edges"] = str(len(data.get("edges", [])))
    return data
