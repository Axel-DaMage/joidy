"""Router + service tests for the Learning Paths REST API (#2716).

Covers the read surface (paths aggregates, per-path detail/graph, global
overview, frontier), the progress state machine (open/items/master/reset/
progress delete) and the user-authoring CRUD with ownership enforcement.
The seed catalog is skipped under APP_ENV=test, so every test builds its
own paths/concepts — the shipped catalog is covered by test_learn_seeds.py.
"""

import uuid

import pytest
from fastapi.testclient import TestClient
from models.learn import Concept, ConceptProgress, LearningPath, concept_prerequisites
from services.response_cache import clear_api_caches

USER = 1  # client fixture authenticates every request as user_id=1


@pytest.fixture(autouse=True)
def _clear_caches():
    clear_api_caches()
    yield
    clear_api_caches()


def _slug(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


def _path(db, slug: str | None = None, *, user_id=None, is_system=True, sort_order=0, title="Path") -> LearningPath:
    path = LearningPath(
        slug=slug or _slug("path"),
        title=title,
        is_system=is_system,
        user_id=user_id,
        sort_order=sort_order,
    )
    db.add(path)
    db.flush()
    return path


def _concept(
    db,
    path: LearningPath,
    slug: str | None = None,
    *,
    requires=(),
    sort_order=0,
    items=None,
    is_system=True,
    user_id=None,
) -> Concept:
    concept = Concept(
        path_id=path.id,
        slug=slug or _slug("c"),
        title=slug or "Concept",
        summary="summary",
        study_items=list(items) if items is not None else ["item-0", "item-1"],
        sort_order=sort_order,
        is_system=is_system,
        user_id=user_id,
    )
    for prereq in requires:
        concept.prerequisites.append(prereq)
    db.add(concept)
    db.flush()
    return concept


def _chain(db, *, user_id=None, is_system=True):
    """A leaf → B requires A → C requires B, in a fresh path."""
    path = _path(db, user_id=user_id, is_system=is_system)
    a = _concept(db, path, "a", sort_order=0, is_system=is_system, user_id=user_id)
    b = _concept(db, path, "b", requires=[a], sort_order=1, is_system=is_system, user_id=user_id)
    c = _concept(db, path, "c", requires=[b], sort_order=2, is_system=is_system, user_id=user_id)
    return path, a, b, c


def _progress(db, concept, state, **kwargs) -> ConceptProgress:
    prog = ConceptProgress(user_id=USER, concept_id=concept.id, state=state, **kwargs)
    db.add(prog)
    db.flush()
    return prog


def _node(graph: dict, concept_id: int) -> dict:
    node: dict = next(n for n in graph["nodes"] if n["id"] == concept_id)
    return node


# ─── Auth ─────────────────────────────────────────────────────────────────────


def test_auth_required(client_no_auth: TestClient):
    assert client_no_auth.get("/learn/paths").status_code == 401
    assert client_no_auth.get("/learn/graph").status_code == 401
    assert client_no_auth.get("/learn/next").status_code == 401
    assert client_no_auth.post("/learn/concepts/1/open").status_code == 401


# ─── Catalog reads ────────────────────────────────────────────────────────────


def test_list_paths_aggregates(client: TestClient, db_session):
    path, a, b, _c = _chain(db_session)
    _progress(db_session, a, "mastered")
    _path(db_session, user_id=7, is_system=False, title="Foreign")  # invisible

    resp = client.get("/learn/paths")
    assert resp.status_code == 200
    rows = resp.json()
    assert len(rows) == 1
    summary = rows[0]
    assert summary["slug"] == path.slug
    assert summary["total_concepts"] == 3
    assert summary["mastered_count"] == 1
    assert summary["available_count"] == 1  # B unlocked by A's mastery
    assert summary["progress_pct"] == 33
    assert summary["is_custom"] is False
    for key in ("id", "title", "domain", "icon", "description", "sort_order"):
        assert key in summary


def test_path_detail_states(client: TestClient, db_session):
    path, a, b, c = _chain(db_session)
    _progress(db_session, a, "mastered")

    resp = client.get(f"/learn/paths/{path.slug}")
    assert resp.status_code == 200
    data = resp.json()
    assert data["slug"] == path.slug
    by_slug = {c_["slug"]: c_ for c_ in data["concepts"]}
    assert by_slug["a"]["state"] == "mastered"
    assert by_slug["b"]["state"] == "available"
    assert by_slug["c"]["state"] == "locked"
    assert by_slug["a"]["total_items"] == 2
    assert by_slug["b"]["prerequisite_ids"] == [a.id]
    assert by_slug["c"]["prerequisite_ids"] == [b.id]


def test_path_detail_not_found_and_invisible(client: TestClient, db_session):
    foreign = _path(db_session, user_id=7, is_system=False)
    assert client.get("/learn/paths/nope").status_code == 404
    assert client.get(f"/learn/paths/{foreign.slug}").status_code == 404


def test_path_graph_shape_and_direction(client: TestClient, db_session):
    path, a, b, _c = _chain(db_session)
    resp = client.get(f"/learn/paths/{path.slug}/graph")
    assert resp.status_code == 200
    data = resp.json()
    # Edge direction: source is the dependent, target the prerequisite.
    assert {"source": b.id, "target": a.id} in data["edges"]
    node = _node(data, b.id)
    for key in ("id", "slug", "title", "summary", "state", "progress_pct", "done_items", "total_items", "is_custom"):
        assert key in node
    assert data["path"]["slug"] == path.slug


def test_global_graph_aggregates(client: TestClient, db_session):
    path, a, _b, _c = _chain(db_session)
    _progress(db_session, a, "mastered")
    _path(db_session, title="Second")

    resp = client.get("/learn/graph")
    assert resp.status_code == 200
    data = resp.json()
    assert len(data["paths"]) == 2
    assert data["totals"]["paths"] == 2
    assert data["totals"]["concepts"] == 3
    assert data["totals"]["mastered"] == 1
    mine = next(p for p in data["paths"] if p["slug"] == path.slug)
    assert mine["available_count"] == 1


def test_next_frontier_order_and_path_metadata(client: TestClient, db_session):
    p1 = _path(db_session, sort_order=0, title="P1")
    p2 = _path(db_session, sort_order=5, title="P2")
    a1 = _concept(db_session, p1, "a1", sort_order=1)
    z1 = _concept(db_session, p1, "z1", requires=[a1], sort_order=0)
    _concept(db_session, p2, "leaf2", sort_order=0)

    resp = client.get("/learn/next")
    assert resp.status_code == 200
    items = resp.json()
    # Only `available` concepts: the two leaves; z1 stays locked behind a1.
    assert [i["slug"] for i in items] == ["a1", "leaf2"]
    assert items[0]["path_slug"] == p1.slug
    assert items[0]["path_title"] == p1.title
    assert items[1]["path_slug"] == p2.slug
    assert all(i["id"] != z1.id for i in items)

    capped = client.get("/learn/next?limit=1").json()
    assert [i["slug"] for i in capped] == ["a1"]


# ─── open / items ─────────────────────────────────────────────────────────────


def test_open_is_idempotent_and_derives_state(client: TestClient, db_session):
    _path_, a, b, _c = _chain(db_session)

    first = client.post(f"/learn/concepts/{b.id}/open")
    assert first.status_code == 200
    assert first.json()["state"] == "locked"  # A unmastered

    assert client.post(f"/learn/concepts/{a.id}/open").json()["state"] == "available"
    second = client.post(f"/learn/concepts/{b.id}/open")
    assert second.status_code == 200
    assert db_session.query(ConceptProgress).count() == 2  # one row per open concept

    detail = second.json()
    assert detail["study_items"] == ["item-0", "item-1"]
    assert detail["done_items"] == []
    # Since #2717 every open materializes the managed vault note —
    # note_path is the vault-relative location of that note.
    assert detail["note_path"] == f"Aprendizaje/{_path_.slug}/a/b.md"
    assert detail["reset_count"] == 0


def test_open_unknown_concept_404(client: TestClient):
    assert client.post("/learn/concepts/999999/open").status_code == 404


def test_items_update_and_bounds(client: TestClient, db_session):
    _path_, a, b, _c = _chain(db_session)

    resp = client.put(f"/learn/concepts/{a.id}/items", json={"done": [1, 0, 0]})
    assert resp.status_code == 200
    assert resp.json()["done_items"] == [0, 1]  # deduped + sorted
    assert resp.json()["progress_pct"] == 100

    assert client.put(f"/learn/concepts/{a.id}/items", json={"done": [2]}).status_code == 400
    assert client.put(f"/learn/concepts/{a.id}/items", json={"done": [-1]}).status_code == 400

    # Locked concept: checklist writes rejected.
    assert client.put(f"/learn/concepts/{b.id}/items", json={"done": [0]}).status_code == 409


def test_items_allowed_on_mastered(client: TestClient, db_session):
    _path_, a, _b, _c = _chain(db_session)
    client.post(f"/learn/concepts/{a.id}/master")
    resp = client.put(f"/learn/concepts/{a.id}/items", json={"done": []})
    assert resp.status_code == 200
    assert resp.json()["state"] == "mastered"


# ─── master / reset / unlock engine ───────────────────────────────────────────


def test_master_propagates_multi_level(client: TestClient, db_session):
    path, a, b, c = _chain(db_session)

    assert client.post(f"/learn/concepts/{a.id}/master").json()["state"] == "mastered"
    graph = client.get(f"/learn/paths/{path.slug}/graph").json()
    assert _node(graph, b.id)["state"] == "available"
    assert _node(graph, c.id)["state"] == "locked"

    assert client.post(f"/learn/concepts/{b.id}/master").status_code == 200
    graph = client.get(f"/learn/paths/{path.slug}/graph").json()
    assert _node(graph, c.id)["state"] == "available"


def test_master_locked_rejected_and_idempotent(client: TestClient, db_session):
    _path_, _a, b, _c = _chain(db_session)
    assert client.post(f"/learn/concepts/{b.id}/master").status_code == 409
    assert db_session.query(ConceptProgress).count() == 0  # nothing materialized

    client.post(f"/learn/concepts/{_a.id}/master")
    again = client.post(f"/learn/concepts/{_a.id}/master")
    assert again.status_code == 200
    assert again.json()["state"] == "mastered"
    prog = db_session.query(ConceptProgress).filter_by(concept_id=_a.id).one()
    assert prog.reset_count == 0
    assert prog.mastered_at is not None


def test_reset_relocks_dependents(client: TestClient, db_session):
    path, a, b, c = _chain(db_session)
    client.post(f"/learn/concepts/{a.id}/master")
    client.post(f"/learn/concepts/{b.id}/open")  # materialize B as available

    resp = client.post(f"/learn/concepts/{a.id}/reset")
    assert resp.status_code == 200
    detail = resp.json()
    # A has no prerequisites → straight back to available, mastery cleared.
    assert detail["state"] == "available"
    assert detail["mastered_at"] is None
    assert detail["reset_count"] == 1

    graph = client.get(f"/learn/paths/{path.slug}/graph").json()
    assert _node(graph, b.id)["state"] == "locked"  # dependent re-locked
    assert _node(graph, c.id)["state"] == "locked"


def test_reset_keeps_mastered_dependents(client: TestClient, db_session):
    path, a, b, _c = _chain(db_session)
    client.post(f"/learn/concepts/{a.id}/master")
    client.post(f"/learn/concepts/{b.id}/master")

    client.post(f"/learn/concepts/{a.id}/reset")
    graph = client.get(f"/learn/paths/{path.slug}/graph").json()
    # Mastery is sticky: B keeps mastered even though its prereq was reset.
    assert _node(graph, b.id)["state"] == "mastered"


def test_reset_non_mastered_noop(client: TestClient, db_session):
    _path_, a, _b, _c = _chain(db_session)
    resp = client.post(f"/learn/concepts/{a.id}/reset")
    assert resp.status_code == 200
    assert db_session.query(ConceptProgress).count() == 0


def test_delete_progress(client: TestClient, db_session):
    _path_, a, _b, _c = _chain(db_session)
    client.post(f"/learn/concepts/{a.id}/open")
    assert db_session.query(ConceptProgress).count() == 1

    assert client.delete(f"/learn/concepts/{a.id}/progress").status_code == 204
    assert db_session.query(ConceptProgress).count() == 0
    assert client.delete(f"/learn/concepts/{a.id}/progress").status_code == 404


# ─── Custom content & ownership ───────────────────────────────────────────────


def test_create_path_derives_slug_and_detects_collision(client: TestClient, db_session):
    _path(db_session, slug="javascript")  # simulates a catalog slug

    resp = client.post("/learn/paths", json={"title": "My Custom Path", "domain": "hobbies"})
    assert resp.status_code == 201
    body = resp.json()
    assert body["slug"] == "my-custom-path"
    assert body["is_custom"] is True
    assert body["total_concepts"] == 0

    # Explicit slug colliding with a visible (system) path → 409.
    assert client.post("/learn/paths", json={"title": "Dup", "slug": "javascript"}).status_code == 409
    # Collision with own path → 409 too.
    assert client.post("/learn/paths", json={"title": "Dup2", "slug": "my-custom-path"}).status_code == 409


def test_custom_concept_crud_and_requires(client: TestClient, db_session):
    path_resp = client.post("/learn/paths", json={"title": "Authored"})
    path_id = path_resp.json()["id"]

    a = client.post(f"/learn/paths/{path_id}/concepts", json={"title": "First Step", "study_items": ["do it"]})
    assert a.status_code == 201
    a_id = a.json()["id"]
    assert a.json()["slug"] == "first-step"
    assert a.json()["is_custom"] is True

    b = client.post(
        f"/learn/paths/{path_id}/concepts",
        json={"title": "Second", "slug": "second", "study_items": ["x"]},
    )
    b_id = b.json()["id"]

    # Duplicate concept slug in the same path → 409.
    assert client.post(f"/learn/paths/{path_id}/concepts", json={"title": "x", "slug": "second"}).status_code == 409

    edge = client.post(f"/learn/concepts/{b_id}/requires", json={"prerequisite_id": a_id})
    assert edge.status_code == 200
    assert edge.json()["prerequisite_ids"] == [a_id]
    assert edge.json()["state"] == "locked"  # new edge locked B

    # Same edge again → idempotent 200.
    assert client.post(f"/learn/concepts/{b_id}/requires", json={"prerequisite_id": a_id}).status_code == 200

    # PATCH both entities.
    assert client.patch(f"/learn/paths/{path_id}", json={"description": "d", "icon": "book"}).json()["icon"] == "book"
    patched = client.patch(f"/learn/concepts/{a_id}", json={"title": "First (revised)"})
    assert patched.status_code == 200
    assert patched.json()["title"] == "First (revised)"


def test_requires_cycle_and_self_rejected(client: TestClient, db_session):
    path = _path(db_session, user_id=USER, is_system=False)
    x = _concept(db_session, path, "x", is_system=False, user_id=USER)
    y = _concept(db_session, path, "y", is_system=False, user_id=USER)
    z = _concept(db_session, path, "z", is_system=False, user_id=USER)

    assert client.post(f"/learn/concepts/{x.id}/requires", json={"prerequisite_id": x.id}).status_code == 400
    assert client.post(f"/learn/concepts/{y.id}/requires", json={"prerequisite_id": x.id}).status_code == 200
    assert client.post(f"/learn/concepts/{z.id}/requires", json={"prerequisite_id": y.id}).status_code == 200
    # Closing the loop x → z would cycle z→y→x→z.
    assert client.post(f"/learn/concepts/{x.id}/requires", json={"prerequisite_id": z.id}).status_code == 400


def test_requires_cross_path_rejected(client: TestClient, db_session):
    p1 = _path(db_session, user_id=USER, is_system=False)
    p2 = _path(db_session, user_id=USER, is_system=False)
    x = _concept(db_session, p1, "x", is_system=False, user_id=USER)
    y = _concept(db_session, p2, "y", is_system=False, user_id=USER)

    resp = client.post(f"/learn/concepts/{x.id}/requires", json={"prerequisite_id": y.id})
    assert resp.status_code == 400
    assert client.post(f"/learn/concepts/{x.id}/requires", json={"prerequisite_id": 999999}).status_code == 404


def test_requires_rm_drops_edge_and_unlocks(client: TestClient, db_session):
    path = _path(db_session, user_id=USER, is_system=False)
    a = _concept(db_session, path, "a", is_system=False, user_id=USER)
    b = _concept(db_session, path, "b", requires=[a], is_system=False, user_id=USER)
    _progress(db_session, b, "locked")

    resp = client.delete(f"/learn/concepts/{b.id}/requires/{a.id}")
    assert resp.status_code == 204
    assert db_session.query(concept_prerequisites).count() == 0
    # Removing B's lone prerequisite unlocks it — same refresh the add path runs.
    detail = client.get(f"/learn/paths/{path.slug}").json()
    by_slug = {c["slug"]: c for c in detail["concepts"]}
    assert by_slug["b"]["state"] == "available"
    assert by_slug["b"]["prerequisite_ids"] == []
    # Re-removing the same edge is a 404 — edge removal is not idempotent.
    assert client.delete(f"/learn/concepts/{b.id}/requires/{a.id}").status_code == 404


def test_requires_rm_missing_edge_404(client: TestClient, db_session):
    path = _path(db_session, user_id=USER, is_system=False)
    a = _concept(db_session, path, "a", is_system=False, user_id=USER)
    b = _concept(db_session, path, "b", is_system=False, user_id=USER)

    assert client.delete(f"/learn/concepts/{b.id}/requires/{a.id}").status_code == 404
    assert client.delete("/learn/concepts/999999/requires/1").status_code == 404
    assert client.delete(f"/learn/concepts/{b.id}/requires/999999").status_code == 404


def test_requires_rm_system_catalog_and_foreign(client: TestClient, db_session):
    _path_, a, b, _c = _chain(db_session)  # system catalog — read-only
    assert client.delete(f"/learn/concepts/{b.id}/requires/{a.id}").status_code == 403

    foreign = _path(db_session, user_id=7, is_system=False)
    fa = _concept(db_session, foreign, "fa", is_system=False, user_id=7)
    fb = _concept(db_session, foreign, "fb", requires=[fa], is_system=False, user_id=7)
    assert client.delete(f"/learn/concepts/{fb.id}/requires/{fa.id}").status_code == 404


def test_system_catalog_is_read_only(client: TestClient, db_session):
    path, a, _b, _c = _chain(db_session)  # system path, user_id=None

    assert client.post(f"/learn/paths/{path.id}/concepts", json={"title": "Nope"}).status_code == 403
    assert client.patch(f"/learn/paths/{path.id}", json={"title": "Nope"}).status_code == 403
    assert client.delete(f"/learn/paths/{path.id}").status_code == 403
    assert client.patch(f"/learn/concepts/{a.id}", json={"title": "Nope"}).status_code == 403
    assert client.delete(f"/learn/concepts/{a.id}").status_code == 403
    assert client.post(f"/learn/concepts/{a.id}/requires", json={"prerequisite_id": _b.id}).status_code == 403


def test_foreign_paths_invisible_to_mutations(client: TestClient, db_session):
    foreign = _path(db_session, user_id=7, is_system=False)
    fconcept = _concept(db_session, foreign, "fc", is_system=False, user_id=7)

    assert client.patch(f"/learn/paths/{foreign.id}", json={"title": "x"}).status_code == 404
    assert client.delete(f"/learn/paths/{foreign.id}").status_code == 404
    assert client.post(f"/learn/paths/{foreign.id}/concepts", json={"title": "x"}).status_code == 404
    assert client.patch(f"/learn/concepts/{fconcept.id}", json={"title": "x"}).status_code == 404
    assert client.delete(f"/learn/concepts/{fconcept.id}").status_code == 404
    # Progress endpoints don't even see the concept.
    assert client.post(f"/learn/concepts/{fconcept.id}/open").status_code == 404


def test_delete_concept_cascades_and_unlocks_dependents(client: TestClient, db_session):
    path = _path(db_session, user_id=USER, is_system=False)
    a = _concept(db_session, path, "a", is_system=False, user_id=USER)
    b = _concept(db_session, path, "b", requires=[a], is_system=False, user_id=USER)
    _progress(db_session, b, "locked")

    resp = client.delete(f"/learn/concepts/{a.id}")
    assert resp.status_code == 204
    assert db_session.get(Concept, a.id) is None
    # Edge row gone via cascade; B's lone prerequisite vanished → available.
    assert db_session.query(concept_prerequisites).count() == 0
    db_session.refresh(b)
    detail = client.get(f"/learn/paths/{path.slug}").json()
    by_slug = {c["slug"]: c for c in detail["concepts"]}
    assert by_slug["b"]["state"] == "available"
    assert by_slug["b"]["prerequisite_ids"] == []


def test_delete_path_cascades_everything(client: TestClient, db_session):
    path, a, b, _c = _chain(db_session, user_id=USER, is_system=False)
    _progress(db_session, a, "mastered")

    assert client.delete(f"/learn/paths/{path.id}").status_code == 204
    assert db_session.get(LearningPath, path.id) is None
    assert db_session.query(Concept).count() == 0
    assert db_session.query(concept_prerequisites).count() == 0
    assert db_session.query(ConceptProgress).count() == 0
    assert client.get(f"/learn/paths/{path.slug}").status_code == 404


def test_progress_scoped_per_user(client: TestClient, db_session):
    """User 7's mastery must not leak into user 1's effective state."""
    path, a, b, _c = _chain(db_session)
    db_session.add(ConceptProgress(user_id=7, concept_id=a.id, state="mastered"))
    db_session.flush()

    graph = client.get(f"/learn/paths/{path.slug}/graph").json()
    assert _node(graph, a.id)["state"] == "available"  # leaf, no own progress
    assert _node(graph, b.id)["state"] == "locked"  # A mastered only for user 7
