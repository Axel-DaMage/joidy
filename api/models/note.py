from datetime import datetime

from database import Base
from pgvector.sqlalchemy import Vector
from sqlalchemy import DateTime, ForeignKey, Index, Integer, LargeBinary, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, backref, mapped_column, relationship


class NoteEmbedding(Base):
    __tablename__ = "note_embeddings"

    note_id: Mapped[int] = mapped_column(Integer, ForeignKey("notes.id", ondelete="CASCADE"), primary_key=True)
    embedding = mapped_column(Vector(768))  # Using Gemini embedding size by default, or adapt if necessary
    # Denormalized owner id so vector similarity scans can scope by user
    # without joining notes (#2591).
    user_id: Mapped[int] = mapped_column(Integer, nullable=False, default=1, index=True)

    __table_args__ = (
        Index(
            "ix_note_embeddings_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )


class Note(Base):
    __tablename__ = "notes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    content: Mapped[str] = mapped_column(Text, default="")
    # Indexed: sync/stats queries filter on source (joidy | obsidian) (#2019).
    source: Mapped[str] = mapped_column(String(50), default="joidy", index=True)
    source_path: Mapped[str | None] = mapped_column(String(1000), nullable=True, index=True)
    crdt_state: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    # Owner of the row; 1 is the bootstrap admin every pre-multi-user row
    # backfills to (#2591, epic #2554).
    user_id: Mapped[int] = mapped_column(Integer, nullable=False, default=1, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())

    tags: Mapped[list["NoteTag"]] = relationship("NoteTag", back_populates="note", cascade="all, delete-orphan")
    shares: Mapped[list["NoteShare"]] = relationship(
        "NoteShare", back_populates="note", cascade="all, delete-orphan", passive_deletes=True
    )

    __table_args__ = (
        # Notes are frequently listed/ordered by these timestamps (#403).
        Index("ix_notes_created_at", "created_at"),
        Index("ix_notes_updated_at", "updated_at"),
    )


class Tag(Base):
    __tablename__ = "tags"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    # Tag names are unique *per user* — different accounts may reuse the same
    # name without colliding (#2591).
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    user_id: Mapped[int] = mapped_column(Integer, nullable=False, default=1, index=True)
    parent_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("tags.id", ondelete="SET NULL"), nullable=True)
    color: Mapped[str] = mapped_column(String(20), default="#888888")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    notes: Mapped[list["NoteTag"]] = relationship("NoteTag", back_populates="tag", cascade="all, delete-orphan")
    children: Mapped[list["Tag"]] = relationship("Tag", back_populates="parent")
    parent: Mapped["Tag | None"] = relationship("Tag", back_populates="children", remote_side="Tag.id")

    __table_args__ = (
        UniqueConstraint("user_id", "name", name="uq_tags_user_name"),
        # FK on the SET NULL path: a parent-tag delete would otherwise seq
        # scan tags to null out children (#2279).
        Index("ix_tags_parent_id", "parent_id"),
    )


class NoteTag(Base):
    __tablename__ = "note_tags"

    note_id: Mapped[int] = mapped_column(Integer, ForeignKey("notes.id", ondelete="CASCADE"), primary_key=True)
    tag_id: Mapped[int] = mapped_column(Integer, ForeignKey("tags.id", ondelete="CASCADE"), primary_key=True)
    # Owner id denormalized from the note so scoped deletes/rebuilds never
    # join back to notes (#2591).
    user_id: Mapped[int] = mapped_column(Integer, nullable=False, default=1, index=True)

    note: Mapped["Note"] = relationship("Note", back_populates="tags")
    tag: Mapped["Tag"] = relationship("Tag", back_populates="notes")

    __table_args__ = (
        # The composite PK (note_id, tag_id) does not serve tag_id lookups;
        # a tag delete would otherwise seq scan note_tags (#2279).
        Index("ix_note_tags_tag_id", "tag_id"),
    )


class NoteLink(Base):
    """Stores connections between notes (WikiLinks)."""

    __tablename__ = "note_links"

    source_note_id: Mapped[int] = mapped_column(Integer, ForeignKey("notes.id", ondelete="CASCADE"), primary_key=True)
    target_note_id: Mapped[int] = mapped_column(Integer, ForeignKey("notes.id", ondelete="CASCADE"), primary_key=True)
    # Owner id — links only ever connect notes of the same user (#2591).
    user_id: Mapped[int] = mapped_column(Integer, nullable=False, default=1, index=True)

    # Optional: context where the link was found
    context_text: Mapped[str | None] = mapped_column(Text, nullable=True)

    source_note: Mapped["Note"] = relationship(
        "Note", foreign_keys=[source_note_id], backref=backref("out_links", cascade="all, delete-orphan")
    )
    target_note: Mapped["Note"] = relationship(
        "Note", foreign_keys=[target_note_id], backref=backref("in_links", cascade="all, delete-orphan")
    )

    __table_args__ = (
        # The composite PK (source_note_id, target_note_id) covers lookups by
        # source, but backlink queries filter on target_note_id alone (#403).
        Index("ix_note_links_target_note_id", "target_note_id"),
    )


class TagCooccurrence(Base):
    __tablename__ = "tag_cooccurrences"

    tag_a_id: Mapped[int] = mapped_column(Integer, ForeignKey("tags.id", ondelete="CASCADE"), primary_key=True)
    tag_b_id: Mapped[int] = mapped_column(Integer, ForeignKey("tags.id", ondelete="CASCADE"), primary_key=True)
    # Owner id — co-occurrences are computed per user (#2591).
    user_id: Mapped[int] = mapped_column(Integer, nullable=False, default=1, index=True)
    weight: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        # The composite PK (tag_a_id, tag_b_id) does not serve tag_b_id
        # lookups; a tag delete would otherwise seq scan (#2279).
        Index("ix_tag_cooccurrences_tag_b_id", "tag_b_id"),
    )


class EmbeddingFailure(Base):
    __tablename__ = "embedding_failures"

    note_id: Mapped[int] = mapped_column(Integer, ForeignKey("notes.id", ondelete="CASCADE"), primary_key=True)
    # Owner id — dead-letter listings scope per user (#2591).
    user_id: Mapped[int] = mapped_column(Integer, nullable=False, default=1, index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str] = mapped_column(Text, default="")
    next_retry_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        # The retry scheduler filters/orders by next_retry_at (#403).
        Index("ix_embedding_failures_next_retry_at", "next_retry_at"),
    )


class NoteShare(Base):
    """Per-note collaborator share links and permissions (#771)."""

    __tablename__ = "note_shares"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    note_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("notes.id", ondelete="CASCADE"), nullable=False, index=True
    )
    share_token: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    # Owner of the shared note — share management routes scope per user; the
    # public token resolution itself stays unscoped (the token IS the
    # credential) (#2591).
    user_id: Mapped[int] = mapped_column(Integer, nullable=False, default=1, index=True)
    role: Mapped[str] = mapped_column(String(20), nullable=False, default="viewer")  # viewer | editor
    label: Mapped[str | None] = mapped_column(String(200), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    note: Mapped["Note"] = relationship("Note", back_populates="shares")
