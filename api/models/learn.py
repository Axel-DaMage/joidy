"""Learning Paths models — bottom-up mastery DAG (#2713, data model #2714).

A *learning path* is a curated curriculum (e.g. "JavaScript") decomposed into
*concepts* connected by *prerequisite edges* — a DAG, not a tree, because real
knowledge has multiple parents. The catalog (``is_system`` rows with
``user_id NULL``) is shared and read-only; each user carries their own
``ConceptProgress`` rows through the ``locked → available → mastered``
state machine. State is denormalized on the progress row for fast graph
reads; the API layer owns the propagation that maintains it.
"""

from datetime import datetime

from database import Base
from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Table,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

PROGRESS_STATES = ("locked", "available", "mastered")

__all__ = [
    "PROGRESS_STATES",
    "Concept",
    "ConceptProgress",
    "LearningPath",
    "concept_prerequisites",
]

# Prerequisite edge: ``concept_id`` requires ``prerequisite_id`` to be
# mastered first. Composite PK makes duplicate edges impossible; the CHECK
# keeps self-loops out (cycle-freedom beyond that is enforced by the
# seed/API validators, not the schema).
concept_prerequisites = Table(
    "concept_prerequisites",
    Base.metadata,
    Column(
        "concept_id",
        Integer,
        ForeignKey("concepts.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column(
        "prerequisite_id",
        Integer,
        ForeignKey("concepts.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    CheckConstraint("concept_id != prerequisite_id", name="ck_concept_prereq_not_self"),
    Index("ix_concept_prerequisites_prerequisite", "prerequisite_id"),
)


class LearningPath(Base):
    """A named curriculum topic ("JavaScript", "SQL").

    ``is_system`` rows come from the bundled seed loader and are immutable;
    ``user_id`` NULL marks the shared catalog, a concrete id marks a
    user-authored path (custom/AI-generated, #2713).
    """

    __tablename__ = "learning_paths"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    slug: Mapped[str] = mapped_column(String(100), nullable=False, unique=True, index=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    domain: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    icon: Mapped[str | None] = mapped_column(String(50), nullable=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    is_system: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    user_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    concepts: Mapped[list["Concept"]] = relationship(
        "Concept", back_populates="path", cascade="all, delete-orphan", order_by="Concept.sort_order"
    )


class Concept(Base):
    """A single node of a learning path — an atomic or composite study topic.

    ``study_items`` is the ordered checklist the learner works through;
    ``summary`` seeds the managed vault note. Prerequisite edges live in
    ``concept_prerequisites`` (``requires`` = concepts that must be mastered
    first; ``dependents`` = concepts blocked by this one).
    """

    __tablename__ = "concepts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    path_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("learning_paths.id", ondelete="CASCADE"), nullable=False, index=True
    )
    slug: Mapped[str] = mapped_column(String(150), nullable=False)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    study_items: Mapped[list | None] = mapped_column(JSON, nullable=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    is_system: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    user_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    path: Mapped[LearningPath] = relationship("LearningPath", back_populates="concepts")
    prerequisites: Mapped[list["Concept"]] = relationship(
        "Concept",
        secondary=concept_prerequisites,
        primaryjoin="Concept.id == concept_prerequisites.c.concept_id",
        secondaryjoin="Concept.id == concept_prerequisites.c.prerequisite_id",
        back_populates="dependents",
    )
    dependents: Mapped[list["Concept"]] = relationship(
        "Concept",
        secondary=concept_prerequisites,
        primaryjoin="Concept.id == concept_prerequisites.c.prerequisite_id",
        secondaryjoin="Concept.id == concept_prerequisites.c.concept_id",
        back_populates="prerequisites",
    )
    progress: Mapped[list["ConceptProgress"]] = relationship(
        "ConceptProgress", back_populates="concept", cascade="all, delete-orphan"
    )

    __table_args__ = (UniqueConstraint("path_id", "slug", name="uq_concepts_path_slug"),)


class ConceptProgress(Base):
    """Per-user mastery state for a concept.

    One row per (user, concept); materializes lazily on first interaction.
    ``state`` is the denormalized lock state — ``available`` means every
    prerequisite is mastered. ``done_items`` stores the completed
    ``study_items`` entries (indices into the concept's checklist).
    """

    __tablename__ = "concept_progress"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    user_id: Mapped[int] = mapped_column(Integer, nullable=False)
    concept_id: Mapped[int] = mapped_column(Integer, ForeignKey("concepts.id", ondelete="CASCADE"), nullable=False)
    state: Mapped[str] = mapped_column(String(20), default="locked", nullable=False)
    note_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    done_items: Mapped[list | None] = mapped_column(JSON, nullable=True)
    mastered_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    reset_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now(), nullable=False
    )

    concept: Mapped[Concept] = relationship("Concept", back_populates="progress")

    __table_args__ = (
        UniqueConstraint("user_id", "concept_id", name="uq_concept_progress_user_concept"),
        Index("ix_concept_progress_user_state", "user_id", "state"),
    )
