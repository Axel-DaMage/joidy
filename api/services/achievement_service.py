"""Achievement Service — persistence and idempotent unlocking of achievements.

Unlock integrity (#1320): ``/achievements/unlock`` used to trust whatever
``achievement_key``/``unlocked_at`` the client sent. Keys are now validated
against a server-side catalog whose preconditions are checked against real
state — a client cannot mint an achievement it has not earned, cannot
backdate ``unlocked_at``, and metadata is size-bounded at the router.
"""

import json
from collections.abc import Callable

from models.achievement import Achievement
from models.gamification import UserStats
from models.goal import Goal, GoalState
from models.learn import Concept, ConceptProgress, LearningPath
from models.note import Note, Tag
from models.skill import Skill
from sqlalchemy import func
from sqlalchemy.orm import Session

MAX_METADATA_BYTES = 2000


class UnknownAchievementKeyError(ValueError):
    """Raised when the client requests a key absent from the catalog."""


class AchievementCriteriaNotMetError(ValueError):
    """Raised when a catalog achievement's server-side precondition fails."""


def _note_count_at_least(db: Session, user_id: int, threshold: int) -> bool:
    return db.query(Note).filter(Note.user_id == user_id).count() >= threshold


def _streak_at_least(db: Session, user_id: int, days: int) -> bool:
    stats = db.query(UserStats).filter(UserStats.user_id == user_id).first()
    if stats is None:
        return False
    return max(stats.current_streak or 0, stats.longest_streak or 0) >= days


def _plant_stage_at_least(db: Session, user_id: int, stage: int) -> bool:
    stats = db.query(UserStats).filter(UserStats.user_id == user_id).first()
    return stats is not None and (stats.plant_stage or 0) >= stage


def _concepts_mastered_count(db: Session, user_id: int) -> int:
    """Mastered ``concept_progress`` rows for the user (Learning Paths #2720)."""
    return int(
        db.query(func.count(ConceptProgress.id))
        .filter(ConceptProgress.user_id == user_id, ConceptProgress.state == "mastered")
        .scalar()
        or 0
    )


def _any_path_completed(db: Session, user_id: int) -> bool:
    """True iff every concept of at least one user-visible path is mastered.

    A path counts only when the user holds a ``mastered`` progress row for
    each of its concepts; paths with no concepts never qualify. Only paths
    the user can see count — the shared catalog (``user_id NULL``) plus
    their own authored paths.
    """
    visible = db.query(LearningPath.id).filter((LearningPath.user_id.is_(None)) | (LearningPath.user_id == user_id))
    totals = dict(
        db.query(Concept.path_id, func.count(Concept.id))
        .filter(Concept.path_id.in_(visible))
        .group_by(Concept.path_id)
        .all()
    )
    if not totals:
        return False
    mastered = dict(
        db.query(Concept.path_id, func.count(ConceptProgress.id))
        .join(ConceptProgress, ConceptProgress.concept_id == Concept.id)
        .filter(
            Concept.path_id.in_(visible),
            ConceptProgress.user_id == user_id,
            ConceptProgress.state == "mastered",
        )
        .group_by(Concept.path_id)
        .all()
    )
    return any(count >= totals[path_id] for path_id, count in mastered.items())


# Server-side catalog mirroring the frontend's ACHIEVEMENTS_CONFIG
# (frontend/src/lib/stores/achievements.ts). Each verifier checks the real
# precondition for the *requesting* owner — a user can never satisfy a
# precondition with another tenant's rows (#2591 scoped Note/Tag; #2593
# extends scoping to UserStats/Skill, which gain ``user_id`` on this
# branch). Unlocking a catalog key without meeting it is rejected. Goal
# predicates stay unscoped until #2592 adds ``Goal.user_id``.
ACHIEVEMENT_CATALOG: dict[str, Callable[[Session, int], bool]] = {
    "first_note": lambda db, uid: _note_count_at_least(db, uid, 1),
    "ten_notes": lambda db, uid: _note_count_at_least(db, uid, 10),
    "fifty_notes": lambda db, uid: _note_count_at_least(db, uid, 50),
    "first_goal": lambda db, uid: db.query(Goal).count() >= 1,
    "goal_completed": lambda db, uid: (
        db.query(Goal).filter(Goal.is_completed.is_(True) | (Goal.state == GoalState.COMPLETED)).first() is not None
    ),
    "week_streak": lambda db, uid: _streak_at_least(db, uid, 7),
    "month_streak": lambda db, uid: _streak_at_least(db, uid, 30),
    "first_tag": lambda db, uid: db.query(Tag).filter(Tag.user_id == uid).count() >= 1,
    "ten_skills": lambda db, uid: (
        db.query(Skill).filter(Skill.user_id == uid, Skill.first_unlocked_at.isnot(None)).count() >= 10
    ),
    "plant_sprout": lambda db, uid: _plant_stage_at_least(db, uid, 1),
    "plant_tree": lambda db, uid: _plant_stage_at_least(db, uid, 6),
    # Learning Paths (#2720): concept_progress is the server-verifiable
    # precondition — the same anti-cheat contract as the note/streak counters
    # above. ``learn_service`` also unlocks these directly on mastery so the
    # ledger reflects the achievement even before a client asks for it.
    "first_concept_mastered": lambda db, uid: _concepts_mastered_count(db, uid) >= 1,
    "ten_concepts_mastered": lambda db, uid: _concepts_mastered_count(db, uid) >= 10,
    "path_complete": lambda db, uid: _any_path_completed(db, uid),
}


def get_unlocked_achievements(db: Session, user_id: int) -> list[Achievement]:
    """Get every achievement unlocked by a user, oldest unlock first."""
    return db.query(Achievement).filter(Achievement.user_id == user_id).order_by(Achievement.unlocked_at.asc()).all()


def unlock_achievement(
    db: Session,
    user_id: int,
    achievement_key: str,
    metadata: dict | None = None,
) -> tuple[Achievement, bool]:
    """Unlock an achievement idempotently.

    Returns ``(achievement, created)``: an already-unlocked key is returned
    unchanged (no duplicate row, original timestamp preserved). New unlocks
    must be catalog-defined and pass the server-side precondition —
    ``unlocked_at`` is always stamped by the server, never by the client.
    """
    existing = (
        db.query(Achievement)
        .filter(Achievement.user_id == user_id, Achievement.achievement_key == achievement_key)
        .first()
    )
    if existing:
        return existing, False

    verifier = ACHIEVEMENT_CATALOG.get(achievement_key)
    if verifier is None:
        raise UnknownAchievementKeyError(achievement_key)
    if not verifier(db, user_id):
        raise AchievementCriteriaNotMetError(achievement_key)

    record = Achievement(
        user_id=user_id,
        achievement_key=achievement_key,
        metadata_json=json.dumps(metadata) if metadata else "{}",
    )
    db.add(record)
    db.commit()
    db.refresh(record)
    return record, True


def serialize_achievement(record: Achievement) -> dict:
    try:
        metadata = json.loads(record.metadata_json) if record.metadata_json else {}
    except json.JSONDecodeError:
        metadata = {}
    return {
        "id": record.id,
        "user_id": record.user_id,
        "achievement_key": record.achievement_key,
        "unlocked_at": record.unlocked_at.isoformat() if record.unlocked_at else None,
        "metadata": metadata,
    }
