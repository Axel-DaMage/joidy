"""Model + repository tests for Learning Paths (#2714).

Covers the catalog/progress schema: composite uniqueness, the self-edge
CHECK, cascade deletes, and the repository query helpers the API layer
(#2716) builds on.
"""

import pytest
import repositories
from models.learn import Concept, ConceptProgress, LearningPath, concept_prerequisites
from sqlalchemy.exc import IntegrityError


def _path(db, slug="js", **kwargs) -> LearningPath:
    path = LearningPath(
        slug=slug,
        title=kwargs.pop("title", "JavaScript"),
        is_system=kwargs.pop("is_system", True),
        **kwargs,
    )
    db.add(path)
    db.flush()
    return path


def _concept(db, path, slug, **kwargs) -> Concept:
    concept = Concept(path_id=path.id, slug=slug, title=slug, study_items=["item"], is_system=True, **kwargs)
    db.add(concept)
    db.flush()
    return concept


def _edge(db, concept: Concept, prerequisite: Concept) -> None:
    db.execute(concept_prerequisites.insert().values(concept_id=concept.id, prerequisite_id=prerequisite.id))
    db.flush()


def test_path_concepts_and_edges(db_session) -> None:
    db = db_session
    path = _path(db)
    variables = _concept(db, path, "variables")
    functions = _concept(db, path, "functions")
    _edge(db, functions, variables)

    assert functions.prerequisites == [variables]
    assert variables.dependents == [functions]

    edges = repositories.ConceptRepository(db).list_edges(path.id)
    assert edges == [(functions.id, variables.id)]


def test_duplicate_concept_slug_per_path_rejected(db_session) -> None:
    db = db_session
    path = _path(db)
    _concept(db, path, "variables")
    with pytest.raises(IntegrityError), db.begin_nested():
        _concept(db, path, "variables")
    assert db.query(Concept).count() == 1


def test_same_slug_allowed_across_paths(db_session) -> None:
    db = db_session
    _concept(db, _path(db, slug="js"), "variables")
    _concept(db, _path(db, slug="py", title="Python"), "variables")
    assert db.query(Concept).count() == 2


def test_self_edge_rejected(db_session) -> None:
    db = db_session
    path = _path(db)
    concept = _concept(db, path, "variables")
    with pytest.raises(IntegrityError), db.begin_nested():
        _edge(db, concept, concept)
    assert db.query(concept_prerequisites).count() == 0


def test_progress_unique_per_user_concept(db_session) -> None:
    db = db_session
    path = _path(db)
    concept = _concept(db, path, "variables")
    db.add(ConceptProgress(user_id=1, concept_id=concept.id, state="available"))
    db.add(ConceptProgress(user_id=2, concept_id=concept.id, state="mastered"))
    db.flush()
    with pytest.raises(IntegrityError), db.begin_nested():
        db.add(ConceptProgress(user_id=1, concept_id=concept.id, state="locked"))
        db.flush()
    assert db.query(ConceptProgress).count() == 2


def test_cascade_delete_path_removes_concepts_edges_progress(db_session) -> None:
    db = db_session
    path = _path(db)
    a = _concept(db, path, "a")
    b = _concept(db, path, "b")
    _edge(db, b, a)
    db.add(ConceptProgress(user_id=1, concept_id=a.id, state="mastered"))
    db.flush()

    db.delete(path)
    db.flush()

    assert db.query(Concept).count() == 0
    assert db.query(concept_prerequisites).count() == 0
    assert db.query(ConceptProgress).count() == 0


def test_list_visible_scopes_catalog_plus_own_paths(db_session) -> None:
    db = db_session
    repo = repositories.LearningPathRepository(db)
    _path(db, slug="js")
    _path(db, slug="mine", title="Mine", is_system=False, user_id=7)
    _path(db, slug="other", title="Other", is_system=False, user_id=9)

    visible_7 = {p.slug for p in repo.list_visible(7)}
    assert visible_7 == {"js", "mine"}
    assert {p.slug for p in repo.list_visible(1)} == {"js"}


def test_progress_repository_lookups(db_session) -> None:
    db = db_session
    repo = repositories.ConceptProgressRepository(db)
    path = _path(db)
    a = _concept(db, path, "a")
    b = _concept(db, path, "b")
    db.add(ConceptProgress(user_id=1, concept_id=a.id, state="mastered"))
    db.add(ConceptProgress(user_id=2, concept_id=b.id, state="available"))
    db.flush()

    progress = repo.get_for(1, a.id)
    assert progress is not None and progress.state == "mastered"
    assert repo.get_for(1, b.id) is None
    assert set(repo.get_many(1, [a.id, b.id])) == {a.id}
    assert len(repo.list_for_user(1, path_id=path.id)) == 1
    assert repo.list_for_user(2, path_id=path.id)[0].concept_id == b.id
