# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Joidy agent skill packs (#2550, epic #2548).

See :mod:`skills.loader` for the registry API and the post-#2549 prompt
injection contract.
"""

from skills.loader import (
    PACKS_DIR,
    SkillPack,
    SkillPackError,
    get_pack,
    list_packs,
    parse_pack,
    reload_packs,
    render_system_prompt_block,
)

__all__ = [
    "PACKS_DIR",
    "SkillPack",
    "SkillPackError",
    "get_pack",
    "list_packs",
    "parse_pack",
    "reload_packs",
    "render_system_prompt_block",
]
