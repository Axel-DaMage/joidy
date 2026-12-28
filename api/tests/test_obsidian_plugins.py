# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Tests for the Obsidian Plugin Bridge API endpoints (#767)."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import routers.integrations.obsidian_plugins as plugins_router
from fastapi.testclient import TestClient
from models.plugin_config import ObsidianPluginConfig


def _sync_payload(plugins: list[dict], *, prune: bool = True) -> dict:
    return {"plugins": plugins, "prune": prune}


def test_list_plugins_empty(client: TestClient):
    resp = client.get("/integrations/obsidian/plugins")
    assert resp.status_code == 200
    assert resp.json() == {"plugins": [], "count": 0}


def test_internal_sync_requires_internal_token(client: TestClient):
    resp = client.post(
        "/integrations/obsidian/plugins/internal/sync",
        json=_sync_payload([]),
    )
    assert resp.status_code == 403


def test_internal_sync_upserts_and_prunes(client: TestClient, db_session):
    with patch.object(plugins_router, "verify_internal_token", return_value=True):
        resp = client.post(
            "/integrations/obsidian/plugins/internal/sync",
            headers={"Authorization": "Bearer internal-tok"},
            json=_sync_payload(
                [
                    {
                        "plugin_id": "obsidian-git",
                        "plugin_name": "Git",
                        "version": "2.24.0",
                        "description": "Git backup",
                        "author": "Vinzent03",
                        "config_json": {"autoSaveInterval": 5, "syncMethod": "rebase"},
                    },
                    {
                        "plugin_id": "calendar",
                        "plugin_name": "Calendar",
                        "version": "1.5.10",
                        # Missing config_json -> persisted as {} (empty object, not null)
                    },
                ]
            ),
        )
    assert resp.status_code == 200
    assert resp.json() == {"synced": 2, "removed": 0}

    list_resp = client.get("/integrations/obsidian/plugins")
    assert list_resp.status_code == 200
    body = list_resp.json()
    assert body["count"] == 2
    assert [p["plugin_id"] for p in body["plugins"]] == ["calendar", "obsidian-git"]
    assert body["plugins"][0]["config_json"] == {}

    # Upsert existing plugin and prune removed plugin.
    with patch.object(plugins_router, "verify_internal_token", return_value=True):
        resp2 = client.post(
            "/integrations/obsidian/plugins/internal/sync",
            headers={"Authorization": "Bearer internal-tok"},
            json=_sync_payload(
                [
                    {
                        "plugin_id": "obsidian-git",
                        "plugin_name": "Git",
                        "version": "2.25.0",
                        "config_json": {"autoSaveInterval": 10},
                    }
                ],
                prune=True,
            ),
        )
    assert resp2.status_code == 200
    assert resp2.json() == {"synced": 1, "removed": 1}

    rows = db_session.query(ObsidianPluginConfig).all()
    assert len(rows) == 1
    assert rows[0].version == "2.25.0"
    assert rows[0].config_json == {"autoSaveInterval": 10}


def test_internal_sync_deduplicates_duplicate_plugin_ids(client: TestClient, db_session):
    with patch.object(plugins_router, "verify_internal_token", return_value=True):
        resp = client.post(
            "/integrations/obsidian/plugins/internal/sync",
            headers={"Authorization": "Bearer internal-tok"},
            json=_sync_payload(
                [
                    {"plugin_id": "dup-plugin", "plugin_name": "First", "version": "1.0.0", "config_json": {"a": 1}},
                    {"plugin_id": "dup-plugin", "plugin_name": "Second", "version": "2.0.0", "config_json": {"a": 2}},
                ]
            ),
        )
    assert resp.status_code == 200
    assert resp.json() == {"synced": 1, "removed": 0}
    row = db_session.query(ObsidianPluginConfig).filter(ObsidianPluginConfig.plugin_id == "dup-plugin").first()
    assert row is not None
    assert row.version == "2.0.0"
    assert row.config_json == {"a": 2}


def test_get_plugin_and_config(client: TestClient, db_session):
    db_session.add(
        ObsidianPluginConfig(
            plugin_id="obsidian-git",
            plugin_name="Git",
            version="2.24.0",
            config_json={"autoPullInterval": 15, "syncMethod": "merge"},
        )
    )
    db_session.commit()

    r_plugin = client.get("/integrations/obsidian/plugins/obsidian-git")
    assert r_plugin.status_code == 200
    assert r_plugin.json()["plugin_name"] == "Git"
    assert r_plugin.json()["version"] == "2.24.0"

    r_cfg = client.get("/integrations/obsidian/plugins/obsidian-git/config")
    assert r_cfg.status_code == 200
    assert r_cfg.json() == {"autoPullInterval": 15, "syncMethod": "merge"}

    assert client.get("/integrations/obsidian/plugins/nonexistent").status_code == 404
    assert client.get("/integrations/obsidian/plugins/nonexistent/config").status_code == 404


def test_put_plugin_config_writes_db_and_vault(client: TestClient, db_session, tmp_path: Path, monkeypatch):
    plugin_dir = tmp_path / ".obsidian" / "plugins" / "obsidian-git"
    plugin_dir.mkdir(parents=True)
    monkeypatch.setattr(plugins_router.settings, "obsidian_vault_path", str(tmp_path))

    db_session.add(
        ObsidianPluginConfig(
            plugin_id="obsidian-git",
            plugin_name="Git",
            version="2.24.0",
            config_json={},
        )
    )
    db_session.commit()

    new_cfg = {"autoSaveInterval": 5, "syncMethod": "rebase"}
    resp = client.put("/integrations/obsidian/plugins/obsidian-git/config", json=new_cfg)
    assert resp.status_code == 200
    body = resp.json()
    assert body["plugin_id"] == "obsidian-git"
    assert body["config"] == new_cfg
    assert body["written_to_vault"] is True

    # Verify vault data.json written
    written = json.loads((plugin_dir / "data.json").read_text(encoding="utf-8"))
    assert written == new_cfg

    # Verify DB updated
    assert client.get("/integrations/obsidian/plugins/obsidian-git/config").json() == new_cfg


def test_put_plugin_config_resolves_mismatched_folder_name(client: TestClient, db_session, tmp_path: Path, monkeypatch):
    actual_dir = tmp_path / ".obsidian" / "plugins" / "custom-git-folder"
    actual_dir.mkdir(parents=True)
    (actual_dir / "manifest.json").write_text(
        json.dumps({"id": "obsidian-git", "name": "Git", "version": "2.24.0"}),
        encoding="utf-8",
    )
    monkeypatch.setattr(plugins_router.settings, "obsidian_vault_path", str(tmp_path))

    db_session.add(
        ObsidianPluginConfig(
            plugin_id="obsidian-git",
            plugin_name="Git",
            version="2.24.0",
            config_json={},
        )
    )
    db_session.commit()

    resp = client.put("/integrations/obsidian/plugins/obsidian-git/config", json={"autoSaveInterval": 7})
    assert resp.status_code == 200
    assert resp.json()["written_to_vault"] is True
    assert json.loads((actual_dir / "data.json").read_text(encoding="utf-8")) == {"autoSaveInterval": 7}


def test_put_plugin_config_validation_and_404(client: TestClient, db_session):
    db_session.add(
        ObsidianPluginConfig(
            plugin_id="obsidian-git",
            plugin_name="Git",
            version="2.24.0",
            config_json={},
        )
    )
    db_session.commit()

    # Invalid JSON -> 400
    r_bad_json = client.put(
        "/integrations/obsidian/plugins/obsidian-git/config",
        content=b"{not-json",
        headers={"Content-Type": "application/json"},
    )
    assert r_bad_json.status_code == 400

    # Non-object JSON -> 400
    r_list = client.put("/integrations/obsidian/plugins/obsidian-git/config", json=[1, 2, 3])
    assert r_list.status_code == 400

    # Missing plugin -> 404
    r_missing = client.put("/integrations/obsidian/plugins/does-not-exist/config", json={"a": 1})
    assert r_missing.status_code == 404

    # Invalid plugin ID -> 400
    r_invalid_id = client.put("/integrations/obsidian/plugins/..bad/config", json={"a": 1})
    assert r_invalid_id.status_code == 400

    # Compact payload that expands past _MAX_CONFIG_BYTES when pretty-printed -> 400
    compact_over_limit = {f"k{i}": 1 for i in range(90_000)}
    raw_compact = json.dumps(compact_over_limit, separators=(",", ":")).encode("utf-8")
    assert len(raw_compact) < plugins_router._MAX_CONFIG_BYTES
    r_expanded = client.put(
        "/integrations/obsidian/plugins/obsidian-git/config",
        content=raw_compact,
        headers={"Content-Type": "application/json"},
    )
    assert r_expanded.status_code == 400
