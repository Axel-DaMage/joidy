# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Unit tests for scripts/check_agent_skills.py (#2550)."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import check_agent_skills  # noqa: E402


def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _pack(name: str, *, sources: str = "", claims: str = "", body: str = "# body\n") -> str:
    return (
        "---\n"
        f"pack: {name}\n"
        "version: 1\n"
        "release: 9.9.9\n"
        "description: test pack\n"
        f"sources: {sources}\n"
        f"claims: {claims}\n"
        "---\n"
        f"{body}"
    )


class TestCheckAgentSkills(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _seed_min_repo(self) -> None:
        _write(self.root / "AGENTS.md", "# agents\n")
        _write(self.root / "docs" / "guide.md", "# guide\n")
        _write(
            self.root / "ai-service" / "skills" / "packs" / "demo.md",
            _pack("demo", sources="docs/guide.md", claims="DEMO_SETTING"),
        )
        _write(self.root / "api" / "config.py", "DEMO_SETTING = 'x'\n")

    def test_bundle_roundtrip_in_sync(self) -> None:
        self._seed_min_repo()
        check_agent_skills.write_bundle(self.root)
        self.assertEqual(check_agent_skills.check_bundle_in_sync(self.root), [])
        manifest = json.loads((self.root / "api" / "agent_docs" / "manifest.json").read_text())
        ids = {e["id"] for e in manifest["entries"]}
        self.assertEqual(ids, {"AGENTS", "docs/guide", "skills/demo"})
        kinds = {e["id"]: e["kind"] for e in manifest["entries"]}
        self.assertEqual(kinds["skills/demo"], "skill")
        self.assertEqual(kinds["AGENTS"], "root")

    def test_bundle_detects_stale_and_extra(self) -> None:
        self._seed_min_repo()
        check_agent_skills.write_bundle(self.root)
        # Stale: source changed after bundling.
        _write(self.root / "docs" / "guide.md", "# guide v2\n")
        findings = check_agent_skills.check_bundle_in_sync(self.root)
        self.assertTrue(any("differs" in f for f in findings))
        # Extra: file planted in the bundle that no source produces.
        check_agent_skills.write_bundle(self.root)
        _write(self.root / "api" / "agent_docs" / "docs" / "planted.md", "x")
        findings = check_agent_skills.check_bundle_in_sync(self.root)
        self.assertTrue(any("unexpected" in f for f in findings))
        # Missing: bundle file deleted.
        check_agent_skills.write_bundle(self.root)
        (self.root / "api" / "agent_docs" / "docs" / "guide.md").unlink()
        findings = check_agent_skills.check_bundle_in_sync(self.root)
        self.assertTrue(any("missing" in f for f in findings))

    def test_missing_bundle_reports(self) -> None:
        self._seed_min_repo()
        findings = check_agent_skills.check_bundle_in_sync(self.root)
        self.assertTrue(any("bundle missing" in f for f in findings))

    def test_source_refs_must_exist(self) -> None:
        self._seed_min_repo()
        packs, meta = check_agent_skills._parse_packs(self.root)
        self.assertEqual(meta, [])
        findings = check_agent_skills.check_pack_source_refs(self.root, packs)
        self.assertEqual(findings, [])
        _write(
            self.root / "ai-service" / "skills" / "packs" / "demo.md",
            _pack("demo", sources="docs/gone.md"),
        )
        packs, _meta = check_agent_skills._parse_packs(self.root)
        findings = check_agent_skills.check_pack_source_refs(self.root, packs)
        self.assertTrue(any("docs/gone.md" in f for f in findings))

    def test_claims_must_appear_in_code(self) -> None:
        self._seed_min_repo()
        packs, _meta = check_agent_skills._parse_packs(self.root)
        self.assertEqual(check_agent_skills.check_pack_claims(self.root, packs), [])
        _write(
            self.root / "ai-service" / "skills" / "packs" / "demo.md",
            _pack("demo", claims="REMOVED_IDENTIFIER"),
        )
        packs, _meta = check_agent_skills._parse_packs(self.root)
        findings = check_agent_skills.check_pack_claims(self.root, packs)
        self.assertTrue(any("REMOVED_IDENTIFIER" in f for f in findings))

    def test_path_mentions_must_exist(self) -> None:
        self._seed_min_repo()
        _write(
            self.root / "ai-service" / "skills" / "packs" / "demo.md",
            _pack("demo", body="See `api/config.py` and `docs/*.md`.\n"),
        )
        packs, _meta = check_agent_skills._parse_packs(self.root)
        self.assertEqual(check_agent_skills.check_pack_path_mentions(self.root, packs), [])
        _write(
            self.root / "ai-service" / "skills" / "packs" / "demo.md",
            _pack("demo", body="See `api/nonexistent_module.py`.\n"),
        )
        packs, _meta = check_agent_skills._parse_packs(self.root)
        findings = check_agent_skills.check_pack_path_mentions(self.root, packs)
        self.assertTrue(any("nonexistent_module" in f for f in findings))

    def test_bad_frontmatter_reported(self) -> None:
        _write(self.root / "AGENTS.md", "# agents\n")
        _write(
            self.root / "ai-service" / "skills" / "packs" / "broken.md",
            "# no frontmatter\n",
        )
        packs, findings = check_agent_skills._parse_packs(self.root)
        self.assertEqual(packs, [])
        self.assertTrue(any("broken.md" in f for f in findings))


if __name__ == "__main__":
    unittest.main()
