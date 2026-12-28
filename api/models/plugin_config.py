# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Obsidian Plugin Bridge database model (#767).

``obsidian_plugin_configs`` stores each installed Obsidian plugin discovered
under ``{OBSIDIAN_VAULT_PATH}/.obsidian/plugins/``. ``plugin_id`` is the
unique upsert key; plugins without a ``data.json`` file persist with an
empty JSON object (``{}``), never NULL.
"""

from datetime import datetime
from typing import Any

from database import Base
from sqlalchemy import JSON, DateTime, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column


class ObsidianPluginConfig(Base):
    __tablename__ = "obsidian_plugin_configs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    plugin_id: Mapped[str] = mapped_column(String(200), unique=True, nullable=False, index=True)
    plugin_name: Mapped[str] = mapped_column(String(255), nullable=False)
    version: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    author: Mapped[str | None] = mapped_column(String(255), nullable=True)
    config_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    discovered_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )
