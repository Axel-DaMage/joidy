# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Unit tests for scripts/check_docs.py (#2000)."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import check_docs  # noqa: E402


def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


class TestCheckDocs(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        _write(self.root / "scripts" / "docs_baseline.txt", "")
        _write(self.root / "scripts" / "docs_env_allowlist.txt", "")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_valid_links_and_paths_pass(self) -> None:
        _write(self.root / "api" / "routers" / "notes.py", "")
        _write(self.root / "frontend" / "src" / "lib" / "components" / "Card.svelte", "")
        _write(self.root / "frontend" / "src" / "routes" / "notes" / "+page.svelte", "")
        _write(self.root / "docs" / "other.md", "# Other\n")
        _write(
            self.root / "docs" / "guide.md",
            "\n".join(
                [
                    "See [Other](other.md#section) and [External](https://example.com/nope).",
                    "Backend: `api/routers/notes.py:12`",
                    "Component: components/Card.svelte",
                    "Route: `routes/notes/+page.svelte`",
                    "```markdown",
                    "Broken inside fence: [missing](does-not-exist.md) `api/fake.py` components/Ghost.svelte",
                    "```",
                    "Placeholder ignored: `api/routers/<name>.py` and `docs/*.md`",
                    "Generated dir ignored: `frontend/.svelte-kit` and `frontend/.svelte-kit/env.d.ts`",
                ]
            )
            + "\n",
        )

        findings, valid = check_docs.check_doc_references(self.root)
        self.assertEqual(findings, {})
        self.assertEqual(valid, 4)

    def test_broken_links_and_paths_detected(self) -> None:
        _write(
            self.root / "docs" / "broken.md",
            "\n".join(
                [
                    "Bad link: [Missing](missing.md)",
                    "Bad repo path: `api/does_not_exist.py`",
                    "Bad component: | X | components/Ghost.svelte |",
                    "Bad route: `routes/missing/+page.svelte`",
                ]
            )
            + "\n",
        )
        _write(self.root / "AGENTS.md", "Dead script: `scripts/nope.py`\n")

        findings, _ = check_docs.check_doc_references(self.root)
        self.assertEqual(
            set(findings),
            {
                "link docs/broken.md -> missing.md",
                "path docs/broken.md -> api/does_not_exist.py",
                "path docs/broken.md -> components/Ghost.svelte",
                "path docs/broken.md -> routes/missing/+page.svelte",
                "path AGENTS.md -> scripts/nope.py",
            },
        )
        self.assertEqual(findings["link docs/broken.md -> missing.md"], [1])

    def test_root_level_markdown_scanned(self) -> None:
        _write(self.root / "docs" / "ok.md", "# OK\n")
        _write(self.root / "docs" / "sub" / "nested.md", "Fine\n")
        _write(self.root / "README.md", "Broken: [Missing](missing.md)\n")
        _write(self.root / "CONTRIBUTING.md", "Dead path: `api/nope.py`\n")

        files = {p.relative_to(self.root).as_posix() for p in check_docs._doc_files(self.root)}
        self.assertEqual(
            files,
            {"docs/ok.md", "docs/sub/nested.md", "README.md", "CONTRIBUTING.md"},
        )

        findings, _ = check_docs.check_doc_references(self.root)
        self.assertEqual(
            set(findings),
            {
                "link README.md -> missing.md",
                "path CONTRIBUTING.md -> api/nope.py",
            },
        )

    def test_env_coverage_and_allowlist(self) -> None:
        _write(
            self.root / ".env.example",
            "\n".join(
                [
                    "# Comment line",
                    "DOCUMENTED_VAR=1",
                    "#COMMENTED_DOC=2",
                    "MISSING_VAR=3",
                    "#INTERNAL_KNOB=4",
                ]
            )
            + "\n",
        )
        _write(
            self.root / "docs" / "configuration.md",
            "Configure `DOCUMENTED_VAR` and `COMMENTED_DOC`.\n",
        )
        _write(self.root / "scripts" / "docs_env_allowlist.txt", "INTERNAL_KNOB # dev only\n")

        missing, total = check_docs.check_env_coverage(self.root)
        self.assertEqual(total, 4)
        self.assertEqual(missing, ["env MISSING_VAR"])

    def test_locale_parity(self) -> None:
        _write(
            self.root / "frontend" / "src" / "locales" / "en" / "common.json",
            json.dumps({"nav": {"home": "Home", "onlyEn": "Only EN"}}),
        )
        _write(
            self.root / "frontend" / "src" / "locales" / "es" / "common.json",
            json.dumps({"nav": {"home": "Inicio", "onlyEs": "Solo ES"}}),
        )

        failures, count = check_docs.check_locale_parity(self.root)
        self.assertEqual(count, 2)
        self.assertEqual(len(failures), 2)
        self.assertIn("nav.onlyEn", failures[0])
        self.assertIn("nav.onlyEs", failures[1])

    def test_schema_coverage_warn_only(self) -> None:
        _write(
            self.root / "api" / "models" / "note.py",
            'class Note:\n    __tablename__ = "notes"\nclass Secret:\n    __tablename__ = "secret_items"\n',
        )
        _write(self.root / "docs" / "database.md", "Table `notes` stores user notes.\n")

        missing, total = check_docs.check_schema_coverage(self.root)
        self.assertEqual(total, 2)
        self.assertEqual(missing, ["secret_items"])
        # Schema warnings never fail run_checks
        self.assertEqual(check_docs.run_checks(self.root), 0)

    def test_inventory_counts(self) -> None:
        _write(self.root / "api" / "routers" / "__init__.py", "")
        _write(self.root / "api" / "routers" / "a.py", "")
        _write(self.root / "api" / "routers" / "integrations" / "__init__.py", "")
        _write(self.root / "api" / "routers" / "integrations" / "b.py", "")
        _write(self.root / "api" / "services" / "s.py", "")
        _write(
            self.root / "api" / "models" / "m.py",
            '__tablename__ = "t1"\n__tablename__ = "t2"\n',
        )
        _write(self.root / "api" / "alembic" / "versions" / "r1.py", "")
        _write(self.root / "api" / "tests" / "test_x.py", "")
        _write(
            self.root / "api" / "main.py",
            "app.include_router(x)\napp.include_router(y)\n",
        )
        _write(
            self.root / "AGENTS.md",
            "1 HTTP routers plus 1 more under `routers/integrations/`\n"
            "1 business logic + DB service modules\n"
            "1 migration files\n"
            "1 test files\n",
        )
        _write(
            self.root / "docs" / "architecture.md",
            "2 módulos de routers (1 en `api/routers/` + 1 en `api/routers/integrations/`)\n"
            "2 sitios de llamada `app.include_router(...)`\n"
            "```\n# 1 routers + 1 de integraciones\n```\n"
            "1 módulos de lógica de negocio\n"
            "1 módulos SQLAlchemy ORM (2 tablas)\n",
        )
        _write(self.root / "docs" / "database.md", "**2 tablas con modelo ORM**\n")

        self.assertEqual(check_docs.check_inventory_counts(self.root), [])

        # A stale documented count is a strict failure
        _write(self.root / "AGENTS.md", "9 HTTP routers\n")
        failures = check_docs.check_inventory_counts(self.root)
        self.assertEqual(len(failures), 1)
        self.assertIn("AGENTS.md:1", failures[0])

        # Removing the volatile number entirely is an allowed resolution
        _write(self.root / "AGENTS.md", "Routers live under api/routers/.\n")
        self.assertEqual(check_docs.check_inventory_counts(self.root), [])
        self.assertEqual(check_docs.run_checks(self.root), 0)

    def test_ratchet_grow_shrink_and_update(self) -> None:
        _write(self.root / "docs" / "doc.md", "Broken: `api/missing.py`\n")

        # Unbaselined drift fails, and --update refuses to admit new drift into an existing baseline
        self.assertEqual(check_docs.run_checks(self.root), 1)
        self.assertEqual(check_docs.run_checks(self.root, update=True), 1)

        # Initializing a fresh baseline pins pre-existing debt, then check passes
        (self.root / "scripts" / "docs_baseline.txt").unlink()
        self.assertEqual(check_docs.run_checks(self.root, update=True), 0)
        self.assertEqual(check_docs.run_checks(self.root), 0)

        # Fixing the drift makes the baseline stale -> fails until --update
        _write(self.root / "api" / "missing.py", "")
        self.assertEqual(check_docs.run_checks(self.root), 1)

        # Tightening with --update makes it pass again
        self.assertEqual(check_docs.run_checks(self.root, update=True), 0)
        self.assertEqual(check_docs.run_checks(self.root), 0)

    def test_baseline_preserves_link_fragments(self) -> None:
        _write(self.root / "docs" / "doc.md", "Broken: [Missing](missing.md#section)\n")
        (self.root / "scripts" / "docs_baseline.txt").unlink()

        self.assertEqual(check_docs.run_checks(self.root, update=True), 0)
        self.assertEqual(check_docs.run_checks(self.root), 0)


if __name__ == "__main__":
    unittest.main()
