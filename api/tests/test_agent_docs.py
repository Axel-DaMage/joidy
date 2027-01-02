# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the agent docs corpus endpoints (#2550, epic #2548)."""

import pytest
from fastapi import HTTPException
from routers import agent_docs


def test_docs_index_lists_bundle(client):
    resp = client.get("/agent/docs")
    assert resp.status_code == 200
    body = resp.json()
    assert body["format"] == 1
    ids = {e["id"] for e in body["entries"]}
    # Skill packs + repo docs + AGENTS.md all ship in the bundle.
    assert "skills/obsidian-vault" in ids
    assert "skills/joidy-domain" in ids
    assert "skills/joidy-product" in ids
    assert "skills/mobile-setup" in ids
    assert "docs/vault-format" in ids
    assert "adr/0001-sveltekit-for-frontend" in ids
    assert "AGENTS" in ids
    assert body["count"] == len(body["entries"])


def test_docs_index_kind_filter(client):
    resp = client.get("/agent/docs", params={"kind": "skill"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["count"] == 4
    assert all(e["kind"] == "skill" for e in body["entries"])


def test_skills_index(client):
    resp = client.get("/agent/skills")
    assert resp.status_code == 200
    names = {e["id"] for e in resp.json()["entries"]}
    assert names == {
        "skills/obsidian-vault",
        "skills/joidy-domain",
        "skills/joidy-product",
        "skills/mobile-setup",
    }


def test_fetch_doc_json(client):
    resp = client.get("/agent/docs/skills/obsidian-vault")
    assert resp.status_code == 200
    body = resp.json()
    assert body["id"] == "skills/obsidian-vault"
    assert body["kind"] == "skill"
    assert body["source"] == "ai-service/skills/packs/obsidian-vault.md"
    assert "Joidy vault" in body["content"]


def test_fetch_doc_raw(client):
    resp = client.get("/agent/docs/docs/vault-format", params={"format": "raw"})
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/markdown")
    assert "Vault Format" in resp.text


def test_fetch_doc_md_suffix_accepted(client):
    resp = client.get("/agent/docs/skills/joidy-domain.md")
    assert resp.status_code == 200
    assert resp.json()["id"] == "skills/joidy-domain"


def test_fetch_unknown_doc_404(client):
    resp = client.get("/agent/docs/skills/does-not-exist")
    assert resp.status_code == 404


def test_traversal_cannot_leave_bundle(client):
    # Ids outside the manifest are refused before touching the filesystem.
    for doc_id in ("../main.py", "..%2F..%2Fmain.py", "/etc/passwd", "docs/../../main.py"):
        resp = client.get(f"/agent/docs/{doc_id}")
        assert resp.status_code in (404, 422), doc_id


def test_corrupt_manifest_entry_still_confined(client):
    # Even a hand-edited manifest cannot escape BUNDLE_ROOT.
    for rel in ("../../../secret.md", "/etc/passwd", "docs/x.py"):
        with pytest.raises(HTTPException) as exc_info:
            agent_docs._resolve_bundle_file({"id": "evil", "kind": "doc", "path": rel})
        assert exc_info.value.status_code == 404, rel


def test_docs_require_auth(client_no_auth):
    resp = client_no_auth.get("/agent/docs")
    assert resp.status_code == 401
