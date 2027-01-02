"""
Repository (Data Access) layer for Joidy API.

One repository per domain model, wrapping SQLAlchemy Session with
domain-specific query methods. Instantiated directly by services and
routers — there is no FastAPI Depends wiring for these (#1528).
"""

from __future__ import annotations

from models.config import SystemConfig
from models.gamification import StreakRecord, UserStats, XPEvent
from models.github import GitHubItem, GitHubRepo
from models.goal import Goal, GoalState
from models.learn import Concept, ConceptProgress, LearningPath, concept_prerequisites
from models.personal_streaks import StreakCheckIn
from models.skill import Skill
from services.timezone_utils import get_logical_today
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session


class BaseRepository[ModelT]:
    """Generic CRUD base for domain repositories."""

    def __init__(self, db: Session, model: type[ModelT]) -> None:
        self._db = db
        self._model = model

    # ponytail: generic CRUD, add specific queries in subclasses

    def get(self, id: int) -> ModelT | None:
        return self._db.get(self._model, id)

    def list(self, skip: int = 0, limit: int = 100) -> list[ModelT]:
        return self._db.query(self._model).offset(skip).limit(limit).all()

    def add(self, instance: ModelT) -> ModelT:
        self._db.add(instance)
        self._db.flush()
        self._db.refresh(instance)
        return instance

    def delete(self, instance: ModelT) -> None:
        self._db.delete(instance)

    def count(self) -> int:
        return self._db.query(self._model).count()


# ─── Goal ────────────────────────────────────────────────────────────────────


class GoalRepository(BaseRepository[Goal]):
    def __init__(self, db: Session) -> None:
        super().__init__(db, Goal)

    def get_active(self) -> list[Goal]:
        # Cross-tenant on purpose: the periodic evaluator iterates every
        # user's active goals (#2592). Request paths scope via user filters.
        return self._db.query(Goal).filter(Goal.state == GoalState.ACTIVE).all()

    def get_by_note(self, note_id: int, user_id: int | None = None) -> list[Goal]:
        query = self._db.query(Goal).filter(Goal.note_id == note_id)
        if user_id is not None:
            query = query.filter(Goal.user_id == user_id)
        return query.all()


# ─── Gamification ────────────────────────────────────────────────────────────


class UserStatsRepository(BaseRepository[UserStats]):
    def __init__(self, db: Session) -> None:
        super().__init__(db, UserStats)

    def get_or_create(self, for_update: bool = False, user_id: int = 1) -> UserStats:
        """Return the per-user stats row, creating it on first use.

        ``for_update=True`` reads with ``SELECT ... FOR UPDATE`` so a
        read-modify-write cycle on the owner's row serializes against
        concurrent writers (#2138). SQLite renders no locking clause —
        the flag is a no-op there.

        Exactly-once on the absent-row path (#2139): two concurrent
        first-ever events both see no row and both insert — the
        ``uq_user_stats_user_id`` constraint is the backstop (#2593), so
        the losing flush raises IntegrityError, which we translate into
        re-reading the winner's row. Must be called before any other
        pending writes in the caller's transaction: the conflict path
        issues ``db.rollback()``.
        """
        query = self._db.query(UserStats).filter(UserStats.user_id == user_id)
        if for_update:
            query = query.with_for_update()
        stats = query.first()
        if stats is not None:
            return stats
        stats = UserStats(user_id=user_id)
        self._db.add(stats)
        try:
            self._db.flush()
        except IntegrityError:
            # Lost the first-event race — re-read the winner.
            self._db.rollback()
            winner = self._db.query(UserStats).filter(UserStats.user_id == user_id).first()
            if winner is None:
                # Constraint fired but no row exists — not a plain
                # duplicate-key conflict; surface the real error.
                raise
            return winner
        self._db.refresh(stats)
        return stats


class XPEventRepository(BaseRepository[XPEvent]):
    def __init__(self, db: Session) -> None:
        super().__init__(db, XPEvent)

    def find_by_dedup_key(self, event_type: str, dedup_key: str, user_id: int = 1) -> XPEvent | None:
        """Indexed lookup used by XP idempotency guards (#1320).

        Scoped per owner (#2593) — the same dedup key may legitimately be
        consumed once per user.
        """
        return (
            self._db.query(XPEvent)
            .filter(
                XPEvent.user_id == user_id,
                XPEvent.event_type == event_type,
                XPEvent.dedup_key == dedup_key,
            )
            .first()
        )


class StreakRecordRepository(BaseRepository[StreakRecord]):
    def __init__(self, db: Session) -> None:
        super().__init__(db, StreakRecord)

    def get_today(self, user_id: int = 1) -> StreakRecord | None:
        # Logical (cutoff-aware) day — must match the date gamification_engine
        # writes into StreakRecord.activity_date (#1818).
        today = get_logical_today()
        return (
            self._db.query(StreakRecord)
            .filter(StreakRecord.user_id == user_id, StreakRecord.activity_date == today)
            .first()
        )

    def get_or_create_today(self, xp_earned: int = 0, user_id: int = 1) -> tuple[StreakRecord, bool]:
        """Return today's record for the user, creating it if missing.

        Race-safe (#2139): the INSERT runs inside a SAVEPOINT, so a losing
        concurrent insert under the ``(user_id, activity_date)`` unique
        constraint (#2593) is translated into re-reading the winner instead
        of an IntegrityError bubbling up as a 500. Returns
        ``(record, created)``.
        """
        existing = self.get_today(user_id)
        if existing is not None:
            return existing, False
        record = StreakRecord(user_id=user_id, activity_date=get_logical_today(), xp_earned=xp_earned)
        try:
            with self._db.begin_nested():
                self._db.add(record)
                self._db.flush()
        except IntegrityError:
            # On most versions the savepoint rollback already detaches the
            # losing object; expunge defensively so a later flush can never
            # retry the failed insert.
            if record in self._db:
                self._db.expunge(record)
            winner = self.get_today(user_id)
            if winner is None:
                raise
            return winner, False
        self._db.refresh(record)
        return record, True


# ─── GitHub ──────────────────────────────────────────────────────────────────


class GitHubRepoRepository(BaseRepository[GitHubRepo]):
    def __init__(self, db: Session) -> None:
        super().__init__(db, GitHubRepo)

    def find_by_full_name(self, full_name: str) -> GitHubRepo | None:
        return self._db.query(GitHubRepo).filter(GitHubRepo.full_name == full_name).first()


class GitHubItemRepository(BaseRepository[GitHubItem]):
    def __init__(self, db: Session) -> None:
        super().__init__(db, GitHubItem)


# ─── Skill ───────────────────────────────────────────────────────────────────


class SkillRepository(BaseRepository[Skill]):
    def __init__(self, db: Session) -> None:
        super().__init__(db, Skill)

    def list_by_tag_ids(self, tag_ids: set[int]) -> list[Skill]:
        """Skills for the provided tag ids (used by skill-tree sync)."""
        return self._db.query(Skill).filter(Skill.tag_id.in_(tag_ids)).all()


# ─── Personal Streaks ────────────────────────────────────────────────────────


class StreakCheckInRepository(BaseRepository[StreakCheckIn]):
    def __init__(self, db: Session) -> None:
        super().__init__(db, StreakCheckIn)


# ─── Learning Paths ──────────────────────────────────────────────────────────


class LearningPathRepository(BaseRepository[LearningPath]):
    def __init__(self, db: Session) -> None:
        super().__init__(db, LearningPath)

    def list_visible(self, user_id: int) -> list[LearningPath]:
        """System catalog plus the user's own paths, in display order."""
        return (
            self._db.query(LearningPath)
            .filter((LearningPath.user_id.is_(None)) | (LearningPath.user_id == user_id))
            .order_by(LearningPath.sort_order, LearningPath.title)
            .all()
        )

    def get_by_slug(self, slug: str) -> LearningPath | None:
        return self._db.query(LearningPath).filter(LearningPath.slug == slug).first()


class ConceptRepository(BaseRepository[Concept]):
    def __init__(self, db: Session) -> None:
        super().__init__(db, Concept)

    def list_by_path(self, path_id: int) -> list[Concept]:
        return (
            self._db.query(Concept).filter(Concept.path_id == path_id).order_by(Concept.sort_order, Concept.title).all()
        )

    def list_by_paths(self, path_ids: list[int]) -> list[Concept]:
        """Concepts across several paths in one query (catalog-wide reads)."""
        if not path_ids:
            return []
        return (
            self._db.query(Concept)
            .filter(Concept.path_id.in_(path_ids))
            .order_by(Concept.sort_order, Concept.title)
            .all()
        )

    def list_edges(self, path_id: int) -> list[tuple[int, int]]:
        """``(concept_id, prerequisite_id)`` pairs for every concept in a path."""
        return [
            (row.concept_id, row.prerequisite_id)
            for row in self._db.query(concept_prerequisites)
            .join(Concept, Concept.id == concept_prerequisites.c.concept_id)
            .filter(Concept.path_id == path_id)
            .all()
        ]

    def list_edges_for_paths(self, path_ids: list[int]) -> list[tuple[int, int]]:
        """``(concept_id, prerequisite_id)`` pairs across several paths in one query."""
        if not path_ids:
            return []
        return [
            (row.concept_id, row.prerequisite_id)
            for row in self._db.query(concept_prerequisites)
            .join(Concept, Concept.id == concept_prerequisites.c.concept_id)
            .filter(Concept.path_id.in_(path_ids))
            .all()
        ]

    def get_by_path_and_slug(self, path_id: int, slug: str) -> Concept | None:
        return self._db.query(Concept).filter(Concept.path_id == path_id, Concept.slug == slug).first()

    def remove_edge(self, concept_id: int, prerequisite_id: int) -> bool:
        """Delete one ``(concept_id, prerequisite_id)`` prerequisite row.

        Returns True when a row was actually removed — the service maps False
        to a 404 (the edge never existed).
        """
        deleted = (
            self._db.query(concept_prerequisites)
            .filter(
                concept_prerequisites.c.concept_id == concept_id,
                concept_prerequisites.c.prerequisite_id == prerequisite_id,
            )
            .delete(synchronize_session=False)
        )
        return deleted > 0


class ConceptProgressRepository(BaseRepository[ConceptProgress]):
    def __init__(self, db: Session) -> None:
        super().__init__(db, ConceptProgress)

    def get_for(self, user_id: int, concept_id: int) -> ConceptProgress | None:
        return (
            self._db.query(ConceptProgress)
            .filter(ConceptProgress.user_id == user_id, ConceptProgress.concept_id == concept_id)
            .first()
        )

    def get_many(self, user_id: int, concept_ids: list[int]) -> dict[int, ConceptProgress]:
        if not concept_ids:
            return {}
        rows = (
            self._db.query(ConceptProgress)
            .filter(ConceptProgress.user_id == user_id, ConceptProgress.concept_id.in_(concept_ids))
            .all()
        )
        return {row.concept_id: row for row in rows}

    def list_for_user(self, user_id: int, path_id: int | None = None) -> list[ConceptProgress]:
        query = self._db.query(ConceptProgress).filter(ConceptProgress.user_id == user_id)
        if path_id is not None:
            query = query.join(Concept, Concept.id == ConceptProgress.concept_id).filter(Concept.path_id == path_id)
        return query.all()


# ─── Config ──────────────────────────────────────────────────────────────────


def scoped_config_key(base_key: str, user_id: int | None = 1) -> str:
    """Per-user ``system_config`` key (#2595).

    The table has no ``user_id`` column, so tenancy for vault-scoped
    preferences (inbox folder, templates folder) is expressed in the key
    itself: the bootstrap owner (``user_id == 1``) keeps the historical
    bare key — every existing row and config migration stays valid — and
    other users store under ``user:{id}:{base_key}``. Derived from the
    request's authenticated ``user_id`` only; a client can never supply the
    namespace directly.
    """
    if not user_id or int(user_id) <= 1:
        return base_key
    return f"user:{int(user_id)}:{base_key}"


class ConfigRepository:
    def __init__(self, db: Session) -> None:
        self._db = db

    def get_all_as_dict(self) -> dict[str, str]:
        rows = self._db.query(SystemConfig).all()
        return {r.key: r.value or "" for r in rows}

    def get(self, key: str) -> str | None:
        row = self._db.query(SystemConfig).filter(SystemConfig.key == key).first()
        return row.value if row else None

    def set(self, key: str, value: str) -> None:
        row = self._db.query(SystemConfig).filter(SystemConfig.key == key).first()
        if row:
            row.value = value
        else:
            self._db.add(SystemConfig(key=key, value=value))
        self._db.flush()
