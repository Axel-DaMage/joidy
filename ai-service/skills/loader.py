# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Agent skill-pack loader and registry (#2550, epic #2548).

Skill packs are **versioned markdown documents** under
``ai-service/skills/packs/*.md`` carrying a small line-oriented frontmatter
block (same convention as vault notes — ``key: value`` lines, comma-separated
lists, no YAML engine):

.. code-block:: text

    ---
    pack: obsidian-vault
    version: 1
    release: 2.5.1
    description: one-line summary
    sources: docs/vault-format.md, api/services/joidy_vault_writer.py
    claims: JOIDY_VAULT_PATH, resolve_confined_source_path
    ---

``sources`` lists the repo files the pack was grounded in and ``claims``
lists identifiers the pack asserts exist — both are mechanically verified by
``scripts/check_agent_skills.py`` in the docs-check CI job, which also keeps
the served bundle (``api/agent_docs/``) byte-identical to these packs.

Integration point (post-#2549 agent tool loop)
----------------------------------------------
This module is deliberately decoupled from ``main.py`` / ``clients/`` so the
agent loop being built in #2549 can wire it in without conflicts:

- **Prompt injection**: call :func:`render_system_prompt_block` and append the
  result to the system prompt (``clients/prompts.py`` style — tag the block as
  trusted system content, NOT inside ``<personal_context>``).
- **On-demand retrieval**: the API exposes the same corpus at
  ``GET /agent/docs`` / ``GET /agent/docs/{id}`` (``api/routers/agent_docs.py``,
  internal auth), so the agent can also fetch packs and repo docs lazily as a
  tool instead of paying the prompt cost up front.

Everything here is stdlib-only and import-safe: loading the package never
touches the network, the DB, or provider clients.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

logger = logging.getLogger(__name__)

PACKS_DIR = Path(__file__).resolve().parent / "packs"

# Flat frontmatter, identical in spirit to vault notes
# (``joidy_vault_writer._split_frontmatter``): ``---`` fences, one ``key:
# value`` per line, comma-separated lists for ``sources``/``claims``.
_FENCE = "---"
_LIST_KEYS = frozenset({"sources", "claims"})
_REQUIRED_KEYS = frozenset({"pack", "version", "release", "description"})
_PACK_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
_RELEASE_RE = re.compile(r"^\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?$")


class SkillPackError(ValueError):
    """Raised when a pack file is missing or its frontmatter is malformed."""


@dataclass(frozen=True)
class SkillPack:
    """One parsed skill pack."""

    name: str
    version: int
    release: str
    description: str
    sources: tuple[str, ...] = field(default_factory=tuple)
    claims: tuple[str, ...] = field(default_factory=tuple)
    body: str = ""
    path: Path | None = None

    @property
    def token_estimate(self) -> int:
        """Rough prompt-size estimate (~4 chars/token) for budgeting."""
        return max(1, len(self.body) // 4)


def _parse_frontmatter(raw: str, *, path: Path) -> tuple[dict[str, str], str]:
    """Split ``raw`` into (frontmatter dict, body).

    Mirrors the vault convention: the first line must be ``---``, followed by
    ``key: value`` lines until the closing ``---``. A file without a leading
    fence has no frontmatter — packs are required to have one, so the caller
    treats that as an error.
    """
    lines = raw.splitlines()
    if not lines or lines[0].strip() != _FENCE:
        raise SkillPackError(f"{path.name}: missing leading '---' frontmatter fence")
    meta: dict[str, str] = {}
    end = -1
    for i, line in enumerate(lines[1:], start=1):
        if line.strip() == _FENCE:
            end = i
            break
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, sep, value = line.partition(":")
        if not sep:
            raise SkillPackError(f"{path.name}:{i + 1}: malformed frontmatter line {line!r}")
        meta[key.strip()] = value.strip()
    if end < 0:
        raise SkillPackError(f"{path.name}: unterminated frontmatter block")
    return meta, "\n".join(lines[end + 1 :]).strip()


def _split_list(value: str) -> tuple[str, ...]:
    """Parse a comma-separated frontmatter list (``a, b, c`` or ``[a, b]``)."""
    value = value.strip()
    if value.startswith("[") and value.endswith("]"):
        value = value[1:-1]
    return tuple(item.strip() for item in value.split(",") if item.strip())


def _validate_meta(meta: dict[str, str], *, path: Path) -> SkillPack:
    missing = _REQUIRED_KEYS - meta.keys()
    if missing:
        raise SkillPackError(f"{path.name}: frontmatter missing required keys: {sorted(missing)}")
    name = meta["pack"]
    if not _PACK_NAME_RE.match(name):
        raise SkillPackError(f"{path.name}: invalid pack name {name!r}")
    if name != path.stem:
        raise SkillPackError(f"{path.name}: pack name {name!r} must match the filename")
    try:
        version = int(meta["version"])
    except ValueError as exc:
        raise SkillPackError(f"{path.name}: 'version' must be an integer, got {meta['version']!r}") from exc
    if version < 1:
        raise SkillPackError(f"{path.name}: 'version' must be >= 1")
    release = meta["release"]
    if not _RELEASE_RE.match(release):
        raise SkillPackError(f"{path.name}: 'release' must look like a semver (e.g. 2.5.1), got {release!r}")
    return SkillPack(
        name=name,
        version=version,
        release=release,
        description=meta["description"],
        sources=_split_list(meta.get("sources", "")),
        claims=_split_list(meta.get("claims", "")),
        path=path,
    )


def parse_pack(path: Path) -> SkillPack:
    """Read and validate one pack file."""
    raw = path.read_text(encoding="utf-8")
    meta, body = _parse_frontmatter(raw, path=path)
    pack = _validate_meta(meta, path=path)
    return SkillPack(
        name=pack.name,
        version=pack.version,
        release=pack.release,
        description=pack.description,
        sources=pack.sources,
        claims=pack.claims,
        body=body,
        path=path,
    )


@lru_cache(maxsize=1)
def _load_all() -> dict[str, SkillPack]:
    """Parse every ``*.md`` under ``PACKS_DIR`` once (lazy, cached)."""
    packs: dict[str, SkillPack] = {}
    if not PACKS_DIR.is_dir():
        logger.warning("skill packs directory missing: %s", PACKS_DIR)
        return packs
    for path in sorted(PACKS_DIR.glob("*.md")):
        # Skip hidden files/dirs *within* the pack root only. Checking the
        # absolute ``path.parts`` would exclude every pack whenever any
        # ancestor directory starts with "." (e.g. running inside
        # ``.devin-worktrees`` or a dotted checkout) — the repo's own
        # location is not a property of the pack (#2664).
        if any(part.startswith(".") for part in path.relative_to(PACKS_DIR).parts):
            continue
        pack = parse_pack(path)
        if pack.name in packs:
            raise SkillPackError(f"duplicate pack name {pack.name!r}")
        packs[pack.name] = pack
    return packs


def list_packs() -> list[SkillPack]:
    """All available packs, sorted by name."""
    return list(_load_all().values())


def get_pack(name: str) -> SkillPack:
    """Return the pack named ``name`` or raise ``KeyError``."""
    packs = _load_all()
    if name not in packs:
        raise KeyError(f"unknown skill pack: {name!r} (available: {sorted(packs)})")
    return packs[name]


def reload_packs() -> None:
    """Drop the parse cache so the next call re-reads disk (tests, hot-edit)."""
    _load_all.cache_clear()


def render_system_prompt_block(pack_names: list[str] | None = None) -> str:
    """Render packs as a system-prompt-ready block.

    The block is wrapped in ``<joidy_skills>`` — a *trusted* tag. It must be
    injected into the system prompt directly (see module docstring), never
    concatenated inside ``<personal_context>``/``<retrieved_notes>``, which the
    chat prompt explicitly marks as untrusted user data.

    ``pack_names=None`` renders every pack in name order.
    """
    packs = _load_all()
    names = pack_names if pack_names is not None else sorted(packs)
    sections: list[str] = []
    for name in names:
        pack = packs.get(name)
        if pack is None:
            raise KeyError(f"unknown skill pack: {name!r} (available: {sorted(packs)})")
        tag = f'<skill name="{pack.name}" version="{pack.version}" release="{pack.release}">'
        sections.append(f"{tag}\n{pack.body}\n</skill>")
    if not sections:
        return ""
    return "<joidy_skills>\n" + "\n\n".join(sections) + "\n</joidy_skills>"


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
