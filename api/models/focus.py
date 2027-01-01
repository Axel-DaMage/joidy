"""Focus Mode v2 — server-side session persistence + deterministic ruleset (#1912, Phase 1).

Sessions are created by ``client_session_id`` (idempotent start — a retried
``POST /focus/sessions`` returns the same row), collect structured distraction
events and close via an explicit finish. The ruleset is *data* for future
Tauri/desktop enforcement (#1911): the backend stores and validates it but
never filters traffic itself.
"""

from datetime import datetime

from database import Base
from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Index, Integer, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

# ``status`` lifecycle: active → completed|abandoned. Stored as a plain
# String; the valid values are asserted in services.focus_service.
FOCUS_ACTIVE = "active"
FOCUS_COMPLETED = "completed"
FOCUS_ABANDONED = "abandoned"
FOCUS_STATUSES = (FOCUS_ACTIVE, FOCUS_COMPLETED, FOCUS_ABANDONED)

# Ruleset matching mode. blocklist = default-allow (block only matching
# rules); allowlist = default-deny (allow only matching rules).
MODE_BLOCKLIST = "blocklist"
MODE_ALLOWLIST = "allowlist"
RULESET_MODES = (MODE_BLOCKLIST, MODE_ALLOWLIST)

# Rule pattern semantics, enforced by the desktop shell — never by the API.
RULE_TYPE_DOMAIN = "domain"
RULE_TYPE_URL_PREFIX = "url_prefix"
RULE_TYPE_REGEX = "regex"
RULE_TYPES = (RULE_TYPE_DOMAIN, RULE_TYPE_URL_PREFIX, RULE_TYPE_REGEX)


class FocusSession(Base):
    """One focus/deep-work session with its distraction ledger."""

    __tablename__ = "focus_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    user_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    note_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("notes.id", ondelete="SET NULL"), nullable=True)
    # Optional link to a Learning Paths concept (#2720, epic #2713): the
    # study-flow UI starts focus sessions bound to the concept being studied.
    # The link is server-verified at start time and lets the gamification
    # layer count completed sessions as mastery evidence (and pay the
    # concept_study_session award) — it is never client-asserted XP.
    concept_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("concepts.id", ondelete="SET NULL"), nullable=True
    )
    # Client-generated idempotency key: retrying the start POST must return
    # the same session, never a duplicate (unique per user below).
    client_session_id: Mapped[str] = mapped_column(String(64), nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    ended_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    planned_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    elapsed_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    pomodoros_done: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default=FOCUS_ACTIVE)
    distraction_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # Structured ledger: [{"type": "blur"|"nav"|"idle"|"return"|"heartbeat",
    # "occurred_at": iso8601, "metadata": {...}}]. Bounded by the service.
    distraction_events: Mapped[list | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        UniqueConstraint("user_id", "client_session_id", name="uq_focus_session_user_client"),
        Index("ix_focus_sessions_user_started", "user_id", "started_at"),
        # FK on the SET NULL path: a note delete would otherwise seq scan
        # focus_sessions to null out note_id (#2279). Same for the concept
        # link (#2720), which is also the mastery-evidence lookup column.
        Index("ix_focus_sessions_note_id", "note_id"),
        Index("ix_focus_sessions_concept_id", "concept_id"),
    )


class FocusRuleSet(Base):
    """Per-user deterministic distraction filter — one row per user."""

    __tablename__ = "focus_rulesets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    user_id: Mapped[int] = mapped_column(Integer, nullable=False, unique=True, index=True)
    mode: Mapped[str] = mapped_column(String(16), nullable=False, default=MODE_BLOCKLIST)
    # [{"pattern": str, "type": "domain"|"url_prefix"|"regex"}]
    rules: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    name: Mapped[str] = mapped_column(String(64), nullable=False, default="Default")
    # Preset the ruleset derived from ("deep-work" | "study" | "open-work"),
    # None once the user customises it.
    preset: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())
