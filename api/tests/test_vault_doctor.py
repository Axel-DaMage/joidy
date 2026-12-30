"""Tests for the vault doctor check (#2496).

``run_vault_doctor`` validates the configured vault against the format spec
(``docs/vault-format.md``): managed-folder resolution, orphan
``joidy_managed``/``joidy_generated`` markers and managed sections, and the
watcher-importable file count under watcher rules (dot-dirs, symlinks,
size cap, generated exclusion). The autouse ``_isolated_vault`` fixture
points ``settings.obsidian_vault_path`` at a per-test tmp dir.
"""

import os
from pathlib import Path

import pytest
from config import settings
from fastapi.testclient import TestClient
from repositories import ConfigRepository
from services.inbox_service import DEFAULT_INBOX_FOLDER, INBOX_FOLDER_CONFIG_KEY
from services.vault_doctor import run_vault_doctor
from sqlalchemy.orm import Session


def _vault_root() -> Path:
    return Path(settings.obsidian_vault_path)


def _write_md(rel: str, content: str) -> Path:
    path = _vault_root() / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


GENERATED_NOTE = """---
joidy_generated: true
date: 2026-01-01
---

# Daily Journal — January 01, 2026

<!-- joidy:begin id=plan -->
## Plan
<!-- joidy:end -->
"""

MANAGED_GOAL = """---
goal_id: 1
joidy_managed: true
title: Read
---

# Read
"""


def test_doctor_no_vault(db_session: Session, monkeypatch):
    monkeypatch.setattr("config.settings.obsidian_vault_path", "/nonexistent-vault-dir")
    report = run_vault_doctor(db_session)
    assert report["status"] == "no_vault"
    assert report["files"]["markdown_total"] == 0
    # Folder resolution still reports the effective names without a vault.
    names = {f["name"] for f in report["folders"]}
    assert names == {"inbox", "objectives", "daily", "skills"}
    assert all(f["exists"] is False for f in report["folders"])


def test_doctor_clean_vault_ok(db_session: Session):
    _write_md("notes/hello.md", "# Hello\n")
    _write_md("Diario/2026-01-01.md", GENERATED_NOTE)
    _write_md("Objetivos/1_read.md", MANAGED_GOAL)
    report = run_vault_doctor(db_session)
    assert report["status"] == "ok"
    assert report["issues"] == []
    assert report["files"]["markdown_total"] == 3
    # The generated daily note is watched but never imported.
    assert report["files"]["watcher_importable"] == 2
    assert report["files"]["skipped_generated"] == 1
    assert report["files"]["managed"] == 1
    inbox = next(f for f in report["folders"] if f["name"] == "inbox")
    assert inbox["resolved"] == DEFAULT_INBOX_FOLDER


def test_doctor_hidden_dirs_skipped(db_session: Session):
    _write_md("note.md", "# N\n")
    _write_md(".obsidian/plugins/x/README.md", "# Plugin\n")
    _write_md(".trash/deleted.md", "# Gone\n")
    report = run_vault_doctor(db_session)
    assert report["status"] == "ok"
    assert report["files"]["markdown_total"] == 3
    assert report["files"]["skipped_hidden"] == 2
    assert report["files"]["watcher_importable"] == 1


def test_doctor_symlink_not_importable(db_session: Session):
    _write_md("real.md", "# Real\n")
    target = _vault_root() / "real.md"
    link = _vault_root() / "link.md"
    try:
        os.symlink(target, link)
    except OSError:
        pytest.skip("symlinks unavailable")
    report = run_vault_doctor(db_session)
    assert report["files"]["skipped_symlink"] == 1
    assert report["files"]["watcher_importable"] == 1


def test_doctor_unmarked_sections_flagged(db_session: Session):
    _write_md(
        "stray.md",
        "# Stray\n\n<!-- joidy:begin id=plan -->\ncontent\n<!-- joidy:end -->\n",
    )
    report = run_vault_doctor(db_session)
    assert report["status"] == "warn"
    codes = [i["code"] for i in report["issues"]]
    assert "unmarked_managed_sections" in codes


def test_doctor_unbalanced_sections_flagged(db_session: Session):
    _write_md(
        "Diario/2026-01-02.md",
        "---\njoidy_generated: true\n---\n\n# D\n\n<!-- joidy:begin id=plan -->\nx\n",
    )
    report = run_vault_doctor(db_session)
    assert report["status"] == "warn"
    issue = next(i for i in report["issues"] if i["code"] == "unbalanced_managed_sections")
    assert issue["path"] == "Diario/2026-01-02.md"


def test_doctor_generated_without_sections_flagged(db_session: Session):
    _write_md("Diario/plain.md", "---\njoidy_generated: true\n---\n\n# No sections\n")
    report = run_vault_doctor(db_session)
    assert any(i["code"] == "generated_without_sections" for i in report["issues"])


def test_doctor_marker_outside_managed_folders_flagged(db_session: Session):
    _write_md("random/goal.md", MANAGED_GOAL)
    report = run_vault_doctor(db_session)
    assert report["status"] == "warn"
    issue = next(i for i in report["issues"] if i["code"] == "marker_outside_managed_folder")
    assert issue["path"] == "random/goal.md"


def test_doctor_invalid_folder_setting_falls_back(db_session: Session, monkeypatch):
    monkeypatch.setattr("config.settings.vault_objectives_folder", "../escape")
    report = run_vault_doctor(db_session)
    assert report["status"] == "warn"
    objectives = next(f for f in report["folders"] if f["name"] == "objectives")
    assert objectives["valid"] is False
    assert objectives["resolved"] == "Objetivos"
    assert any(i["code"] == "invalid_folder_setting" for i in report["issues"])


def test_doctor_invalid_inbox_setting_falls_back(db_session: Session):
    ConfigRepository(db_session).set(INBOX_FOLDER_CONFIG_KEY, ".hidden")
    db_session.commit()
    report = run_vault_doctor(db_session)
    inbox = next(f for f in report["folders"] if f["name"] == "inbox")
    assert inbox["valid"] is False
    assert inbox["resolved"] == DEFAULT_INBOX_FOLDER
    assert any(i["code"] == "invalid_folder_setting" for i in report["issues"])


def test_doctor_duplicate_managed_folders_flagged(db_session: Session, monkeypatch):
    monkeypatch.setattr("config.settings.vault_objectives_folder", "Diario")
    report = run_vault_doctor(db_session)
    assert report["status"] == "warn"
    assert any(i["code"] == "duplicate_managed_folder" for i in report["issues"])


def test_doctor_oversized_file_not_importable(db_session: Session):
    big = _vault_root() / "big.md"
    big.write_bytes(b"x" * (5 * 1024 * 1024 + 1))
    report = run_vault_doctor(db_session)
    assert report["files"]["skipped_oversized"] == 1
    assert report["files"]["watcher_importable"] == 0


def test_doctor_endpoint_ok(client: TestClient):
    _write_md("note.md", "# N\n")
    resp = client.get("/vault/doctor")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"
    assert data["files"]["watcher_importable"] == 1


def test_doctor_endpoint_no_vault(client: TestClient, monkeypatch):
    monkeypatch.setattr("config.settings.obsidian_vault_path", "/nonexistent-vault-dir")
    resp = client.get("/vault/doctor")
    assert resp.status_code == 200
    assert resp.json()["status"] == "no_vault"
