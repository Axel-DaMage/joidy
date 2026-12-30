"""Tests for note templates: configurable vault folder + listing (#2530).

Covers the ``vault_templates_folder`` system_config plumbing (GET/POST
/config round-trip, strict validation, default fallback) and the confined
``GET /vault/templates`` listing (hidden files, non-markdown, symlink escapes
and missing folders).
"""

import os

import pytest
from config import settings
from repositories import ConfigRepository
from services import template_service
from services.template_service import DEFAULT_TEMPLATES_FOLDER, TEMPLATES_FOLDER_CONFIG_KEY


def _vault(tmp_path, monkeypatch) -> str:
    vault = str(tmp_path / "vault")
    os.makedirs(vault, exist_ok=True)
    monkeypatch.setattr(settings, "obsidian_vault_path", vault)
    return vault


def _write(vault: str, rel: str, content: str) -> str:
    full = os.path.join(vault, rel)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "w", encoding="utf-8") as f:
        f.write(content)
    return full


# ─── get/set templates folder ────────────────────────────────────────────────


def test_get_templates_folder_defaults(db_session, tmp_path, monkeypatch):
    _vault(tmp_path, monkeypatch)
    assert template_service.get_templates_folder(db_session) == DEFAULT_TEMPLATES_FOLDER


def test_get_templates_folder_invalid_stored_falls_back(db_session, tmp_path, monkeypatch):
    _vault(tmp_path, monkeypatch)
    ConfigRepository(db_session).set(TEMPLATES_FOLDER_CONFIG_KEY, "../escape")
    db_session.commit()
    assert template_service.get_templates_folder(db_session) == DEFAULT_TEMPLATES_FOLDER


def test_set_templates_folder_saves(db_session, tmp_path, monkeypatch):
    _vault(tmp_path, monkeypatch)
    result = template_service.set_templates_folder(db_session, "Plantillas")
    assert result["action"] == "saved"
    assert result["folder"] == "Plantillas"
    assert ConfigRepository(db_session).get(TEMPLATES_FOLDER_CONFIG_KEY) == "Plantillas"


def test_set_templates_folder_unchanged(db_session, tmp_path, monkeypatch):
    _vault(tmp_path, monkeypatch)
    result = template_service.set_templates_folder(db_session, DEFAULT_TEMPLATES_FOLDER)
    assert result["action"] == "unchanged"


def test_set_templates_folder_empty_resets_to_default(db_session, tmp_path, monkeypatch):
    _vault(tmp_path, monkeypatch)
    ConfigRepository(db_session).set(TEMPLATES_FOLDER_CONFIG_KEY, "Custom")
    db_session.commit()
    result = template_service.set_templates_folder(db_session, "  ")
    assert result["folder"] == DEFAULT_TEMPLATES_FOLDER


def test_set_templates_folder_validation_matrix(db_session, tmp_path, monkeypatch):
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
        "~home",
        "a" * 256,
    ):
        with pytest.raises(template_service.TemplatesValidationError):
            template_service.set_templates_folder(db_session, bad)


# ─── GET /vault/templates ────────────────────────────────────────────────────


def test_list_templates_empty_when_folder_missing(client, db_session, tmp_path, monkeypatch):
    _vault(tmp_path, monkeypatch)
    resp = client.get("/vault/templates")
    assert resp.status_code == 200
    assert resp.json() == {"folder": DEFAULT_TEMPLATES_FOLDER, "templates": []}


def test_list_templates_empty_when_no_vault(client, db_session, monkeypatch):
    monkeypatch.setattr(settings, "obsidian_vault_path", "")
    resp = client.get("/vault/templates")
    assert resp.status_code == 200
    assert resp.json()["templates"] == []


def test_list_templates_returns_markdown_files(client, db_session, tmp_path, monkeypatch):
    vault = _vault(tmp_path, monkeypatch)
    _write(vault, f"{DEFAULT_TEMPLATES_FOLDER}/daily.md", "# {{date}}\nBody")
    _write(vault, f"{DEFAULT_TEMPLATES_FOLDER}/meeting.md", "# Meeting {{title}}")
    _write(vault, f"{DEFAULT_TEMPLATES_FOLDER}/notes.txt", "not markdown")
    _write(vault, f"{DEFAULT_TEMPLATES_FOLDER}/.hidden.md", "hidden")
    _write(vault, f"{DEFAULT_TEMPLATES_FOLDER}/sub/nested.md", "nested — not listed")

    resp = client.get("/vault/templates")
    assert resp.status_code == 200
    data = resp.json()
    assert data["folder"] == DEFAULT_TEMPLATES_FOLDER
    by_name = {t["name"]: t["content"] for t in data["templates"]}
    assert by_name == {
        "daily": "# {{date}}\nBody",
        "meeting": "# Meeting {{title}}",
    }


def test_list_templates_sorted_by_filename(client, db_session, tmp_path, monkeypatch):
    vault = _vault(tmp_path, monkeypatch)
    _write(vault, f"{DEFAULT_TEMPLATES_FOLDER}/b.md", "b")
    _write(vault, f"{DEFAULT_TEMPLATES_FOLDER}/a.md", "a")
    resp = client.get("/vault/templates")
    assert [t["name"] for t in resp.json()["templates"]] == ["a", "b"]


def test_list_templates_skips_symlink_escape(client, db_session, tmp_path, monkeypatch):
    vault = _vault(tmp_path, monkeypatch)
    outside = str(tmp_path / "outside.md")
    with open(outside, "w", encoding="utf-8") as f:
        f.write("outside the vault")
    folder_dir = _write(vault, f"{DEFAULT_TEMPLATES_FOLDER}/real.md", "real")
    os.symlink(outside, os.path.join(os.path.dirname(folder_dir), "escape.md"))

    resp = client.get("/vault/templates")
    assert resp.status_code == 200
    assert [t["name"] for t in resp.json()["templates"]] == ["real"]


def test_list_templates_uses_configured_folder(client, db_session, tmp_path, monkeypatch):
    vault = _vault(tmp_path, monkeypatch)
    _write(vault, "Plantillas/x.md", "custom folder")
    _write(vault, f"{DEFAULT_TEMPLATES_FOLDER}/y.md", "default folder")
    ConfigRepository(db_session).set(TEMPLATES_FOLDER_CONFIG_KEY, "Plantillas")
    db_session.commit()

    resp = client.get("/vault/templates")
    assert resp.status_code == 200
    data = resp.json()
    assert data["folder"] == "Plantillas"
    assert [t["name"] for t in data["templates"]] == ["x"]


# ─── POST /config plumbing ───────────────────────────────────────────────────


def test_config_endpoint_roundtrip(client, db_session, tmp_path, monkeypatch):
    _vault(tmp_path, monkeypatch)
    resp = client.post("/config/", json={"vault_templates_folder": "Plantillas"})
    assert resp.status_code == 200
    assert resp.json()["vault_templates_folder"]["action"] == "saved"

    resp = client.get("/config/")
    assert resp.status_code == 200
    assert resp.json()["vault_templates_folder"] == "Plantillas"
    assert "vault_templates_folder" in resp.json()["configured_keys"]


def test_config_endpoint_rejects_invalid_templates_folder(client, tmp_path, monkeypatch):
    _vault(tmp_path, monkeypatch)
    for bad in ("../escape", ".hidden", "/absolute", "bad:name"):
        resp = client.post("/config/", json={"vault_templates_folder": bad})
        assert resp.status_code == 400, f"expected 400 for {bad!r}"


def test_config_endpoint_empty_templates_folder_resets(client, db_session, tmp_path, monkeypatch):
    _vault(tmp_path, monkeypatch)
    ConfigRepository(db_session).set(TEMPLATES_FOLDER_CONFIG_KEY, "Custom")
    db_session.commit()
    resp = client.post("/config/", json={"vault_templates_folder": ""})
    assert resp.status_code == 200
    resp = client.get("/config/")
    assert resp.json()["vault_templates_folder"] == DEFAULT_TEMPLATES_FOLDER


def test_config_keys_lists_templates_folder(client):
    resp = client.get("/config/keys")
    assert resp.status_code == 200
    keys = {k["key"] for k in resp.json()["keys"]}
    assert "vault_templates_folder" in keys
