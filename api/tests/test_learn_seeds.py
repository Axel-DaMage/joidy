"""Seed-curriculum tests for Learning Paths (#2715).

Covers the bundled TOML catalog (``api/seed_data/learning_paths/*.toml``),
the pure parse/validate layer (``load_seed_definitions`` — also exercised
by ``scripts/check_learning_paths.py`` in CI) and the idempotent DB sync
(``sync_learning_path_seeds``) the lifespan runs at startup.
"""

import pytest
import repositories
from models.learn import Concept, ConceptProgress, LearningPath, concept_prerequisites
from services import learn_seed_service
from services.learn_seed_service import (
    SeedValidationError,
    load_seed_definitions,
    sync_learning_path_seeds,
)
from sqlalchemy import func

MINI_SEED_V1 = """\
slug = "mini"
title = "Mini path"

[[concepts]]
slug = "a"
title = "A"
study_items = ["item a"]

[[concepts]]
slug = "b"
title = "B"
study_items = ["item b"]
requires = ["a"]
"""

MINI_SEED_V2 = """\
slug = "mini"
title = "Mini path"
description = "edited"

[[concepts]]
slug = "a"
title = "A"
study_items = ["item a"]

[[concepts]]
slug = "b"
title = "B renamed"
study_items = ["item b"]
"""


def _write_seed(tmp_path, name: str, text: str) -> None:
    (tmp_path / name).write_text(text, encoding="utf-8")


def _problems(exc: pytest.ExceptionInfo) -> str:
    return " | ".join(exc.value.problems)


# ─── Bundled catalog ─────────────────────────────────────────────────────────


def test_shipped_seeds_parse_validate_and_are_acyclic() -> None:
    """The big content regression gate: every shipped seed must be a valid DAG."""
    defs = load_seed_definitions()
    assert len(defs) >= 3
    assert max(len(d["concepts"]) for d in defs) >= 15
    for defn in defs:
        slugs = [c["slug"] for c in defn["concepts"]]
        assert len(slugs) == len(set(slugs)), f"{defn['slug']}: duplicate concept slugs"
        slug_set = set(slugs)
        for concept in defn["concepts"]:
            assert concept["study_items"], f"{concept['slug']}: empty study_items"
            assert set(concept["requires"]) <= slug_set, f"{concept['slug']}: dangling requires"
        # A DAG admits a level order — the loader already enforces this, but
        # assert it explicitly so the invariant is visible in the test name.
        resolved: set[str] = set()
        pending = {c["slug"]: set(c["requires"]) for c in defn["concepts"]}
        while pending:
            ready = {s for s, reqs in pending.items() if reqs <= resolved}
            assert ready, f"{defn['slug']}: cyclic prerequisite graph: {sorted(pending)}"
            resolved |= ready
            for slug in ready:
                pending.pop(slug)


# ─── Validation rejections ────────────────────────────────────────────────────


def test_rejects_duplicate_concept_slug(tmp_path) -> None:
    _write_seed(
        tmp_path,
        "dup.toml",
        """\
slug = "dup"
title = "Dup"

[[concepts]]
slug = "a"
title = "A"
study_items = ["x"]

[[concepts]]
slug = "a"
title = "A2"
study_items = ["y"]
""",
    )
    with pytest.raises(SeedValidationError) as exc:
        load_seed_definitions(tmp_path)
    assert "duplicate slug" in _problems(exc)


def test_rejects_dangling_requires(tmp_path) -> None:
    _write_seed(
        tmp_path,
        "dangling.toml",
        """\
slug = "dangling"
title = "Dangling"

[[concepts]]
slug = "a"
title = "A"
study_items = ["x"]
requires = ["ghost"]
""",
    )
    with pytest.raises(SeedValidationError) as exc:
        load_seed_definitions(tmp_path)
    assert "dangling requires" in _problems(exc)


def test_rejects_cycle(tmp_path) -> None:
    _write_seed(
        tmp_path,
        "cycle.toml",
        """\
slug = "cycle"
title = "Cycle"

[[concepts]]
slug = "a"
title = "A"
study_items = ["x"]
requires = ["b"]

[[concepts]]
slug = "b"
title = "B"
study_items = ["y"]
requires = ["a"]
""",
    )
    with pytest.raises(SeedValidationError) as exc:
        load_seed_definitions(tmp_path)
    assert "cyclic" in _problems(exc)


def test_rejects_leaf_with_empty_study_items(tmp_path) -> None:
    _write_seed(
        tmp_path,
        "leaf.toml",
        """\
slug = "leaf"
title = "Leaf"

[[concepts]]
slug = "a"
title = "A"
study_items = []
requires = []
""",
    )
    with pytest.raises(SeedValidationError) as exc:
        load_seed_definitions(tmp_path)
    assert "leaf concept" in _problems(exc)


def test_rejects_slug_filename_mismatch_and_self_requires(tmp_path) -> None:
    _write_seed(
        tmp_path,
        "wrong-name.toml",
        """\
slug = "other"
title = "Other"

[[concepts]]
slug = "a"
title = "A"
study_items = ["x"]
requires = ["a"]
""",
    )
    with pytest.raises(SeedValidationError) as exc:
        load_seed_definitions(tmp_path)
    problems = _problems(exc)
    assert "filename stem" in problems
    assert "cannot require itself" in problems


def test_validation_collects_all_problems(tmp_path) -> None:
    _write_seed(
        tmp_path,
        "many.toml",
        """\
slug = "many"
title = "Many"

[[concepts]]
slug = "a"
title = "A"
study_items = ["x"]
requires = ["ghost"]

[[concepts]]
slug = "a"
title = "A2"
study_items = []
""",
    )
    with pytest.raises(SeedValidationError) as exc:
        load_seed_definitions(tmp_path)
    problems = _problems(exc)
    assert "dangling requires" in problems
    assert "duplicate slug" in problems
    assert "study_items" in problems


# ─── DB sync ──────────────────────────────────────────────────────────────────


def test_sync_is_idempotent(db_session) -> None:
    first = sync_learning_path_seeds(db_session)
    assert first["paths_created"] >= 3
    assert first["edges_added"] > 0

    snapshot = (
        db_session.query(LearningPath).count(),
        db_session.query(Concept).count(),
        db_session.query(concept_prerequisites).count(),
    )

    second = sync_learning_path_seeds(db_session)
    assert (
        db_session.query(LearningPath).count(),
        db_session.query(Concept).count(),
        db_session.query(concept_prerequisites).count(),
    ) == snapshot
    assert second["paths_created"] == 0
    assert second["concepts_created"] == 0
    assert second["edges_added"] == 0
    assert second["edges_removed"] == 0

    # No duplicate rows: path slugs unique, (path_id, slug) pairs unique.
    assert db_session.query(LearningPath.slug).distinct().count() == db_session.query(LearningPath).count()
    dupes = (
        db_session.query(Concept.path_id, Concept.slug)
        .group_by(Concept.path_id, Concept.slug)
        .having(func.count() > 1)
        .all()
    )
    assert dupes == []


def test_sync_creates_system_catalog_and_real_edges(db_session) -> None:
    sync_learning_path_seeds(db_session)
    paths = db_session.query(LearningPath).all()
    assert all(p.is_system and p.user_id is None for p in paths)

    repo = repositories.LearningPathRepository(db_session)
    concept_repo = repositories.ConceptRepository(db_session)
    js = repo.get_by_slug("javascript")
    assert js is not None
    edges = concept_repo.list_edges(js.id)
    assert edges  # the deep path must actually wire prerequisites

    by_slug = {c.slug: c for c in concept_repo.list_by_path(js.id)}
    id_to_slug = {c.id: c.slug for c in by_slug.values()}
    edge_pairs = {(id_to_slug[cid], id_to_slug[pid]) for cid, pid in edges}
    assert ("js-async-await", "js-promises") in edge_pairs
    assert ("js-promises", "js-async-model") in edge_pairs
    assert len(by_slug["js-variables-types"].prerequisites) == 0


def test_sync_never_touches_progress(db_session) -> None:
    sync_learning_path_seeds(db_session)
    js = repositories.LearningPathRepository(db_session).get_by_slug("javascript")
    assert js is not None
    leaf = repositories.ConceptRepository(db_session).get_by_path_and_slug(js.id, "js-variables-types")
    assert leaf is not None
    progress = ConceptProgress(user_id=1, concept_id=leaf.id, state="mastered", done_items=[0, 1])
    db_session.add(progress)
    db_session.flush()
    progress_id = progress.id

    sync_learning_path_seeds(db_session)

    assert db_session.query(ConceptProgress).count() == 1
    reloaded = db_session.get(ConceptProgress, progress_id)
    assert reloaded.state == "mastered"
    assert reloaded.done_items == [0, 1]


def test_sync_updates_mutable_fields_and_edges(db_session, tmp_path, monkeypatch) -> None:
    """Seed edits propagate: retitled concepts update, dropped requires remove edges."""
    _write_seed(tmp_path, "mini.toml", MINI_SEED_V1)
    monkeypatch.setattr(learn_seed_service, "SEED_DIR", tmp_path)

    first = sync_learning_path_seeds(db_session)
    assert first["paths_created"] == 1
    assert first["concepts_created"] == 2
    assert first["edges_added"] == 1
    path = repositories.LearningPathRepository(db_session).get_by_slug("mini")
    assert path is not None
    b = repositories.ConceptRepository(db_session).get_by_path_and_slug(path.id, "b")
    assert b is not None
    assert b.title == "B"
    assert [p.slug for p in b.prerequisites] == ["a"]

    _write_seed(tmp_path, "mini.toml", MINI_SEED_V2)
    second = sync_learning_path_seeds(db_session)

    assert second["paths_updated"] == 1
    assert second["concepts_updated"] == 2
    assert second["edges_removed"] == 1
    assert second["edges_added"] == 0
    db_session.refresh(path)
    db_session.refresh(b)
    assert path.description == "edited"
    assert b.title == "B renamed"
    assert b.prerequisites == []


def test_sync_removes_stale_concepts_but_keeps_progressed_ones(db_session, tmp_path, monkeypatch) -> None:
    """Concepts dropped from a seed file are removed unless they carry progress."""
    _write_seed(tmp_path, "mini.toml", MINI_SEED_V1)
    monkeypatch.setattr(learn_seed_service, "SEED_DIR", tmp_path)
    sync_learning_path_seeds(db_session)
    path = repositories.LearningPathRepository(db_session).get_by_slug("mini")
    assert path is not None
    a = repositories.ConceptRepository(db_session).get_by_path_and_slug(path.id, "a")
    assert a is not None
    db_session.add(ConceptProgress(user_id=1, concept_id=a.id, state="available"))
    db_session.flush()

    # V2 keeps "a" (with progress) and "b"; now drop "a" from the file entirely.
    _write_seed(
        tmp_path,
        "mini.toml",
        """\
slug = "mini"
title = "Mini path"

[[concepts]]
slug = "b"
title = "B"
study_items = ["item b"]
""",
    )
    summary = sync_learning_path_seeds(db_session)

    # "a" has progress → kept (logged), nothing removed by the sync.
    assert summary["concepts_removed"] == 0
    assert repositories.ConceptRepository(db_session).get_by_path_and_slug(path.id, "a") is not None
    assert db_session.query(ConceptProgress).count() == 1


def test_sync_removes_stale_concepts_without_progress(db_session, tmp_path, monkeypatch) -> None:
    _write_seed(tmp_path, "mini.toml", MINI_SEED_V1)
    monkeypatch.setattr(learn_seed_service, "SEED_DIR", tmp_path)
    sync_learning_path_seeds(db_session)
    path = repositories.LearningPathRepository(db_session).get_by_slug("mini")
    assert path is not None

    _write_seed(
        tmp_path,
        "mini.toml",
        """\
slug = "mini"
title = "Mini path"

[[concepts]]
slug = "a"
title = "A"
study_items = ["item a"]
""",
    )
    summary = sync_learning_path_seeds(db_session)

    # "b" vanished from the file and has no progress → removed; its edge
    # (b requires a) cascades through the composite-PK association table.
    assert summary["concepts_removed"] == 1
    assert repositories.ConceptRepository(db_session).get_by_path_and_slug(path.id, "b") is None
    assert db_session.query(Concept).count() == 1
    assert db_session.query(concept_prerequisites).count() == 0
