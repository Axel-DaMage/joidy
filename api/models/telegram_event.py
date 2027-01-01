from datetime import datetime

from database import Base
from sqlalchemy import BigInteger, DateTime, Index, Integer, String, Text, func, text
from sqlalchemy.orm import Mapped, mapped_column


class TelegramEvent(Base):
    """Persisted log of every interaction received on /telegram/webhook (#1132).

    One row per incoming Telegram update (command or plain message). Used for
    auditing, webhook retry de-duplication (``update_id``) and debugging:
    ``status`` records how the update ended (``processed``, ``ignored``,
    ``unauthorized``, ``error``) and ``response`` stores the reply that was
    sent back to the chat.
    """

    __tablename__ = "telegram_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    update_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    telegram_user_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    # Resolved joidy owner (#2594). NULL for senders that map to no account
    # (unmapped/unauthorized) — unlike the other tenancy columns there is
    # no sensible default.
    user_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    chat_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    command: Mapped[str] = mapped_column(String(32), default="")
    message_text: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="received")
    response: Mapped[str] = mapped_column(Text, default="")
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    # index=True: retention pruning deletes by created_at range (#2279); the
    # composite ix_telegram_events_status_created cannot serve that filter.
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), nullable=False, index=True)

    __table_args__ = (
        Index("ix_telegram_events_status_created", "status", "created_at"),
        Index("ix_telegram_events_command", "command"),
        # Exactly-once claim (#2139): at most one non-'ignored' row per
        # update_id — handle_update inserts status='received' as the claim
        # before running any command, so parallel deliveries/retries lose
        # the insert instead of duplicating side effects. 'ignored' rows
        # are exempt so a deduplicated delivery can still be logged; NULL
        # update_ids are never deduped.
        Index(
            "uq_telegram_events_update_id",
            "update_id",
            unique=True,
            postgresql_where=text("status <> 'ignored'"),
            sqlite_where=text("status <> 'ignored'"),
        ),
    )
