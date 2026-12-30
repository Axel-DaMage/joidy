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
    assert "--zip" in help_text


def test_import_group_help(invoke):
    result = invoke("import", "--help")
    assert result.exit_code == 0
    assert "notion" in plain(result)


# ── --zip upload (#2527) ─────────────────────────────────────────────────


def _make_zip(tmp_path, name: str = "export.zip"):
    import io
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("Export-x/Page.md", "# Page\n")
    p = tmp_path / name
    p.write_bytes(buf.getvalue())
    return p


def test_import_notion_zip_uploads_multipart(invoke, api, tmp_path):
    zip_path = _make_zip(tmp_path)
    api.respond["fn"] = lambda req: httpx.Response(200, json=REPORT)
    result = invoke("import", "notion", "--zip", str(zip_path), "--json")
    assert result.exit_code == 0, combined(result)
    request = api.records[-1]
    assert request.method == "POST"
    assert request.url.path == "/vault/import/notion/upload"
    assert request.headers["content-type"].startswith("multipart/form-data")
    body = request.content
    assert b'filename="export.zip"' in body
    assert b"Export-x/Page.md" in body  # the zip bytes are streamed
    assert b'target_folder"\r\n\r\nNotion' in body
    assert output_json(result) == REPORT


def test_import_notion_zip_folder_and_dry_run(invoke, api, tmp_path):
    zip_path = _make_zip(tmp_path)
    api.respond["fn"] = lambda req: httpx.Response(200, json=REPORT)
    result = invoke("import", "notion", "--zip", str(zip_path), "--folder", "Imports", "--dry-run", "--json")
    assert result.exit_code == 0, combined(result)
    body = api.records[-1].content
    assert b'target_folder"\r\n\r\nImports' in body
    assert b'dry_run"\r\n\r\ntrue' in body


def test_import_notion_requires_path_or_zip(invoke, api, tmp_path):
    result = invoke("import", "notion", "--json")
    assert result.exit_code != 0
    zip_path = _make_zip(tmp_path)
    result = invoke("import", "notion", "staging/export", "--zip", str(zip_path), "--json")
    assert result.exit_code != 0
    assert api.records == []  # rejected before any request


def test_import_notion_zip_missing_file(invoke):
    result = invoke("import", "notion", "--zip", "/does/not/exist.zip", "--json")
    assert result.exit_code != 0
