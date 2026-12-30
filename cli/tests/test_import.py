# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
"""CLI coverage for ``joidy import notion`` (#2493, CLI parity #1825)."""

from __future__ import annotations

import httpx

from tests.conftest import combined, last_body, output_json, plain

REPORT = {
    "export_path": "/vault/staging/notion-export",
    "target_folder": "Notion",
    "dry_run": False,
    "created": ["Notion/A.md"],
    "updated": [],
    "skipped": [],
    "failed": [],
    "warnings": [],
}


def test_import_notion(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(200, json=REPORT)
    result = invoke("import", "notion", "staging/notion-export", "--json")
    assert result.exit_code == 0, combined(result)
    request = api.records[-1]
    assert request.method == "POST"
    assert request.url.path == "/vault/import/notion"
    assert last_body(api) == {
        "export_path": "staging/notion-export",
        "target_folder": "Notion",
        "dry_run": False,
    }
    assert output_json(result) == REPORT


def test_import_notion_folder_and_dry_run(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(200, json={**REPORT, "dry_run": True})
    result = invoke(
        "import",
        "notion",
        "/vault/staging/export",
        "--folder",
        "Imports/Notion",
        "--dry-run",
        "--json",
    )
    assert result.exit_code == 0, combined(result)
    assert last_body(api) == {
        "export_path": "/vault/staging/export",
        "target_folder": "Imports/Notion",
        "dry_run": True,
    }
    assert output_json(result)["dry_run"] is True


def test_import_notion_api_error_surfaces(invoke, api):
    api.respond["fn"] = lambda req: httpx.Response(400, json={"detail": "export_path must be an existing directory"})
    result = invoke("import", "notion", "../escape", "--json")
    assert result.exit_code != 0
    assert api.records[-1].url.path == "/vault/import/notion"


def test_import_notion_help(invoke):
    result = invoke("import", "notion", "--help")
    assert result.exit_code == 0
    help_text = plain(result)
    assert "--folder" in help_text
    assert "--dry-run" in help_text


def test_import_group_help(invoke):
    result = invoke("import", "--help")
    assert result.exit_code == 0
    assert "notion" in plain(result)
