"""Managed vault notes for Learning Paths (#2717, epic #2713).

Covers lazy note materialization on concept open, the primary-parent
folder derivation (DAG → tree projection), the ``vault_learn_folder``
DB-backed setting (default ``Aprendizaje``), idempotency, frontmatter
correctness, checklist/state re-sync on study mutations, the per-path
``_index.md`` regeneration, collision-safety with user files and the
``vault doctor`` managed-folder convention.

Every test runs against the per-test throwaway vault the autouse
``_isolated_vault`` fixture installs at ``tmp_path / "isolated-vault"``.
"""

import re
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from models.learn import Concept, ConceptProgress, LearningPath
from repositories import ConfigRepository
from services import learn_vault_service
from services.joidy_vault_writer import _split_frontmatter
from services.response_cache import clear_api_caches
from services.vault_doctor import run_vault_doctor

USER = 1  # client fixture authenticates every request as user_id=1


@pytest.fixture(autouse=True)
def _clear_caches():
    clear_api_caches()
    yield
    clear_api_caches()


@pytest.fixture
def vault(tmp_path: Path) -> Path:
    """The per-test vault root installed by the autouse fixture."""
    return tmp_path / "isolated-vault"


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
    summary="summary",
    is_system=True,
    user_id=None,
    title=None,
) -> Concept:
    concept = Concept(
        path_id=path.id,
        slug=slug or _slug("c"),
        title=title or slug or "Concept",
        summary=summary,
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


def _chain(db, slug: str | None = None):
    """A leaf → B requires A → C requires B, in a fresh path."""
    path = _path(db, slug=slug)
    a = _concept(db, path, "a", sort_order=0)
    b = _concept(db, path, "b", requires=[a], sort_order=1)
    c = _concept(db, path, "c", requires=[b], sort_order=2)
    return path, a, b, c


def _read(vault: Path, rel: str) -> str:
    return (vault / rel).read_text(encoding="utf-8")


def _fm(vault: Path, rel: str) -> dict[str, str]:
    frontmatter, _ = _split_frontmatter(_read(vault, rel))
    return frontmatter


# ─── Materialization & frontmatter ────────────────────────────────────────────


def test_open_materializes_managed_note(client: TestClient, db_session, vault):
    path, a, _b, _c = _chain(db_session, slug="javascript")

    resp = client.post(f"/learn/concepts/{a.id}/open")
    assert resp.status_code == 200
    detail = resp.json()
    expected_rel = f"Aprendizaje/{path.slug}/a.md"
    assert detail["note_path"] == expected_rel

    note = vault / expected_rel
    assert note.is_file()
    content = _read(vault, expected_rel)
    fm = _fm(vault, expected_rel)
    assert fm["joidy_generated"] == "true"
    assert fm["joidy_managed"] == "true"
    assert fm["concept_id"] == str(a.id)
    assert fm["path"] == path.slug
    assert fm["state"] == "available"
    assert f"# {a.title}" in content
    assert "summary" in content
    assert "<!-- joidy:begin id=overview -->" in content
    assert "<!-- joidy:begin id=checklist -->" in content
    assert "<!-- joidy:begin id=progress -->" in content
    assert "- [ ] item-0" in content
    assert "- [ ] item-1" in content


def test_open_is_idempotent_single_note(client: TestClient, db_session, vault):
    path, a, _b, _c = _chain(db_session, slug="idem")

    assert client.post(f"/learn/concepts/{a.id}/open").status_code == 200
    assert client.post(f"/learn/concepts/{a.id}/open").status_code == 200
    assert db_session.query(ConceptProgress).count() == 1

    notes = list((vault / "Aprendizaje" / path.slug).glob("*.md"))
    assert sorted(p.name for p in notes) == ["_index.md", "a.md"]


def test_open_locked_concept_records_locked_state(client: TestClient, db_session, vault):
    path, _a, b, _c = _chain(db_session, slug="locked-path")

    resp = client.post(f"/learn/concepts/{b.id}/open")
    assert resp.status_code == 200
    assert resp.json()["state"] == "locked"
    assert resp.json()["note_path"] == f"Aprendizaje/{path.slug}/a/b.md"
    assert _fm(vault, f"Aprendizaje/{path.slug}/a/b.md")["state"] == "locked"


# ─── Primary-parent folder derivation ─────────────────────────────────────────


def test_folder_hierarchy_follows_primary_parent_chain(client: TestClient, db_session, vault):
    path, a, b, c = _chain(db_session, slug="tree")

    client.post(f"/learn/concepts/{c.id}/open")
    client.post(f"/learn/concepts/{b.id}/open")
    client.post(f"/learn/concepts/{a.id}/open")

    # Root concept sits at the path root; each descendant nests one level
    # under its primary parent's folder.
    assert (vault / "Aprendizaje/tree/a.md").is_file()
    assert (vault / "Aprendizaje/tree/a/b.md").is_file()
    assert (vault / "Aprendizaje/tree/a/b/c.md").is_file()


def test_primary_parent_is_lowest_sort_order_prerequisite(client: TestClient, db_session, vault):
    path = _path(db_session, slug="multi")
    late = _concept(db_session, path, "late-parent", sort_order=5)
    early = _concept(db_session, path, "early-parent", sort_order=1)
    d = _concept(db_session, path, "dep", requires=[late, early], sort_order=9)

    client.post(f"/learn/concepts/{d.id}/open")

    # early-parent wins the projection (lowest sort_order → one level under it).
    assert (vault / "Aprendizaje/multi/early-parent/dep.md").is_file()
    assert not (vault / "Aprendizaje/multi/late-parent/dep.md").exists()


def test_derived_path_helper(db_session):
    path, a, b, c = _chain(db_session, slug="helper")
    _, prereqs, _ = learn_vault_service._load_path_context(db_session, path.id, USER)

    relpath = learn_vault_service.concept_note_relpath
    assert relpath("Aprendizaje", path, a, prereqs) == f"Aprendizaje/{path.slug}/a.md"
    assert relpath("Aprendizaje", path, b, prereqs) == f"Aprendizaje/{path.slug}/a/b.md"
    assert relpath("Estudio", path, c, prereqs) == f"Estudio/{path.slug}/a/b/c.md"


# ─── Config: vault_learn_folder ───────────────────────────────────────────────


def test_learn_folder_config_default_and_override(client: TestClient, db_session, vault):
    path, a, _b, _c = _chain(db_session, slug="cfg")

    # Default surfaced through GET /config like the other vault_*_folder keys.
    assert client.get("/config").json()["vault_learn_folder"] == "Aprendizaje"

    resp = client.post("/config", json={"vault_learn_folder": "Estudio"})
    assert resp.status_code == 200
    assert resp.json()["vault_learn_folder"]["folder"] == "Estudio"
    assert client.get("/config").json()["vault_learn_folder"] == "Estudio"

    client.post(f"/learn/concepts/{a.id}/open")
    assert (vault / f"Estudio/{path.slug}/a.md").is_file()

    # Invalid names are rejected with 400 and keep the previous value.
    assert client.post("/config", json={"vault_learn_folder": "../evil"}).status_code == 400
    assert client.post("/config", json={"vault_learn_folder": "Estudio/../x"}).status_code == 400

    # "" resets to the default (clearable key).
    resp = client.post("/config", json={"vault_learn_folder": ""})
    assert resp.status_code == 200
    assert client.get("/config").json()["vault_learn_folder"] == "Aprendizaje"


def test_learn_folder_listed_in_config_keys(client: TestClient):
    keys = {k["key"] for k in client.get("/config/keys").json()["keys"]}
    assert "vault_learn_folder" in keys


def test_folder_rename_relocates_existing_note(client: TestClient, db_session, vault):
    path, a, _b, _c = _chain(db_session, slug="move")
    client.post(f"/learn/concepts/{a.id}/open")
    old = vault / f"Aprendizaje/{path.slug}/a.md"
    assert old.is_file()
    with old.open("a", encoding="utf-8") as fh:
        fh.write("\nMy own study notes.\n")

    learn_vault_service.set_learn_folder(db_session, "Estudio", USER)
    resp = client.post(f"/learn/concepts/{a.id}/open")
    assert resp.status_code == 200
    assert resp.json()["note_path"] == f"Estudio/{path.slug}/a.md"

    new = vault / f"Estudio/{path.slug}/a.md"
    assert new.is_file()
    assert not old.exists()
    assert "My own study notes." in _read(vault, f"Estudio/{path.slug}/a.md")


# ─── Checklist & state re-sync ────────────────────────────────────────────────


def test_items_sync_checkbox_and_progress_section(client: TestClient, db_session, vault):
    path, a, _b, _c = _chain(db_session, slug="sync")

    client.post(f"/learn/concepts/{a.id}/open")
    resp = client.put(f"/learn/concepts/{a.id}/items", json={"done": [0]})
    assert resp.status_code == 200

    content = _read(vault, f"Aprendizaje/{path.slug}/a.md")
    assert "- [x] item-0" in content
    assert "- [ ] item-1" in content
    assert _fm(vault, f"Aprendizaje/{path.slug}/a.md")["progress_pct"] == "50"


def test_master_updates_state_snapshot(client: TestClient, db_session, vault):
    path, a, b, _c = _chain(db_session, slug="mast")

    client.post(f"/learn/concepts/{a.id}/master")
    fm = _fm(vault, f"Aprendizaje/{path.slug}/a.md")
    assert fm["state"] == "mastered"
    content = _read(vault, f"Aprendizaje/{path.slug}/a.md")
    assert "Completado:" in content or "Mastered:" in content

    # B's index entry re-derives once A is mastered.
    client.post(f"/learn/concepts/{b.id}/open")
    assert _fm(vault, f"Aprendizaje/{path.slug}/a/b.md")["state"] == "available"

    client.post(f"/learn/concepts/{a.id}/reset")
    assert _fm(vault, f"Aprendizaje/{path.slug}/a.md")["state"] == "available"


def test_user_text_outside_markers_survives_regeneration(client: TestClient, db_session, vault):
    path, a, _b, _c = _chain(db_session, slug="preserve")
    client.post(f"/learn/concepts/{a.id}/open")
    note = vault / f"Aprendizaje/{path.slug}/a.md"
    with note.open("a", encoding="utf-8") as fh:
        fh.write("\n## Mis apuntes\n\nTexto del usuario.\n")

    client.put(f"/learn/concepts/{a.id}/items", json={"done": [0, 1]})

    content = _read(vault, f"Aprendizaje/{path.slug}/a.md")
    assert "Texto del usuario." in content
    assert "## Mis apuntes" in content
    assert "- [x] item-0" in content


def test_prerequisite_wikilinks_only_when_notes_exist(client: TestClient, db_session, vault):
    path, a, b, _c = _chain(db_session, slug="links")

    client.post(f"/learn/concepts/{b.id}/open")
    content = _read(vault, f"Aprendizaje/{path.slug}/a/b.md")
    assert "Prerequisitos" not in content and "Prerequisites" not in content

    client.post(f"/learn/concepts/{a.id}/open")
    client.post(f"/learn/concepts/{b.id}/open")  # regen picks up A's note
    content = _read(vault, f"Aprendizaje/{path.slug}/a/b.md")
    assert "[[a|" in content


# ─── Index notes ──────────────────────────────────────────────────────────────


def test_index_note_created_and_regenerated(client: TestClient, db_session, vault):
    path, a, b, _c = _chain(db_session, slug="idx")

    client.post(f"/learn/concepts/{a.id}/open")
    index = vault / f"Aprendizaje/{path.slug}/_index.md"
    assert index.is_file()
    fm = _fm(vault, f"Aprendizaje/{path.slug}/_index.md")
    assert fm["joidy_generated"] == "true"
    assert fm["path"] == path.slug
    content = _read(vault, f"Aprendizaje/{path.slug}/_index.md")
    assert "<!-- joidy:begin id=concepts -->" in content
    assert "[[a|" in content  # A's note exists → wikilinked
    assert "`available`" in content
    assert "`locked`" in content  # c is still locked

    client.post(f"/learn/concepts/{a.id}/master")
    content = _read(vault, f"Aprendizaje/{path.slug}/_index.md")
    assert "- [x] [[a|" in content
    assert "`mastered`" in content


def test_index_depth_mirrors_folder_nesting(client: TestClient, db_session, vault):
    path, a, b, c = _chain(db_session, slug="depth")
    client.post(f"/learn/concepts/{c.id}/open")

    content = _read(vault, f"Aprendizaje/{path.slug}/_index.md")
    # Root concept at depth 0, B nested one level, C (opened → wikilink)
    # two levels deep.
    assert re.search(r"^- \[.\] a — `", content, re.M)
    assert re.search(r"^  - \[.\] b — `", content, re.M)
    assert re.search(r"^    - \[.\] \[\[c\|", content, re.M)


# ─── Collision safety & no-vault degradation ─────────────────────────────────


def test_user_file_collision_never_clobbered(client: TestClient, db_session, vault):
    path, a, _b, _c = _chain(db_session, slug="collide")
    target = vault / f"Aprendizaje/{path.slug}/a.md"
    target.parent.mkdir(parents=True)
    target.write_text("# My own note\n\nUser content — not Joidy's.\n", encoding="utf-8")

    resp = client.post(f"/learn/concepts/{a.id}/open")
    assert resp.status_code == 200
    # Collision-safe writer refused → note_path stays null, file untouched.
    assert resp.json()["note_path"] is None
    assert "User content" in _read(vault, f"Aprendizaje/{path.slug}/a.md")
    assert db_session.query(ConceptProgress).one().note_path is None


def test_open_without_vault_still_succeeds(client: TestClient, db_session, monkeypatch):
    _path_, a, _b, _c = _chain(db_session, slug="novault")
    monkeypatch.setattr("config.settings.vault_path", "")

    resp = client.post(f"/learn/concepts/{a.id}/open")
    assert resp.status_code == 200
    assert resp.json()["state"] == "available"
    assert resp.json()["note_path"] is None


# ─── vault doctor convention ─────────────────────────────────────────────────


def test_doctor_knows_the_learn_folder(client: TestClient, db_session, vault):
    _path_, a, _b, _c = _chain(db_session, slug="doctor")
    client.post(f"/learn/concepts/{a.id}/open")

    report = run_vault_doctor(db_session, USER)
    entries = {f["name"]: f for f in report["folders"]}
    assert entries["learn"]["resolved"] == "Aprendizaje"
    assert entries["learn"]["exists"] is True
    assert entries["learn"]["valid"] is True
    # The managed notes under Aprendizaje/ are inside a managed folder —
    # never flagged as orphaned markers.
    assert not any(i["code"] == "marker_outside_managed_folder" for i in report["issues"])


def test_doctor_reports_invalid_learn_folder(client: TestClient, db_session, vault):
    ConfigRepository(db_session).set("vault_learn_folder", "..")

    report = run_vault_doctor(db_session, USER)
    entries = {f["name"]: f for f in report["folders"]}
    assert entries["learn"]["resolved"] == "Aprendizaje"  # fallback
    assert entries["learn"]["valid"] is False
    assert any(i["code"] == "invalid_folder_setting" for i in report["issues"])
