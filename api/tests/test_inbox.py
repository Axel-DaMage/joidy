"""Tests for the managed vault inbox folder + unified inbox triage (#1811).

Covers: folder auto-create, the rename/adopt/create matrix, safe-path
validation, quick-capture routing into the managed folder, the three-source
``GET /inbox`` merge, and every triage action's DB+filesystem consistency.
"""

import os

import pytest
from config import settings
from models.goal import Goal, GoalState
from models.note import Note, NoteTag, Tag
from models.planning import PlanningAssignment
from repositories import ConfigRepository
from services import inbox_service
from services.inbox_service import DEFAULT_INBOX_FOLDER, INBOX_FOLDER_CONFIG_KEY
from services.timezone_utils import get_local_today


@pytest.fixture(autouse=True)
def _no_embedding_trigger(monkeypatch):
    """POST /notes schedules ``trigger_embedding`` as a background task; it is
    unrelated to inbox behaviour and its failure path opens a real
    ``SessionLocal()`` — stub it like test_notes_embeddings_extra does."""

    async def _noop(*_args, **_kwargs):
        return None

    monkeypatch.setattr("routers.notes.trigger_embedding", _noop)


def _vault(tmp_path, monkeypatch) -> str:
    vault = str(tmp_path / "vault")
    os.makedirs(vault, exist_ok=True)
    monkeypatch.setattr(settings, "obsidian_vault_path", vault)
    return vault


def _inbox_note(db, title="Captura", folder=DEFAULT_INBOX_FOLDER, vault=None, tagged=True):
    """Create a note with the ``inbox`` tag; with ``vault`` also writes the file."""
    note = Note(title=title, content="contenido", source="joidy")
    if vault is not None:
        rel = f"{folder}/{title.lower().replace(' ', '-')}.md"
        full = os.path.join(vault, rel)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as f:
            f.write("contenido")
        note.source_path = f"{vault}/{rel}"
    db.add(note)
    db.flush()
    if tagged:
        tag = db.query(Tag).filter(Tag.name == "inbox").first()
        if tag is None:
            tag = Tag(name="inbox")
            db.add(tag)
            db.flush()
        db.add(NoteTag(note_id=note.id, tag_id=tag.id))
    db.commit()
    return note


def _inbox_goal(db, title="Idea suelta", state=GoalState.INBOX):
    goal = Goal(title=title, description="desc", state=state)
    db.add(goal)
    db.commit()
    return goal


# ─── ensure_inbox_folder / set_inbox_folder ──────────────────────────────────


def test_ensure_inbox_folder_creates_default(db_session, tmp_path, monkeypatch):
    vault = _vault(tmp_path, monkeypatch)
    assert not os.path.exists(os.path.join(vault, DEFAULT_INBOX_FOLDER))
    result = inbox_service.ensure_inbox_folder(db_session)
    assert result is not None
    assert os.path.isdir(os.path.join(vault, DEFAULT_INBOX_FOLDER))


def test_ensure_inbox_folder_never_empties_existing(db_session, tmp_path, monkeypatch):
    vault = _vault(tmp_path, monkeypatch)
    existing = os.path.join(vault, DEFAULT_INBOX_FOLDER)
    os.makedirs(existing)
    with open(os.path.join(existing, "keep.md"), "w") as f:
        f.write("precious")
    inbox_service.ensure_inbox_folder(db_session)
    assert open(os.path.join(existing, "keep.md")).read() == "precious"


def test_ensure_inbox_folder_no_vault_noop(db_session, monkeypatch):
    monkeypatch.setattr(settings, "obsidian_vault_path", "")
    assert inbox_service.ensure_inbox_folder(db_session) is None


def test_set_inbox_folder_creates_when_neither_exists(db_session, tmp_path, monkeypatch):
    vault = _vault(tmp_path, monkeypatch)
    result = inbox_service.set_inbox_folder(db_session, "Bandeja")
    assert result["action"] == "created"
    assert os.path.isdir(os.path.join(vault, "Bandeja"))
    assert ConfigRepository(db_session).get(INBOX_FOLDER_CONFIG_KEY) == "Bandeja"


def test_set_inbox_folder_renames_existing_and_rewrites_paths(db_session, tmp_path, monkeypatch):
    vault = _vault(tmp_path, monkeypatch)
    note = _inbox_note(db_session, title="captura", vault=vault)
    old_dir = os.path.join(vault, DEFAULT_INBOX_FOLDER)
    assert os.path.isdir(old_dir)

    result = inbox_service.set_inbox_folder(db_session, "1 - Bandeja")
    assert result["action"] == "renamed"
    assert result["paths_rewritten"] >= 1
    assert not os.path.exists(old_dir)
    assert os.path.isfile(os.path.join(vault, "1 - Bandeja", "captura.md"))
    db_session.refresh(note)
    assert note.source_path == f"{vault}/1 - Bandeja/captura.md"


def test_set_inbox_folder_adopts_existing_target_leaves_old(db_session, tmp_path, monkeypatch):
    vault = _vault(tmp_path, monkeypatch)
    _inbox_note(db_session, title="captura", vault=vault)
    os.makedirs(os.path.join(vault, "Bandeja"))
    with open(os.path.join(vault, "Bandeja", "otra.md"), "w") as f:
        f.write("ya existia")

    result = inbox_service.set_inbox_folder(db_session, "Bandeja")
    assert result["action"] == "adopted"
    # Old folder untouched; new folder's contents untouched.
    assert os.path.isfile(os.path.join(vault, DEFAULT_INBOX_FOLDER, "captura.md"))
    assert open(os.path.join(vault, "Bandeja", "otra.md")).read() == "ya existia"


def test_set_inbox_folder_no_vault_saves_only(db_session, monkeypatch):
    monkeypatch.setattr(settings, "obsidian_vault_path", "")
    result = inbox_service.set_inbox_folder(db_session, "Bandeja")
    assert result["action"] == "saved"
    assert ConfigRepository(db_session).get(INBOX_FOLDER_CONFIG_KEY) == "Bandeja"


def test_set_inbox_folder_empty_resets_to_default(db_session, tmp_path, monkeypatch):
    _vault(tmp_path, monkeypatch)
    ConfigRepository(db_session).set(INBOX_FOLDER_CONFIG_KEY, "Custom")
    db_session.commit()
    result = inbox_service.set_inbox_folder(db_session, "  ")
    assert result["folder"] == DEFAULT_INBOX_FOLDER


def test_set_inbox_folder_validation_matrix(db_session, tmp_path, monkeypatch):
    _vault(tmp_path, monkeypatch)
    for bad in (
        "../escape",
        "a/../b",
        ".hidden",
        "a/.h",
        ".",
        "..",
        "/absolute",
        "bad\\name",
        "bad:name",
        "a//b",
        "a" * 256,
    ):
        try:
            inbox_service.set_inbox_folder(db_session, bad)
        except inbox_service.InboxValidationError:
            continue
        raise AssertionError(f"expected InboxValidationError for {bad!r}")


def test_config_endpoint_roundtrip(client, db_session, tmp_path, monkeypatch):
    vault = _vault(tmp_path, monkeypatch)
    resp = client.post("/config/", json={"vault_inbox_folder": "Bandeja"})
    assert resp.status_code == 200
    assert resp.json()["vault_inbox_folder"]["action"] == "created"
    assert os.path.isdir(os.path.join(vault, "Bandeja"))

    resp = client.get("/config/")
    assert resp.status_code == 200
    assert resp.json()["vault_inbox_folder"] == "Bandeja"
    assert "vault_inbox_folder" in resp.json()["configured_keys"]


def test_config_endpoint_rejects_invalid_inbox_folder(client, tmp_path, monkeypatch):
    _vault(tmp_path, monkeypatch)
    for bad in ("../escape", ".hidden", "/absolute"):
        resp = client.post("/config/", json={"vault_inbox_folder": bad})
        assert resp.status_code == 400, f"expected 400 for {bad!r}"


# ─── Quick capture routing ───────────────────────────────────────────────────


def test_quick_capture_lands_in_managed_folder(client, db_session, tmp_path, monkeypatch):
    vault = _vault(tmp_path, monkeypatch)
    resp = client.post("/notes/", json={"title": "Idea rapida", "content": "cuerpo", "tags": ["inbox"]})
    assert resp.status_code == 201
    body = resp.json()
    assert body["source_path"] == f"{vault}/{DEFAULT_INBOX_FOLDER}/idea-rapida.md"
    assert os.path.isfile(os.path.join(vault, DEFAULT_INBOX_FOLDER, "idea-rapida.md"))
    assert "inbox" in body["tags"]


def test_quick_capture_unique_filename_on_collision(client, db_session, tmp_path, monkeypatch):
    vault = _vault(tmp_path, monkeypatch)
    for expected in ("idea.md", "idea-2.md"):
        resp = client.post("/notes/", json={"title": "Idea", "content": "x", "tags": ["inbox"]})
        assert resp.status_code == 201
        assert resp.json()["source_path"] == f"{vault}/{DEFAULT_INBOX_FOLDER}/{expected}"


def test_quick_capture_no_vault_stays_folderless(client, db_session, monkeypatch):
    monkeypatch.setattr(settings, "obsidian_vault_path", "")
    resp = client.post("/notes/", json={"title": "Idea", "content": "x", "tags": ["inbox"]})
    assert resp.status_code == 201
    assert resp.json()["source_path"] is None


def test_quick_capture_explicit_source_path_wins(client, tmp_path, monkeypatch):
    vault = _vault(tmp_path, monkeypatch)
    resp = client.post(
        "/notes/",
        json={"title": "Idea", "content": "x", "tags": ["inbox"], "source_path": f"{vault}/Otros/n.md"},
    )
    assert resp.status_code == 201
    assert resp.json()["source_path"] == f"{vault}/Otros/n.md"


# ─── GET /inbox merge ─────────────────────────────────────────────────────────


def test_inbox_merges_three_sources(client, db_session, tmp_path, monkeypatch):
    vault = _vault(tmp_path, monkeypatch)
    tagged = _inbox_note(db_session, title="Nota suelta")  # folderless, tag only
    goal = _inbox_goal(db_session)
    os.makedirs(os.path.join(vault, DEFAULT_INBOX_FOLDER))
    with open(os.path.join(vault, DEFAULT_INBOX_FOLDER, "soltado.md"), "w") as f:
        f.write("# Soltado\n\ncontenido del archivo")

    resp = client.get("/inbox")
    assert resp.status_code == 200
    data = resp.json()
    assert data["folder"] == DEFAULT_INBOX_FOLDER
    assert data["vault_configured"] is True
    assert data["count"] == 3
    by_kind = {i["kind"]: i for i in data["items"]}
    assert by_kind["note"]["ref_id"] == tagged.id
    assert by_kind["note"]["origins"] == ["note_tag"]
    assert by_kind["goal"]["ref_id"] == goal.id
    assert by_kind["goal"]["origins"] == ["goal_state"]
    assert by_kind["file"]["rel_path"] == f"{DEFAULT_INBOX_FOLDER}/soltado.md"
    assert by_kind["file"]["origins"] == ["vault_file"]


def test_inbox_dedupes_tagged_note_living_in_folder(client, db_session, tmp_path, monkeypatch):
    vault = _vault(tmp_path, monkeypatch)
    note = _inbox_note(db_session, title="captura", vault=vault)
    resp = client.get("/inbox")
    items = resp.json()["items"]
    assert len(items) == 1
    assert items[0]["kind"] == "note"
    assert items[0]["ref_id"] == note.id
    assert set(items[0]["origins"]) == {"note_tag", "vault_file"}
    assert items[0]["in_inbox_folder"] is True


def test_inbox_lists_untagged_note_file_in_folder(client, db_session, tmp_path, monkeypatch):
    vault = _vault(tmp_path, monkeypatch)
    note = _inbox_note(db_session, title="captura", vault=vault, tagged=False)
    resp = client.get("/inbox")
    items = resp.json()["items"]
    assert len(items) == 1
    assert items[0]["ref_id"] == note.id
    assert items[0]["origins"] == ["vault_file"]


def test_inbox_no_vault_db_items_still_work(client, db_session, monkeypatch):
    monkeypatch.setattr(settings, "obsidian_vault_path", "")
    _inbox_note(db_session, title="folderless")
    _inbox_goal(db_session)
    resp = client.get("/inbox")
    data = resp.json()
    assert data["vault_configured"] is False
    assert data["count"] == 2
    assert {i["kind"] for i in data["items"]} == {"note", "goal"}


def test_inbox_empty_when_nothing(client, db_session, tmp_path, monkeypatch):
    _vault(tmp_path, monkeypatch)
    inbox_service.ensure_inbox_folder(db_session)
    resp = client.get("/inbox")
    assert resp.json()["count"] == 0
    assert resp.json()["items"] == []


def test_inbox_requires_auth(client_no_auth):
    assert client_no_auth.get("/inbox").status_code == 401
    assert (
        client_no_auth.post("/inbox/triage", json={"kind": "note", "ref_id": 1, "action": "delete"}).status_code == 401
    )


# ─── Triage: note items ───────────────────────────────────────────────────────


def test_triage_note_to_task_today(client, db_session, tmp_path, monkeypatch):
    vault = _vault(tmp_path, monkeypatch)
    note = _inbox_note(db_session, title="captura", vault=vault)
    resp = client.post("/inbox/triage", json={"kind": "note", "ref_id": note.id, "action": "task_today"})
    assert resp.status_code == 200
    body = resp.json()
    goal = db_session.get(Goal, body["goal_id"])
    assert goal is not None and goal.state == GoalState.ACTIVE and goal.note_id == note.id
    assert db_session.query(PlanningAssignment).filter_by(goal_id=goal.id).count() == 1
    db_session.refresh(note)
    assert all(nt.tag.name != "inbox" for nt in note.tags)
    # File moved out of the inbox folder (default: vault root).
    assert not os.path.exists(os.path.join(vault, DEFAULT_INBOX_FOLDER, "captura.md"))
    assert os.path.isfile(os.path.join(vault, "captura.md"))
    assert note.source_path == f"{vault}/captura.md"


def test_triage_note_to_goal_without_assignment(client, db_session, tmp_path, monkeypatch):
    vault = _vault(tmp_path, monkeypatch)
    note = _inbox_note(db_session, title="captura", vault=vault)
    resp = client.post("/inbox/triage", json={"kind": "note", "ref_id": note.id, "action": "goal"})
    assert resp.status_code == 200
    goal = db_session.get(Goal, resp.json()["goal_id"])
    assert goal is not None and goal.state == GoalState.ACTIVE
    assert db_session.query(PlanningAssignment).filter_by(goal_id=goal.id).count() == 0


def test_triage_note_keep_as_note_moves_and_untags(client, db_session, tmp_path, monkeypatch):
    vault = _vault(tmp_path, monkeypatch)
    note = _inbox_note(db_session, title="captura", vault=vault)
    resp = client.post(
        "/inbox/triage",
        json={"kind": "note", "ref_id": note.id, "action": "keep_note", "target_folder": "Notas"},
    )
    assert resp.status_code == 200
    assert resp.json()["moved_to"] == "Notas/captura.md"
    db_session.refresh(note)
    assert note.source_path == f"{vault}/Notas/captura.md"
    assert os.path.isfile(os.path.join(vault, "Notas", "captura.md"))
    assert all(nt.tag.name != "inbox" for nt in note.tags)


def test_triage_note_keep_folderless_only_untags(client, db_session, tmp_path, monkeypatch):
    _vault(tmp_path, monkeypatch)
    note = _inbox_note(db_session, title="folderless")
    resp = client.post("/inbox/triage", json={"kind": "note", "ref_id": note.id, "action": "keep_note"})
    assert resp.status_code == 200
    assert resp.json()["moved_to"] is None
    db_session.refresh(note)
    assert note.source_path is None
    assert all(nt.tag.name != "inbox" for nt in note.tags)


def test_triage_note_delete_removes_row_and_file(client, db_session, tmp_path, monkeypatch):
    vault = _vault(tmp_path, monkeypatch)
    note = _inbox_note(db_session, title="captura", vault=vault)
    resp = client.post("/inbox/triage", json={"kind": "note", "ref_id": note.id, "action": "delete"})
    assert resp.status_code == 200
    assert db_session.get(Note, note.id) is None
    assert not os.path.exists(os.path.join(vault, DEFAULT_INBOX_FOLDER, "captura.md"))


def test_triage_note_delete_keeps_file_outside_inbox(client, db_session, tmp_path, monkeypatch):
    vault = _vault(tmp_path, monkeypatch)
    note = _inbox_note(db_session, title="captura", folder="Notas", vault=vault)
    resp = client.post("/inbox/triage", json={"kind": "note", "ref_id": note.id, "action": "delete"})
    assert resp.status_code == 200
    assert db_session.get(Note, note.id) is None
    # Conservative: files outside the managed inbox folder stay on disk.
    assert os.path.isfile(os.path.join(vault, "Notas", "captura.md"))


def test_triage_note_move_conflict_409(client, db_session, tmp_path, monkeypatch):
    vault = _vault(tmp_path, monkeypatch)
    note = _inbox_note(db_session, title="captura", vault=vault)
    os.makedirs(os.path.join(vault, "Notas"))
    with open(os.path.join(vault, "Notas", "captura.md"), "w") as f:
        f.write("otro")
    resp = client.post(
        "/inbox/triage",
        json={"kind": "note", "ref_id": note.id, "action": "keep_note", "target_folder": "Notas"},
    )
    assert resp.status_code == 409
    db_session.refresh(note)
    assert note.source_path == f"{vault}/{DEFAULT_INBOX_FOLDER}/captura.md"
    assert os.path.isfile(os.path.join(vault, DEFAULT_INBOX_FOLDER, "captura.md"))
    assert open(os.path.join(vault, "Notas", "captura.md")).read() == "otro"


# ─── Triage: goal items ───────────────────────────────────────────────────────


def test_triage_goal_to_task_today(client, db_session):
    goal = _inbox_goal(db_session)
    resp = client.post(
        "/inbox/triage", json={"kind": "goal", "ref_id": goal.id, "action": "task_today", "priority": 50}
    )
    assert resp.status_code == 200
    db_session.refresh(goal)
    assert goal.state == GoalState.ACTIVE
    assert goal.priority == 50
    # The triage path assigns to the user-local calendar day
    # (``_assign_goal_to_today`` → ``get_local_today()``, deliberately local
    # midnight per the #1818 audit) — assert against the same clock, not the
    # raw UTC date, so the test can't drift across a tz boundary (#2332).
    today = get_local_today()
    assert db_session.query(PlanningAssignment).filter_by(goal_id=goal.id, date=today).count() == 1


def test_triage_goal_to_goal_activates(client, db_session):
    goal = _inbox_goal(db_session)
    resp = client.post("/inbox/triage", json={"kind": "goal", "ref_id": goal.id, "action": "goal"})
    assert resp.status_code == 200
    db_session.refresh(goal)
    assert goal.state == GoalState.ACTIVE
    assert db_session.query(PlanningAssignment).filter_by(goal_id=goal.id).count() == 0


def test_triage_goal_keep_as_note_converts(client, db_session):
    goal = _inbox_goal(db_session)
    resp = client.post("/inbox/triage", json={"kind": "goal", "ref_id": goal.id, "action": "keep_note"})
    assert resp.status_code == 200
    note = db_session.get(Note, resp.json()["note_id"])
    assert note is not None and note.title == goal.title
    assert db_session.get(Goal, goal.id) is None


def test_triage_goal_delete(client, db_session):
    goal = _inbox_goal(db_session)
    resp = client.post("/inbox/triage", json={"kind": "goal", "ref_id": goal.id, "action": "delete"})
    assert resp.status_code == 200
    assert db_session.get(Goal, goal.id) is None


def test_triage_goal_not_in_inbox_409(client, db_session):
    goal = _inbox_goal(db_session, state=GoalState.ACTIVE)
    resp = client.post("/inbox/triage", json={"kind": "goal", "ref_id": goal.id, "action": "delete"})
    assert resp.status_code == 409


# ─── Triage: file items ───────────────────────────────────────────────────────


def test_triage_file_keep_note_imports_and_moves(client, db_session, tmp_path, monkeypatch):
    vault = _vault(tmp_path, monkeypatch)
    os.makedirs(os.path.join(vault, DEFAULT_INBOX_FOLDER))
    src = os.path.join(vault, DEFAULT_INBOX_FOLDER, "idea.md")
    with open(src, "w") as f:
        f.write("# Idea\n\nnota suelta")
    resp = client.post(
        "/inbox/triage",
        json={"kind": "file", "rel_path": f"{DEFAULT_INBOX_FOLDER}/idea.md", "action": "keep_note"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["moved_to"] == "idea.md"  # default target: vault root
    note = db_session.get(Note, body["note_id"])
    assert note is not None and note.source_path == f"{vault}/idea.md"
    assert os.path.isfile(os.path.join(vault, "idea.md"))
    assert not os.path.exists(src)


def test_triage_file_task_today_imports_moves_assigns(client, db_session, tmp_path, monkeypatch):
    vault = _vault(tmp_path, monkeypatch)
    os.makedirs(os.path.join(vault, DEFAULT_INBOX_FOLDER))
    with open(os.path.join(vault, DEFAULT_INBOX_FOLDER, "idea.md"), "w") as f:
        f.write("contenido")
    resp = client.post(
        "/inbox/triage",
        json={
            "kind": "file",
            "rel_path": f"{DEFAULT_INBOX_FOLDER}/idea.md",
            "action": "task_today",
            "target_folder": "Notas",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    goal = db_session.get(Goal, body["goal_id"])
    assert goal is not None and goal.state == GoalState.ACTIVE
    assert db_session.query(PlanningAssignment).filter_by(goal_id=goal.id).count() == 1
    assert os.path.isfile(os.path.join(vault, "Notas", "idea.md"))


def test_triage_file_delete(client, db_session, tmp_path, monkeypatch):
    vault = _vault(tmp_path, monkeypatch)
    os.makedirs(os.path.join(vault, DEFAULT_INBOX_FOLDER))
    src = os.path.join(vault, DEFAULT_INBOX_FOLDER, "idea.md")
    with open(src, "w") as f:
        f.write("x")
    resp = client.post(
        "/inbox/triage", json={"kind": "file", "rel_path": f"{DEFAULT_INBOX_FOLDER}/idea.md", "action": "delete"}
    )
    assert resp.status_code == 200
    assert not os.path.exists(src)


def test_triage_file_outside_inbox_rejected(client, db_session, tmp_path, monkeypatch):
    vault = _vault(tmp_path, monkeypatch)
    os.makedirs(os.path.join(vault, "Notas"))
    with open(os.path.join(vault, "Notas", "fuera.md"), "w") as f:
        f.write("x")
    resp = client.post("/inbox/triage", json={"kind": "file", "rel_path": "Notas/fuera.md", "action": "delete"})
    assert resp.status_code == 400
    assert os.path.isfile(os.path.join(vault, "Notas", "fuera.md"))


def test_triage_file_traversal_rejected(client, db_session, tmp_path, monkeypatch):
    _vault(tmp_path, monkeypatch)
    resp = client.post(
        "/inbox/triage",
        json={"kind": "file", "rel_path": f"{DEFAULT_INBOX_FOLDER}/../../etc/passwd.md", "action": "delete"},
    )
    assert resp.status_code == 400


def test_triage_file_missing_404(client, db_session, tmp_path, monkeypatch):
    vault = _vault(tmp_path, monkeypatch)
    os.makedirs(os.path.join(vault, DEFAULT_INBOX_FOLDER))
    resp = client.post(
        "/inbox/triage",
        json={"kind": "file", "rel_path": f"{DEFAULT_INBOX_FOLDER}/nope.md", "action": "delete"},
    )
    assert resp.status_code == 404


def test_triage_missing_item_404(client, db_session):
    resp = client.post("/inbox/triage", json={"kind": "note", "ref_id": 999, "action": "delete"})
    assert resp.status_code == 404


def test_triage_bad_params_400(client, db_session):
    resp = client.post("/inbox/triage", json={"kind": "note", "action": "delete"})
    assert resp.status_code == 400
    resp = client.post("/inbox/triage", json={"kind": "file", "action": "delete"})
    assert resp.status_code == 400
    resp = client.post("/inbox/triage", json={"kind": "note", "ref_id": 1, "action": "bogus"})
    assert resp.status_code == 422
