"""
Skill Tree Service — derives the RPG skill tree from note/tag data.
Skills are auto-generated from tags, no manual configuration needed.
"""

from datetime import UTC, datetime

from models.note import NoteTag, Tag
from models.skill import Skill, compute_skill_level
from repositories import SkillRepository
from sqlalchemy import func
from sqlalchemy.orm import Session


def sync_skills_for_tags(db: Session, tag_ids: set[int], user_id: int | None = None) -> list[dict]:
    """Recalculate skills only for the provided tag ids.

    The skill's ``user_id`` is derived from its tag (#2593): tag ids are
    globally unique rows with an owner. Callers that already know the owner
    can pass it as a hint; ownerless callers keep the lazy Tag lookup.
    """
    if not tag_ids:
        return []

    tag_counts = dict(
        db.query(NoteTag.tag_id, func.count(NoteTag.note_id).label("count"))
        .filter(NoteTag.tag_id.in_(tag_ids))
        .group_by(NoteTag.tag_id)
        .all()
    )
    skills_by_tag = {skill.tag_id: skill for skill in SkillRepository(db).list_by_tag_ids(tag_ids)}
    # Tag owners are fetched lazily: the delete/bulk-delete paths call this
    # for skills that already exist (update-only), so paying a Tag query
    # upfront would blow those routes' query budgets (#2593).
    tag_owners: dict[int, int] | None = None

    updated = []
    for tag_id in tag_ids:
        count = tag_counts.get(tag_id, 0)
        skill = skills_by_tag.get(tag_id)
        new_level = compute_skill_level(count)

        if skill is None:
            if count <= 0:
                continue
            if user_id is not None:
                owner = user_id
            else:
                if tag_owners is None:
                    tag_owners = {
                        t.id: t.user_id for t in db.query(Tag.id, Tag.user_id).filter(Tag.id.in_(tag_ids)).all()
                    }
                owner = tag_owners.get(tag_id, 1)
            skill = Skill(tag_id=tag_id, user_id=owner, note_count=count, level=new_level)
            if new_level != "locked":
                skill.first_unlocked_at = datetime.now(UTC)
            db.add(skill)
            updated.append({"tag_id": tag_id, "level": new_level, "new": True})
            continue

        prev_count = skill.note_count
        prev_level = skill.level
        if prev_count == count and prev_level == new_level:
            continue

        skill.note_count = count
        skill.level = new_level

        if prev_level == "locked" and new_level != "locked":
            skill.first_unlocked_at = datetime.now(UTC)
            updated.append({"tag_id": tag_id, "level": new_level, "new": False, "unlocked": True})
        else:
            updated.append({"tag_id": tag_id, "level": new_level, "new": False})

    db.commit()
    return updated


def sync_skills(db: Session, user_id: int = 1) -> list[dict]:
    """Recalculate all of a user's skills from note counts per tag (#2593).

    Scoped to the owner: another user's tags/notes never feed this user's
    skill levels, and their skill rows are never touched.
    """
    tag_counts = dict(
        db.query(NoteTag.tag_id, func.count(NoteTag.note_id).label("count"))
        .filter(NoteTag.user_id == user_id)
        .group_by(NoteTag.tag_id)
        .all()
    )
    skills_by_tag = {s.tag_id: s for s in db.query(Skill).filter(Skill.user_id == user_id).all()}
    tag_owners = {t.id: t.user_id for t in db.query(Tag.id, Tag.user_id).filter(Tag.user_id == user_id).all()}

    updated = []
    for tag_id, skill in skills_by_tag.items():
        count = tag_counts.pop(tag_id, 0)
        new_level = compute_skill_level(count)
        prev_count = skill.note_count
        prev_level = skill.level

        if prev_count == count and prev_level == new_level:
            continue

        skill.note_count = count
        skill.level = new_level

        if prev_level == "locked" and new_level != "locked":
            skill.first_unlocked_at = datetime.now(UTC)
            updated.append({"tag_id": tag_id, "level": new_level, "new": False, "unlocked": True})
        else:
            updated.append({"tag_id": tag_id, "level": new_level, "new": False})

    for tag_id, count in tag_counts.items():
        if count <= 0:
            continue
        new_level = compute_skill_level(count)
        skill = Skill(tag_id=tag_id, user_id=tag_owners.get(tag_id, user_id), note_count=count, level=new_level)
        if new_level != "locked":
            skill.first_unlocked_at = datetime.now(UTC)
        db.add(skill)
        updated.append({"tag_id": tag_id, "level": new_level, "new": True})

    db.commit()
    return updated


def get_skill_tree(db: Session, user_id: int = 1) -> dict:
    """Return skill tree as nested structure for D3 visualization."""
    skills = db.query(Skill).filter(Skill.user_id == user_id).all()
    if not skills:
        return {"nodes": [], "edges": []}

    # Fetch only the tags referenced by skills (and their parent tags) instead
    # of a capped Tag list() query (100 rows). When a user has
    # 100+ tags from notes, skill tags with IDs > 100 were missing from the
    # dict and the corresponding nodes were silently skipped, so the tree
    # rendered fewer nodes than the sidebar (#206).
    tag_ids = {s.tag_id for s in skills}
    tags = {t.id: t for t in db.query(Tag).filter(Tag.id.in_(tag_ids)).all()}
    # Include parent tags so edges can be drawn.
    parent_ids = {t.parent_id for t in tags.values() if t.parent_id}
    if parent_ids:
        tags.update({t.id: t for t in db.query(Tag).filter(Tag.id.in_(parent_ids)).all()})

    nodes = []
    edges = []

    for skill in skills:
        tag = tags.get(skill.tag_id)
        if not tag:
            continue
        nodes.append(
            {
                "id": skill.tag_id,
                "name": tag.name,
                "level": skill.level,
                "note_count": skill.note_count,
                "xp": skill.xp,
            }
        )
        if tag.parent_id and tag.parent_id in tags:
            edges.append({"source": tag.parent_id, "target": skill.tag_id})

    return {"nodes": nodes, "edges": edges}
