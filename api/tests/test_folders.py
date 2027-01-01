"""Tests for folders router security and path validation."""

import os

from config import settings
from models.note import Note
from repositories import ConfigRepository
from services.inbox_service import INBOX_FOLDER_CONFIG_KEY


def test_create_folder_requires_auth(client_no_auth):
    resp = client_no_auth.post("/folders/", json={"path": "test-folder"})
    assert resp.status_code == 401


def test_delete_folder_requires_auth(client_no_auth):
    resp = client_no_auth.delete("/folders/test-folder")
    assert resp.status_code == 401


def test_create_folder_path_traversal(client, monkeypatch, tmp_path):
    vault = str(tmp_path / "vault")
    os.makedirs(vault, exist_ok=True)
    monkeypatch.setattr(settings, "vault_path", vault)

    resp = client.post("/folders/", json={"path": "../outside"})
    assert resp.status_code == 400


def test_create_folder_success(client, monkeypatch, tmp_path):
    vault = str(tmp_path / "vault")
    os.makedirs(vault, exist_ok=True)
    monkeypatch.setattr(settings, "vault_path", vault)

    resp = client.post("/folders/", json={"path": "notes/daily"})
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "path": "notes/daily"}
    assert os.path.isdir(os.path.join(vault, "notes", "daily"))


def test_create_folder_already_exists(client, monkeypatch, tmp_path):
    vault = str(tmp_path / "vault")
    os.makedirs(vault, exist_ok=True)
    monkeypatch.setattr(settings, "vault_path", vault)

    # Pre-create the folder so the endpoint sees it as existing.
    os.makedirs(os.path.join(vault, "existing-folder"), exist_ok=True)

    resp = client.post("/folders/", json={"path": "existing-folder"})
    assert resp.status_code == 400
    assert resp.json()["detail"] == "Folder already exists"


def test_create_folder_no_vault_path(client, monkeypatch):
    """When no vault path is configured, folder creation returns 400."""
    monkeypatch.setattr(settings, "vault_path", "")

    resp = client.post("/folders/", json={"path": "some-folder"})
    assert resp.status_code == 400
    assert "Vault path is not configured" in resp.json()["detail"]


def test_create_folder_invalid_name(client, monkeypatch, tmp_path):
    vault = str(tmp_path / "vault")
    os.makedirs(vault, exist_ok=True)
    monkeypatch.setattr(settings, "vault_path", vault)

    for bad in ["bad\\name", "bad:name", "bad*name", "../escape", ".", "..", "a//b"]:
        resp = client.post("/folders/", json={"path": bad})
        assert resp.status_code == 400, f"expected 400 for {bad!r}"
        assert resp.json()["detail"] == "Invalid folder name"


def test_create_folder_name_too_long(client, monkeypatch, tmp_path):
    vault = str(tmp_path / "vault")
    os.makedirs(vault, exist_ok=True)
    monkeypatch.setattr(settings, "vault_path", vault)

    resp = client.post("/folders/", json={"path": "a" * 256})
    assert resp.status_code == 400
    assert resp.json()["detail"] == "Folder name too long"


def test_list_folders_requires_auth(client_no_auth):
    resp = client_no_auth.get("/folders/")
    assert resp.status_code == 401


def test_list_folders_empty(client, monkeypatch, tmp_path):
    vault = str(tmp_path / "vault")
    os.makedirs(vault, exist_ok=True)
    monkeypatch.setattr(settings, "vault_path", vault)

    resp = client.get("/folders/")
    assert resp.status_code == 200
    assert resp.json() == {"folders": []}


def test_list_folders_returns_nested_and_skips_internal(client, monkeypatch, tmp_path):
    vault = str(tmp_path / "vault")
    os.makedirs(os.path.join(vault, "Proyectos", "Sub"), exist_ok=True)
    os.makedirs(os.path.join(vault, "Notas"), exist_ok=True)
    os.makedirs(os.path.join(vault, ".obsidian"), exist_ok=True)
    monkeypatch.setattr(settings, "vault_path", vault)

    resp = client.get("/folders/")
    assert resp.status_code == 200
    assert resp.json()["folders"] == ["Notas", "Proyectos", "Proyectos/Sub"]


def test_list_folders_no_vault_path(client, monkeypatch):
    monkeypatch.setattr(settings, "vault_path", "")

    resp = client.get("/folders/")
    assert resp.status_code == 400
    assert "Vault path is not configured" in resp.json()["detail"]


def test_delete_folder_success(client, monkeypatch, tmp_path):
    vault = str(tmp_path / "vault")
    os.makedirs(vault, exist_ok=True)
    monkeypatch.setattr(settings, "vault_path", vault)

    # Create a folder to delete.
    folder = os.path.join(vault, "to-delete")
    os.makedirs(folder, exist_ok=True)

    resp = client.delete("/folders/to-delete")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}
    assert not os.path.exists(folder)


def test_delete_folder_not_found(client, monkeypatch, tmp_path):
    vault = str(tmp_path / "vault")
    os.makedirs(vault, exist_ok=True)
    monkeypatch.setattr(settings, "vault_path", vault)

    resp = client.delete("/folders/nonexistent-folder")
    assert resp.status_code == 404
    assert resp.json()["detail"] == "Folder not found"


def test_delete_folder_vault_root_rejected(client, monkeypatch, tmp_path):
    """Paths resolving to the vault root must not rmtree the vault (#1313).

    "." and ".."-style segments (literal or %2e%2e-decoded by the router) all
    resolve to the vault itself; the delete must be rejected and the vault
    left untouched.
    """
    vault = str(tmp_path / "vault")
    os.makedirs(os.path.join(vault, "keep"), exist_ok=True)
    monkeypatch.setattr(settings, "vault_path", vault)

    for url in ("/folders/.", "/folders/x/..", "/folders/x/y/../..", "/folders/a/%2e%2e"):
        resp = client.delete(url)
        assert resp.status_code == 400, f"expected 400 for {url!r}"

    assert os.listdir(vault) == ["keep"]


def test_delete_folder_hidden_or_internal_rejected(client, monkeypatch, tmp_path):
    """Dirs pruned from listing must be undeletable through the API (#1313).

    _list_vault_folders hides dot-dirs at any depth; allowing
    DELETE on them would let the API destroy Obsidian config, git history or
    hidden state it never exposes.
    """
    protected = (".obsidian", ".git", ".trash", "parent/.hidden", "sub/.hidden")
    vault = str(tmp_path / "vault")
    for rel in protected:
        os.makedirs(os.path.join(vault, rel), exist_ok=True)
    monkeypatch.setattr(settings, "vault_path", vault)

    for rel in protected:
        resp = client.delete(f"/folders/{rel}")
        assert resp.status_code == 400, f"expected 400 for {rel!r}"
        assert os.path.isdir(os.path.join(vault, rel))


def test_delete_folder_symlink_to_vault_root_rejected(client, monkeypatch, tmp_path):
    """A symlinked dir whose realpath is the vault root is depth-0 (#1313).

    Name validation cannot catch this: "link" is a valid folder name — only
    the realpath-equals-vault guard rejects it.
    """
    vault = str(tmp_path / "vault")
    os.makedirs(os.path.join(vault, "keep"), exist_ok=True)
    link = os.path.join(vault, "link")
    os.symlink(vault, link)
    monkeypatch.setattr(settings, "vault_path", vault)

    resp = client.delete("/folders/link")
    assert resp.status_code == 400
    assert resp.json()["detail"] == "Cannot target the vault root"
    assert os.path.isdir(os.path.join(vault, "keep"))
    assert os.path.islink(link)


def test_create_folder_hidden_or_internal_rejected(client, monkeypatch, tmp_path):
    """Create shares the denylist: hidden/internal dirs stay untouchable (#1313)."""
    vault = str(tmp_path / "vault")
    os.makedirs(vault, exist_ok=True)
    monkeypatch.setattr(settings, "vault_path", vault)

    for bad in (".obsidian", ".git", "parent/.hidden"):
        resp = client.post("/folders/", json={"path": bad})
        assert resp.status_code == 400, f"expected 400 for {bad!r}"
        assert not os.path.exists(os.path.join(vault, bad))


# ─── POST /folders/rename ────────────────────────────────────────────────────


def _rename_vault(tmp_path, monkeypatch) -> str:
    vault = str(tmp_path / "vault")
    os.makedirs(vault, exist_ok=True)
    monkeypatch.setattr(settings, "vault_path", vault)
    return vault


def _note_in_folder(db, vault: str, rel: str, title: str = "nota") -> Note:
    """Note whose file lives at vault-relative ``rel`` on disk."""
    full = os.path.join(vault, rel)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "w", encoding="utf-8") as f:
        f.write("contenido")
    note = Note(title=title, content="contenido", source="joidy", source_path=f"{vault}/{rel}")
    db.add(note)
    db.commit()
    return note


def test_rename_folder_requires_auth(client_no_auth):
    resp = client_no_auth.post("/folders/rename", json={"old_path": "a", "new_path": "b"})
    assert resp.status_code == 401


def test_rename_folder_moves_on_disk_and_rewrites_paths(client, db_session, tmp_path, monkeypatch):
    vault = _rename_vault(tmp_path, monkeypatch)
    note = _note_in_folder(db_session, vault, "Old/sub/nota.md")

    resp = client.post("/folders/rename", json={"old_path": "Old", "new_path": "New"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["old_path"] == "Old"
    assert body["new_path"] == "New"
    assert body["paths_rewritten"] == 1
    assert not os.path.exists(os.path.join(vault, "Old"))
    assert os.path.isfile(os.path.join(vault, "New", "sub", "nota.md"))
    db_session.refresh(note)
    assert note.source_path == f"{vault}/New/sub/nota.md"


def test_rename_folder_nested_move(client, db_session, tmp_path, monkeypatch):
    vault = _rename_vault(tmp_path, monkeypatch)
    note = _note_in_folder(db_session, vault, "a/nota.md")

    resp = client.post("/folders/rename", json={"old_path": "a", "new_path": "x/y/z"})
    assert resp.status_code == 200
    assert os.path.isfile(os.path.join(vault, "x", "y", "z", "nota.md"))
    db_session.refresh(note)
    assert note.source_path == f"{vault}/x/y/z/nota.md"


def test_rename_folder_syncs_managed_env_folders(client, db_session, persisted_env, tmp_path, monkeypatch):
    vault = _rename_vault(tmp_path, monkeypatch)
    os.makedirs(os.path.join(vault, "Objetivos"))
    monkeypatch.setattr(settings, "vault_objectives_folder", "Objetivos")
    monkeypatch.setattr(settings, "vault_skills_folder", "Objetivos/Sub")

    resp = client.post("/folders/rename", json={"old_path": "Objetivos", "new_path": "Metas"})
    assert resp.status_code == 200
    assert set(resp.json()["config_keys_updated"]) == {
        "vault_objectives_folder",
        "vault_skills_folder",
    }
    assert settings.vault_objectives_folder == "Metas"
    # Descendant values keep their suffix under the new folder name.
    assert settings.vault_skills_folder == "Metas/Sub"
    persisted = persisted_env.read_text()
    assert "VAULT_OBJECTIVES_FOLDER=Metas" in persisted
    assert "VAULT_SKILLS_FOLDER=Metas/Sub" in persisted


def test_rename_folder_syncs_db_backed_folders(client, db_session, tmp_path, monkeypatch):
    vault = _rename_vault(tmp_path, monkeypatch)
    os.makedirs(os.path.join(vault, "0 - Inbox"))
    os.makedirs(os.path.join(vault, "Templates"))

    resp = client.post("/folders/rename", json={"old_path": "0 - Inbox", "new_path": "Entrada"})
    assert resp.status_code == 200
    assert resp.json()["config_keys_updated"] == ["vault_inbox_folder"]
    assert ConfigRepository(db_session).get(INBOX_FOLDER_CONFIG_KEY) == "Entrada"
    # The untouched templates setting stays absent (default still applies).
    assert ConfigRepository(db_session).get("vault_templates_folder") is None


def test_rename_folder_leaves_unrelated_config_alone(client, db_session, tmp_path, monkeypatch):
    vault = _rename_vault(tmp_path, monkeypatch)
    os.makedirs(os.path.join(vault, "Random"))
    monkeypatch.setattr(settings, "vault_objectives_folder", "Objetivos")

    resp = client.post("/folders/rename", json={"old_path": "Random", "new_path": "Other"})
    assert resp.status_code == 200
    assert resp.json()["config_keys_updated"] == []
    assert settings.vault_objectives_folder == "Objetivos"


def test_rename_folder_404_when_missing(client, tmp_path, monkeypatch):
    _rename_vault(tmp_path, monkeypatch)
    resp = client.post("/folders/rename", json={"old_path": "ghost", "new_path": "b"})
    assert resp.status_code == 404


def test_rename_folder_409_when_target_exists(client, tmp_path, monkeypatch):
    vault = _rename_vault(tmp_path, monkeypatch)
    os.makedirs(os.path.join(vault, "a"))
    os.makedirs(os.path.join(vault, "b"))
    resp = client.post("/folders/rename", json={"old_path": "a", "new_path": "b"})
    assert resp.status_code == 409
    assert os.path.isdir(os.path.join(vault, "a"))


def test_rename_folder_same_path_is_noop(client, tmp_path, monkeypatch):
    vault = _rename_vault(tmp_path, monkeypatch)
    os.makedirs(os.path.join(vault, "a"))
    resp = client.post("/folders/rename", json={"old_path": "a", "new_path": "a"})
    assert resp.status_code == 200
    assert resp.json()["status"] == "unchanged"


def test_rename_folder_rejects_invalid_names(client, tmp_path, monkeypatch):
    vault = _rename_vault(tmp_path, monkeypatch)
    os.makedirs(os.path.join(vault, "a"))
    for bad in ("../escape", ".hidden", "a//b", "bad:name", "/absolute"):
        resp = client.post("/folders/rename", json={"old_path": "a", "new_path": bad})
        assert resp.status_code == 400, f"expected 400 for {bad!r}"
    resp = client.post("/folders/rename", json={"old_path": "..", "new_path": "b"})
    assert resp.status_code == 400


def test_rename_folder_rejects_symlink(client, tmp_path, monkeypatch):
    vault = _rename_vault(tmp_path, monkeypatch)
    os.makedirs(os.path.join(vault, "real"))
    os.symlink(os.path.join(vault, "real"), os.path.join(vault, "link"))
    resp = client.post("/folders/rename", json={"old_path": "link", "new_path": "b"})
    assert resp.status_code == 400


def test_rename_folder_rejects_move_inside_itself(client, tmp_path, monkeypatch):
    vault = _rename_vault(tmp_path, monkeypatch)
    os.makedirs(os.path.join(vault, "a"))
    resp = client.post("/folders/rename", json={"old_path": "a", "new_path": "a/b"})
    assert resp.status_code == 400
    assert os.path.isdir(os.path.join(vault, "a"))


def test_rename_folder_no_vault_path(client, monkeypatch):
    monkeypatch.setattr(settings, "vault_path", "")
    resp = client.post("/folders/rename", json={"old_path": "a", "new_path": "b"})
    assert resp.status_code == 400
    assert "Vault path is not configured" in resp.json()["detail"]


def test_rename_folder_not_a_folder(client, tmp_path, monkeypatch):
    vault = _rename_vault(tmp_path, monkeypatch)
    with open(os.path.join(vault, "file.md"), "w") as f:
        f.write("x")
    resp = client.post("/folders/rename", json={"old_path": "file.md", "new_path": "b"})
    assert resp.status_code == 400
