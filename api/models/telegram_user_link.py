from datetime import datetime

from database import Base
from sqlalchemy import BigInteger, DateTime, Index, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column


class TelegramUserLink(Base):
    """Maps a Telegram sender to a joidy user (#2594).

    One bot serves every account in multi-user deployments: ``POST
    /telegram/link`` (authenticated) creates a *pending* row carrying only a
    random ``link_code``; the sender then claims it inside Telegram with
    ``/link <code>``, which fills ``telegram_user_id``/``chat_id`` and makes
    the row the authoritative routing entry used by ``handle_update``.

    Pending rows keep ``telegram_user_id`` NULL — several pending links can
    coexist because the unique index tolerates NULLs, but at most one
    *claimed* link exists per telegram sender and per ``link_code``.
    """

    __tablename__ = "telegram_user_links"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    # NULL while the link is pending (code generated, not yet claimed).
    user_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    telegram_user_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    # Last seen chat for proactive sends (nags). Telegram chat ids equal the
    # user id for private chats but tracking it costs nothing and stays
    # correct if a linked sender ever uses a group.
    chat_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    link_code: Mapped[str | None] = mapped_column(String(16), nullable=True)
    code_expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        Index("uq_telegram_user_links_telegram_user_id", "telegram_user_id", unique=True),
        Index("uq_telegram_user_links_link_code", "link_code", unique=True),
    )
