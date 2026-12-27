from typing import Any

from database import get_db
from fastapi import APIRouter, Depends
from models.note import Tag
from models.skill import Skill
from services.response_cache import invalidate_cache_groups, register_cache_clearer, ttl_cache
from services.skill_tree import get_skill_tree, sync_skills
from sqlalchemy.orm import Session

router = APIRouter(prefix="/skills", tags=["skills"])


@ttl_cache(ignore_params={"db"})
def _cached_list_skills(db: Session) -> Any:
    skills = db.query(Skill).filter(Skill.level != "locked").order_by(Skill.note_count.desc()).all()
    tag_rows = db.query(Tag.id, Tag.name).all()
    tags = dict(tag_rows)
    return [
        {
            "id": s.id,
            "tag_id": s.tag_id,
            "tag_name": tags.get(s.tag_id, "unknown"),
            "level": s.level,
            "note_count": s.note_count,
            "first_unlocked_at": s.first_unlocked_at.isoformat() if s.first_unlocked_at else None,
        }
        for s in skills
    ]


register_cache_clearer(_cached_list_skills.cache_clear, groups={"skills", "notes", "tags"})


@router.get("/")
def list_skills(db: Session = Depends(get_db)) -> Any:
    return _cached_list_skills(db)


@ttl_cache(ignore_params={"db"})
def _cached_skill_tree(db: Session) -> Any:
    return get_skill_tree(db)


register_cache_clearer(_cached_skill_tree.cache_clear, groups={"skills", "notes", "tags"})


@router.get("/tree")
def skill_tree(db: Session = Depends(get_db)) -> Any:
    return _cached_skill_tree(db)


@router.post("/sync")
def sync(db: Session = Depends(get_db)) -> Any:
    updated = sync_skills(db)
    invalidate_cache_groups("skills")
    return {"synced": len(updated), "updates": updated}
