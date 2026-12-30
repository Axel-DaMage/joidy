"""Tests for zero-config vault provisioning (#2491).

Covers: missing-dir materialization, seeding the managed folder skeleton +
README.md + .gitignore + starter daily note on an empty vault, the existing-
vault no-op rule (a dir holding ANY entry is a user vault — never touched),
idempotent re-runs, configured folder names, and the /vault/provision
endpoint.
"""

from pathlib import Path

import pytest
from config import settings
from repositories import ConfigRepository
from services import vault_provision
from services.inbox_service import INBOX_FOLDER_CONFIG_KEY
from services.joidy_vault_writer import daily_note_date_patterns
from services.timezone_utils import get_logical_today
from services.vault_provision import provision_vault


def _daily_filename_pattern() -> str:
    filename_pattern, _title = daily_note_date_patterns()
    return filename_pattern


def _vault(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    vault = tmp_path / "vault"
    vault.mkdir()
    monkeypatch.setattr(settings, "obsidian_vault_path", str(vault))
    return vault


def test_provisions_missing_vault_root(db_session, tmp_path, monkeypatch):
    """A configured vault path that does not exist is created and seeded."""
    vault = tmp_path / "fresh-vault"
    monkeypatch.setattr(settings, "obsidian_vault_path", str(vault))

    result = provision_vault(db_session)

    assert result["status"] == "provisioned"
    assert result["provisioned"] is True
    assert vault.is_dir()
    assert (vault / "0 - Inbox").is_dir()
    assert (vault / "Objetivos").is_dir()
    assert (vault / "Diario").is_dir()
    assert (vault / "Habilidades").is_dir()
    assert (vault / "README.md").is_file()
    assert (vault / ".gitignore").is_file()


def test_provisions_empty_vault_dir(db_session, tmp_path, monkeypatch):
    vault = _vault(tmp_path, monkeypatch)

    result = provision_vault(db_session)

    assert result["status"] == "provisioned"
    assert result["vault"] == str(vault)
    assert "Objetivos" in result["seeded"]
    assert "README.md" in result["seeded"]
    assert ".gitignore" in result["seeded"]


def test_seeded_readme_is_marked_generated(db_session, tmp_path, monkeypatch):
    """The README carries joidy_generated so the vault watcher never imports
    it as a user note (#1821 semantics)."""
    vault = _vault(tmp_path, monkeypatch)

    provision_vault(db_session)

    readme = (vault / "README.md").read_text(encoding="utf-8")
    assert "joidy_generated: true" in readme
    gitignore = (vault / ".gitignore").read_text(encoding="utf-8")
    assert ".DS_Store" in gitignore
    assert ".trash/" in gitignore


def test_seeds_starter_daily_note(db_session, tmp_path, monkeypatch):
    vault = _vault(tmp_path, monkeypatch)

    provision_vault(db_session)

    # The starter note uses the same writer as the scheduled daily write —
    # cutoff-aware logical day + configured date-format preset.
    daily = vault / "Diario" / f"{get_logical_today().strftime(_daily_filename_pattern())}.md"
    assert daily.is_file()
    assert "joidy_generated: true" in daily.read_text(encoding="utf-8")


def test_existing_vault_is_never_touched(db_session, tmp_path, monkeypatch):
    """A vault with ANY entry is a user vault — no README, no .gitignore, and
    the managed skeleton is NOT force-created into it."""
    vault = _vault(tmp_path, monkeypatch)
    (vault / "my-note.md").write_text("contenido del usuario", encoding="utf-8")

    result = provision_vault(db_session)

    assert result["status"] == "existing"
    assert result["provisioned"] is False
    assert (vault / "my-note.md").read_text(encoding="utf-8") == "contenido del usuario"
    assert not (vault / "README.md").exists()
    assert not (vault / ".gitignore").exists()
    assert not (vault / "Objetivos").exists()


def test_vault_with_only_hidden_entry_is_existing(db_session, tmp_path, monkeypatch):
    """Hidden entries (e.g. .obsidian/) count — an Obsidian-created vault
    skeleton is still a user vault."""
    vault = _vault(tmp_path, monkeypatch)
    (vault / ".obsidian").mkdir()

    result = provision_vault(db_session)

    assert result["status"] == "existing"
    assert not (vault / "README.md").exists()


def test_second_run_is_a_noop(db_session, tmp_path, monkeypatch):
    vault = _vault(tmp_path, monkeypatch)

    first = provision_vault(db_session)
    assert first["status"] == "provisioned"
    readme_before = (vault / "README.md").read_text(encoding="utf-8")

    second = provision_vault(db_session)
    assert second["status"] == "existing"
    assert second["provisioned"] is False
    assert (vault / "README.md").read_text(encoding="utf-8") == readme_before


def test_respects_configured_folder_names(db_session, tmp_path, monkeypatch):
    vault = _vault(tmp_path, monkeypatch)
    ConfigRepository(db_session).set(INBOX_FOLDER_CONFIG_KEY, "Bandeja")
    monkeypatch.setattr(settings, "vault_objectives_folder", "Metas")
    monkeypatch.setattr(settings, "daily_notes_folder", "Journal")
    monkeypatch.setattr(settings, "vault_skills_folder", "Skills")

    result = provision_vault(db_session)

    assert result["status"] == "provisioned"
    assert (vault / "Bandeja").is_dir()
    assert (vault / "Metas").is_dir()
    assert (vault / "Journal").is_dir()
    assert (vault / "Skills").is_dir()
    assert not (vault / "Objetivos").exists()
    # The README documents the effective folder names, not hard-coded ones.
    readme = (vault / "README.md").read_text(encoding="utf-8")
    assert "Bandeja/" in readme
    assert "Metas/" in readme


def test_no_vault_configured(db_session, monkeypatch):
    monkeypatch.setattr(settings, "obsidian_vault_path", "")
    result = provision_vault(db_session)
    assert result["status"] == "no_vault"
    assert result["provisioned"] is False


def test_vault_path_that_is_a_file(db_session, tmp_path, monkeypatch):
    f = tmp_path / "vault"
    f.write_text("not a dir", encoding="utf-8")
    monkeypatch.setattr(settings, "obsidian_vault_path", str(f))

    result = provision_vault(db_session)
    assert result["status"] == "not_a_directory"
    assert result["provisioned"] is False


# ── POST /vault/provision ──────────────────────────────────────────────────


def test_provision_endpoint_provisions_empty_vault(client, tmp_path, monkeypatch):
    vault = _vault(tmp_path, monkeypatch)
    resp = client.post("/vault/provision")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "provisioned"
    assert (vault / "README.md").is_file()


def test_provision_endpoint_reports_existing(client, tmp_path, monkeypatch):
    vault = _vault(tmp_path, monkeypatch)
    (vault / "user.md").write_text("x", encoding="utf-8")
    resp = client.post("/vault/provision")
    assert resp.status_code == 200
    assert resp.json()["status"] == "existing"


def test_provision_endpoint_failure_returns_503(client, monkeypatch):
    def _boom(_db):
        raise OSError("vault is read-only")

    monkeypatch.setattr("routers.vault.provision_vault", _boom)
    resp = client.post("/vault/provision")
    assert resp.status_code == 503
    assert resp.json()["detail"] == "Vault not ready"


def test_module_import_is_exposed():
    """services.vault_provision is importable standalone (lifespan/setup path)."""
    assert callable(vault_provision.provision_vault)
