"""Deterministic seed curricula for Learning Paths (#2715, epic #2713).

Learning paths ship as **TOML documents** under
``api/seed_data/learning_paths/<slug>.toml`` — one file per path. TOML is
read with Python 3.12's stdlib ``tomllib`` (read-only, no dependency): the
project deliberately avoids a YAML engine for this kind of content, same
as the skill packs use flat frontmatter instead of YAML.

Format::

    slug = "javascript"           # must match the filename stem
    title = "JavaScript"
    domain = "software-development"
    description = "..."           # optional
    icon = "code"                 # optional lucide-style icon name
    sort_order = 10

    [[concepts]]
    slug = "js-variables-types"   # unique within the file
    title = "Variables y tipos primitivos"
    summary = "..."               # 1-3 sentences, seeds the vault note
    study_items = ["...", "..."]  # actionable checklist, non-empty
    source_url = "https://..."    # optional provenance link
    license = "CC-BY-SA"          # only when adapted from the source
    requires = ["js-strings"]     # slugs within the same file

``requires`` is the *prerequisite* direction — the concept may only be
unlocked once every listed concept is mastered. File order defines each
concept's ``sort_order``. ``source_url``/``license`` are catalog
provenance metadata: they are parsed and validated here but not persisted
(``models.learn.Concept`` carries no column for them yet — the API layer,
#2716, decides what to expose).

Two layers:

- :func:`load_seed_definitions` — pure parse + structural validation.
  Collects **every** problem (bad TOML, unknown keys, duplicate slugs,
  dangling ``requires``, self-edges, cycles via topological reduction)
  and raises :class:`SeedValidationError` once, listing them all. No DB
  access — ``scripts/check_learning_paths.py`` (docs-check CI job) and the
  api test suite gate on it, so an invalid seed can never be merged.
- :func:`sync_learning_path_seeds` — idempotent upsert into the shared
  catalog (``is_system=True``, ``user_id NULL``), called once from the
  api lifespan. Re-running converges to the same catalog: mutable fields
  (title/summary/study_items/sort_order) are refreshed on existing rows
  and each system concept's ``requires`` set is rewritten to match the
  file. It **never writes ``concept_progress``**; a seed concept removed
  from a file is deleted only while it carries no progress rows (the
  ``ondelete=CASCADE`` would otherwise destroy learner state) — one with
  progress is kept and logged.

Everything parse-side is stdlib-only and import-safe: the ORM imports live
inside :func:`sync_learning_path_seeds` so importing this module never
touches SQLAlchemy.
"""

from __future__ import annotations

import logging
import re
import tomllib
from pathlib import Path
from typing import TYPE_CHECKING, Any, TypeGuard

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

SEED_DIR = Path(__file__).resolve().parent.parent / "seed_data" / "learning_paths"

_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
_PATH_REQUIRED = frozenset({"slug", "title"})
_PATH_KEYS = frozenset({"slug", "title", "domain", "description", "icon", "sort_order", "concepts"})
_CONCEPT_REQUIRED = frozenset({"slug", "title"})
_CONCEPT_KEYS = frozenset({"slug", "title", "summary", "source_url", "license", "study_items", "requires"})


class SeedValidationError(ValueError):
    """Aggregated seed problems — ``.problems`` lists every finding."""

    def __init__(self, problems: list[str]) -> None:
        self.problems = list(problems)
        preview = "; ".join(self.problems[:5])
        more = f" (+{len(self.problems) - 5} more)" if len(self.problems) > 5 else ""
        super().__init__(f"{len(self.problems)} seed validation problem(s): {preview}{more}")


def _check_slug(slug: Any, *, where: str, problems: list[str]) -> TypeGuard[str]:
    if not isinstance(slug, str) or not _SLUG_RE.match(slug):
        problems.append(f"{where}: invalid slug {slug!r} (expected lowercase kebab-case)")
        return False
    return True


def _check_unknown_keys(raw: dict[str, Any], allowed: frozenset[str], *, where: str, problems: list[str]) -> None:
    unknown = sorted(set(raw) - allowed)
    if unknown:
        problems.append(f"{where}: unknown key(s) {unknown}")


def _str_list(value: Any) -> list[str] | None:
    """Return ``value`` as a list of non-empty strings, or None if malformed."""
    if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
        return None
    return list(value)


def _validate_concepts(raw_concepts: Any, *, file: str, problems: list[str]) -> list[dict[str, Any]]:
    """Validate the ``[[concepts]]`` array of one file; return normalized defs.

    Appends every problem found to ``problems`` — concept defs are still
    returned so callers can count content, but ``load_seed_definitions``
    raises when ``problems`` is non-empty.
    """
    where = f"{file}"
    if not isinstance(raw_concepts, list) or not raw_concepts:
        problems.append(f"{where}: 'concepts' must be a non-empty array of tables")
        return []

    concepts: list[dict[str, Any]] = []
    slugs: set[str] = set()
    # (slug, requires) per [[concepts]] entry — duplicates kept so each entry
    # reports its own dangling references.
    entries: list[tuple[str, list[str]]] = []
    requires_map: dict[str, set[str]] = {}
    for index, raw in enumerate(raw_concepts):
        cwhere = f"{file} concept #{index + 1}"
        if not isinstance(raw, dict):
            problems.append(f"{cwhere}: expected a TOML table, got {type(raw).__name__}")
            continue
        slug = raw.get("slug")
        if not _check_slug(slug, where=cwhere, problems=problems):
            continue
        cwhere = f"{file} concept {slug!r}"
        if slug in slugs:
            problems.append(f"{cwhere}: duplicate slug in path file")
        slugs.add(slug)
        _check_unknown_keys(raw, _CONCEPT_KEYS, where=cwhere, problems=problems)
        missing = sorted(_CONCEPT_REQUIRED - set(raw))
        if missing:
            problems.append(f"{cwhere}: missing required key(s) {missing}")
        title = raw.get("title")
        if not isinstance(title, str) or not title.strip():
            problems.append(f"{cwhere}: 'title' must be a non-empty string")
        summary = raw.get("summary")
        if summary is not None and not isinstance(summary, str):
            problems.append(f"{cwhere}: 'summary' must be a string")
        source_url = raw.get("source_url")
        if source_url is not None and (
            not isinstance(source_url, str) or not source_url.startswith(("http://", "https://"))
        ):
            problems.append(f"{cwhere}: 'source_url' must be an http(s) URL, got {source_url!r}")
        license_ = raw.get("license")
        if license_ is not None and not isinstance(license_, str):
            problems.append(f"{cwhere}: 'license' must be a string")

        study_items = _str_list(raw.get("study_items"))
        requires = _str_list(raw.get("requires", []))
        if study_items is None or not study_items:
            leaf = "leaf " if raw.get("requires") in (None, []) else ""
            problems.append(f"{cwhere}: {leaf}concept must define a non-empty 'study_items' checklist")
        if requires is None:
            problems.append(f"{cwhere}: 'requires' must be a list of slug strings")
            requires = []
        if slug in requires:
            problems.append(f"{cwhere}: cannot require itself")
        entries.append((slug, requires))
        requires_map.setdefault(slug, set()).update(requires)
        concepts.append(
            {
                "slug": slug,
                "title": title.strip() if isinstance(title, str) else "",
                "summary": summary,
                "study_items": study_items or [],
                "requires": requires,
                "source_url": source_url,
                "license": license_,
                "sort_order": index,
            }
        )

    # Dangling references: every `requires` must resolve inside the file.
    for slug, requires in entries:
        for req in requires:
            if req not in requires_map:
                problems.append(f"{file} concept {slug!r}: dangling requires {req!r} (unknown slug)")

    # Cycle check via level-by-level topological reduction: iteratively
    # resolve every node whose prerequisites are already resolved — the
    # leftover (if any) is the set of nodes on or downstream of a cycle.
    resolved: set[str] = set()
    remaining = set(requires_map)
    while remaining:
        ready = {s for s in remaining if all(r in resolved for r in requires_map[s])}
        if not ready:
            problems.append(f"{file}: prerequisite graph is cyclic — unresolvable concepts: {sorted(remaining)}")
            break
        resolved |= ready
        remaining -= ready
    return concepts


def _parse_seed_file(path: Path, problems: list[str]) -> dict[str, Any] | None:
    """Parse one ``<slug>.toml`` into a normalized definition dict.

    Returns ``None`` when the file cannot contribute a definition at all
    (unreadable, not a TOML table, invalid path-level metadata). Field-level
    problems are appended to ``problems`` regardless.
    """
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        problems.append(f"{path.name}: cannot parse TOML: {exc}")
        return None
    if not isinstance(raw, dict):
        problems.append(f"{path.name}: expected a TOML table at top level")
        return None

    _check_unknown_keys(raw, _PATH_KEYS, where=path.name, problems=problems)
    missing = sorted(_PATH_REQUIRED - set(raw))
    if missing:
        problems.append(f"{path.name}: missing required key(s) {missing}")
        return None
    slug = raw["slug"]
    if not _check_slug(slug, where=path.name, problems=problems):
        return None
    if slug != path.stem:
        problems.append(f"{path.name}: 'slug' {slug!r} must match the filename stem")
    title = raw["title"]
    if not isinstance(title, str) or not title.strip():
        problems.append(f"{path.name}: 'title' must be a non-empty string")
        return None
    for key in ("domain", "description", "icon"):
        if raw.get(key) is not None and not isinstance(raw[key], str):
            problems.append(f"{path.name}: '{key}' must be a string")
    sort_order = raw.get("sort_order", 0)
    if not isinstance(sort_order, int) or isinstance(sort_order, bool):
        problems.append(f"{path.name}: 'sort_order' must be an integer")
        sort_order = 0

    concepts = _validate_concepts(raw.get("concepts"), file=path.name, problems=problems)
    return {
        "slug": slug,
        "title": title.strip(),
        "domain": raw.get("domain"),
        "description": raw.get("description"),
        "icon": raw.get("icon"),
        "sort_order": sort_order,
        "source_file": path.name,
        "concepts": concepts,
    }


def load_seed_definitions(seed_dir: Path | None = None) -> list[dict[str, Any]]:
    """Parse and validate every ``*.toml`` under ``seed_dir`` (default SEED_DIR).

    Returns the normalized path definitions sorted by filename. Raises
    :class:`SeedValidationError` listing **all** problems found across all
    files — duplicate path/concept slugs, dangling ``requires``, self-edges,
    cycles, empty ``study_items``, malformed fields. A missing or empty
    directory returns ``[]`` (callers that require content assert it).
    """
    directory = seed_dir if seed_dir is not None else SEED_DIR
    if not directory.is_dir():
        return []

    problems: list[str] = []
    defs: list[dict[str, Any]] = []
    seen_slugs: dict[str, str] = {}
    for path in sorted(directory.glob("*.toml")):
        defn = _parse_seed_file(path, problems)
        if defn is None:
            continue
        prev = seen_slugs.get(defn["slug"])
        if prev is not None:
            problems.append(f"{path.name}: path slug {defn['slug']!r} already used by {prev}")
            continue
        seen_slugs[defn["slug"]] = path.name
        defs.append(defn)

    if problems:
        raise SeedValidationError(problems)
    return defs


def sync_learning_path_seeds(db: Session) -> dict[str, int]:
    """Idempotently upsert the bundled seed catalog into the database.

    Paths are matched by ``slug`` (system catalog rows only:
    ``user_id IS NULL``), concepts by ``(path_id, slug)``, and edges are
    converged into ``concept_prerequisites``. Re-running with unchanged
    seeds only reports ``paths_updated``/``concepts_updated`` — it creates
    no rows and adds no edges. Never writes ``concept_progress``.

    A slug already taken by a user-authored path is left alone (logged and
    skipped); a non-system concept colliding with a seed slug is reused for
    edge resolution but never mutated.

    Returns a summary dict of row counts.
    """
    # Deferred imports keep this module importable without SQLAlchemy —
    # scripts/check_learning_paths.py runs the parse layer in a stdlib-only
    # CI job.
    from models.learn import Concept, ConceptProgress, LearningPath  # noqa: PLC0415

    summary = {
        "paths_created": 0,
        "paths_updated": 0,
        "concepts_created": 0,
        "concepts_updated": 0,
        "concepts_removed": 0,
        "edges_added": 0,
        "edges_removed": 0,
    }

    for defn in load_seed_definitions(SEED_DIR):
        path = db.query(LearningPath).filter(LearningPath.slug == defn["slug"], LearningPath.user_id.is_(None)).first()
        if path is None:
            taken = db.query(LearningPath.id).filter(LearningPath.slug == defn["slug"]).first()
            if taken is not None:
                logger.warning(
                    "learn seeds: slug %r is held by a user-authored path — skipping %s",
                    defn["slug"],
                    defn["source_file"],
                )
                continue
            path = LearningPath(
                slug=defn["slug"],
                title=defn["title"],
                domain=defn["domain"],
                description=defn["description"],
                icon=defn["icon"],
                sort_order=defn["sort_order"],
                is_system=True,
                user_id=None,
            )
            db.add(path)
            db.flush()
            summary["paths_created"] += 1
        else:
            path.title = defn["title"]
            path.domain = defn["domain"]
            path.description = defn["description"]
            path.icon = defn["icon"]
            path.sort_order = defn["sort_order"]
            summary["paths_updated"] += 1

        existing = {c.slug: c for c in db.query(Concept).filter(Concept.path_id == path.id)}
        seen: set[str] = set()
        by_slug: dict[str, Any] = {}
        for index, cdef in enumerate(defn["concepts"]):
            slug = cdef["slug"]
            seen.add(slug)
            concept = existing.get(slug)
            if concept is None:
                concept = Concept(
                    path_id=path.id,
                    slug=slug,
                    title=cdef["title"],
                    summary=cdef["summary"],
                    study_items=cdef["study_items"],
                    sort_order=index,
                    is_system=True,
                    user_id=None,
                )
                db.add(concept)
                summary["concepts_created"] += 1
            elif concept.is_system and concept.user_id is None:
                concept.title = cdef["title"]
                concept.summary = cdef["summary"]
                concept.study_items = cdef["study_items"]
                concept.sort_order = index
                summary["concepts_updated"] += 1
            else:
                logger.warning(
                    "learn seeds: concept slug %r in path %r is user content — reusing, not mutating",
                    slug,
                    defn["slug"],
                )
            by_slug[slug] = concept
        db.flush()  # materialize ids before wiring edges / counting stale rows

        # Remove system concepts that disappeared from the seed file — unless
        # they still carry learner progress: deleting them would cascade
        # through concept_prerequisites/concept_progress and destroy state.
        for slug, concept in existing.items():
            if slug in seen or not concept.is_system or concept.user_id is not None:
                continue
            has_progress = (
                db.query(ConceptProgress.id).filter(ConceptProgress.concept_id == concept.id).first() is not None
            )
            if has_progress:
                logger.warning(
                    "learn seeds: keeping stale concept %r (path %r) — learner progress exists",
                    slug,
                    defn["slug"],
                )
                continue
            db.delete(concept)
            summary["concepts_removed"] += 1

        # Edges: a system concept's `requires` set is owned by the seed file.
        # Mutating via the relationship (not raw SQL) keeps SQLAlchemy's
        # in-memory collection in sync, so a second sync in the same session
        # is a true no-op.
        for cdef in defn["concepts"]:
            concept = by_slug[cdef["slug"]]
            if not concept.is_system or concept.user_id is not None:
                continue
            desired = {by_slug[s] for s in cdef["requires"]}
            current = set(concept.prerequisites)
            for prereq in sorted(desired - current, key=lambda c: c.id):
                concept.prerequisites.append(prereq)
                summary["edges_added"] += 1
            for prereq in sorted(current - desired, key=lambda c: c.id):
                concept.prerequisites.remove(prereq)
                summary["edges_removed"] += 1

    db.commit()
    return summary


__all__ = [
    "SEED_DIR",
    "SeedValidationError",
    "load_seed_definitions",
    "sync_learning_path_seeds",
]
