# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for POST /vault/import/notion and services.notion_import (#2493)."""

import os

import pytest
from config import settings
from services import notion_import

ID1 = "0123456789abcdef0123456789abcdef"
ID2 = "fedcba9876543210fedcba9876543210"
ID3 = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
ID4 = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"


def _make_export(root: str) -> str:
    """Build a minimal Notion "Markdown & CSV" export tree under ``root``."""
    export = os.path.join(root, "notion-export")
    os.makedirs(os.path.join(export, f"Tasks {ID3}"), exist_ok=True)
    with open(os.path.join(export, f"My Page {ID1}.md"), "w", encoding="utf-8") as f:
        f.write(
            "# My Page\n\n"
            f"See [Other](Other%20Page%20{ID2}.md) and [ext](https://example.com) and [anchor](#sec).\n\n"
            "<aside>\n💡 Remember this\n</aside>\n\n"
            '<unknown url="https://embed.example.com/x" alt="embed"/>\n'
        )
    with open(os.path.join(export, f"Other Page {ID2}.md"), "w", encoding="utf-8") as f:
        f.write("# Other\n\n[Broken](Missing%20Page.md)\n")
    with open(os.path.join(export, f"Tasks {ID3}.csv"), "w", encoding="utf-8") as f:
        f.write("Name,Status\nRow One,Done\n")
    with open(os.path.join(export, f"Tasks {ID3}", f"Row One {ID4}.md"), "w", encoding="utf-8") as f:
        f.write("# Row One\n\nStatus: Done\n")
    with open(os.path.join(export, "image.png"), "wb") as f:
        f.write(b"\x89PNG fake image bytes")
    return export


@pytest.fixture
def vault(tmp_path, monkeypatch):
    v = tmp_path / "vault"
    v.mkdir()
    monkeypatch.setattr(settings, "obsidian_vault_path", str(v))
    return v


def _post(client, **kwargs):
    return client.post("/vault/import/notion", json=kwargs)


def test_import_notion_requires_auth(client_no_auth):
    resp = client_no_auth.post("/vault/import/notion", json={"export_path": "x"})
    assert resp.status_code == 401


def test_import_notion_rejects_escape(client, vault):
    for bad in ("../outside", "/etc", "Notion/../../outside", "/"):
        resp = _post(client, export_path=bad)
        assert resp.status_code == 400, bad


def test_import_notion_missing_dir(client, vault):
    resp = _post(client, export_path="does-not-exist")
    assert resp.status_code == 400


def test_import_notion_rejects_file(client, vault):
    (vault / "afile.md").write_text("# x\n", encoding="utf-8")
    resp = _post(client, export_path="afile.md")
    assert resp.status_code == 400


def test_import_notion_target_inside_export_rejected(client, vault):
    _make_export(str(vault))
    resp = _post(client, export_path="notion-export", target_folder="notion-export/Notion")
    assert resp.status_code == 400


def test_import_notion_basic(client, vault):
    _make_export(str(vault))
    resp = _post(client, export_path="notion-export")
    assert resp.status_code == 200, resp.text
    report = resp.json()
    assert set(report["created"]) == {
        "Notion/My Page.md",
        "Notion/Other Page.md",
        "Notion/Tasks/Row One.md",
        "Notion/Tasks/Tasks — index.md",
        "Notion/image.png",
    }
    assert report["failed"] == []
    # Broken link surfaces as a warning; external + anchor links pass through.
    assert any("Missing" in w for w in report["warnings"])

    page = (vault / "Notion" / "My Page.md").read_text(encoding="utf-8")
    assert "(Notion/Other%20Page.md)" in page
    assert "(https://example.com)" in page
    assert "(#sec)" in page
    assert "> [!note]" in page and "💡 Remember this" in page
    assert "> [!warning] Unsupported Notion embed: https://embed.example.com/x" in page
    assert "<unknown" not in page and "<aside" not in page

    other = (vault / "Notion" / "Other Page.md").read_text(encoding="utf-8")
    assert "(Missing%20Page.md)" in other  # unresolved target kept verbatim

    index = (vault / "Notion" / "Tasks" / "Tasks — index.md").read_text(encoding="utf-8")
    assert notion_import.INDEX_MARKER in index
    assert "| Name | Status |" in index
    assert "| Row One | Done |" in index

    assert (vault / "Notion" / "image.png").read_bytes() == b"\x89PNG fake image bytes"
    assert (vault / "Notion" / "Tasks" / "Row One.md").read_text(encoding="utf-8").startswith("# Row One")


def test_import_notion_vault_relative_and_absolute_paths(client, vault):
    export = _make_export(str(vault))
    resp = _post(client, export_path="notion-export", target_folder="A")
    assert resp.status_code == 200
    resp = _post(client, export_path=export, target_folder="B")
    assert resp.status_code == 200
    assert (vault / "A" / "My Page.md").exists()
    assert (vault / "B" / "My Page.md").exists()


def test_import_notion_dry_run(client, vault):
    _make_export(str(vault))
    resp = _post(client, export_path="notion-export", dry_run=True)
    assert resp.status_code == 200
    report = resp.json()
    assert report["dry_run"] is True
    assert len(report["created"]) == 5
    assert not (vault / "Notion").exists()


def test_import_notion_collision_never_overwrites(client, vault):
    _make_export(str(vault))
    target = vault / "Notion" / "My Page.md"
    target.parent.mkdir(parents=True)
    target.write_text("user content", encoding="utf-8")

    resp = _post(client, export_path="notion-export")
    assert resp.status_code == 200
    report = resp.json()
    assert "Notion/My Page.md" in report["skipped"]
    assert target.read_text(encoding="utf-8") == "user content"
    assert any("not overwriting" in w for w in report["warnings"])


def test_import_notion_identical_content_skipped(client, vault):
    _make_export(str(vault))
    assert _post(client, export_path="notion-export").status_code == 200
    resp = _post(client, export_path="notion-export")
    report = resp.json()
    assert report["created"] == []
    assert "Notion/My Page.md" in report["skipped"]


def test_import_notion_regenerates_index_on_csv_change(client, vault):
    export = _make_export(str(vault))
    assert _post(client, export_path="notion-export").status_code == 200
    with open(os.path.join(export, f"Tasks {ID3}.csv"), "w", encoding="utf-8") as f:
        f.write("Name,Status\nRow One,Wip\nRow Two,Todo\n")
    report = _post(client, export_path="notion-export").json()
    assert "Notion/Tasks/Tasks — index.md" in report["updated"]
    index = (vault / "Notion" / "Tasks" / "Tasks — index.md").read_text(encoding="utf-8")
    assert "| Row Two | Todo |" in index


def test_import_notion_all_csv_preferred(client, vault):
    export = os.path.join(str(vault), "export")
    os.makedirs(export)
    with open(os.path.join(export, f"Tasks {ID3}.csv"), "w", encoding="utf-8") as f:
        f.write("Name\nOnlyBase\n")
    with open(os.path.join(export, f"Tasks {ID3}_all.csv"), "w", encoding="utf-8") as f:
        f.write("Name\nAllRows\n")
    report = _post(client, export_path="export").json()
    assert report["created"] == ["Notion/Tasks/Tasks — index.md"]
    index = (vault / "Notion" / "Tasks" / "Tasks — index.md").read_text(encoding="utf-8")
    assert "AllRows" in index and "OnlyBase" not in index


def test_import_notion_non_utf8_failed(client, vault):
    export = os.path.join(str(vault), "export")
    os.makedirs(export)
    with open(os.path.join(export, f"Bad {ID1}.md"), "wb") as f:
        f.write(b"\xff\xfe not utf8")
    report = _post(client, export_path="export").json()
    assert report["failed"] == ["Notion/Bad.md"]


def test_import_notion_missing_link_warns(client, vault):
    export = os.path.join(str(vault), "export")
    os.makedirs(export)
    with open(os.path.join(export, f"A {ID1}.md"), "w", encoding="utf-8") as f:
        f.write("# A\n\n[Gone](Nowhere%20Here.md)\n")
    report = _post(client, export_path="export").json()
    assert report["created"] == ["Notion/A.md"]
    assert any("link target not found" in w for w in report["warnings"])


def test_import_notion_unparseable_csv_skipped(client, vault):
    export = os.path.join(str(vault), "export")
    os.makedirs(export)
    with open(os.path.join(export, f"Empty {ID3}.csv"), "wb") as f:
        f.write(b"\xff\xfe binary csv")
    report = _post(client, export_path="export").json()
    assert report["skipped"] == ["Notion/Empty/Empty — index.md"]
    assert any("could not be parsed" in w for w in report["warnings"])


# ── Unit-level coverage of the pure helpers ──────────────────────────────


def test_normalize_name_strips_page_id_and_decodes():
    assert notion_import.normalize_name(f"My%20Page {ID1}") == "My Page"
    assert notion_import.normalize_name("Plain") == "Plain"
    assert notion_import.normalize_name(f"{ID1}") == ""


def test_convert_helpers_are_idempotent():
    content = "<aside>\nhi\n</aside>\n"
    once = notion_import.convert_callouts(content)
    assert once.startswith("> [!note]\n> hi")
    assert notion_import.convert_callouts(once) == once


def test_rewrite_links_skips_external_and_anchors():
    warnings: list[str] = []
    out = notion_import.rewrite_links("[x](https://a.b) [y](mailto:a@b.c) [z](#frag)", "p.md", {}, warnings)
    assert "[x](https://a.b)" in out and "[y](mailto:a@b.c)" in out and "[z](#frag)" in out
    assert warnings == []
