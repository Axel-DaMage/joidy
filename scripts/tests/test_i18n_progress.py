# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Unit tests for scripts/i18n_progress.py (#2650)."""

from __future__ import annotations

import contextlib
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS_DIR = Path(__file__).resolve().parent.parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import i18n_progress  # noqa: E402


def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _write_json(path: Path, data: dict) -> None:
    _write(path, json.dumps(data))


class TestFlatten(unittest.TestCase):
    def test_leaf_count_matches_check_i18n_rule(self) -> None:
        flat = i18n_progress._flatten({"a": {"b": "x", "c": ["y", "z"]}, "d": 1})
        self.assertEqual(flat, {"a.b": "x", "a.c": ["y", "z"], "d": 1})

    def test_empty_catalog(self) -> None:
        self.assertEqual(i18n_progress._flatten({}), {})


class TestCollectReport(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.locales = self.root / "frontend" / "src" / "locales"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _catalogs(self, per_locale: dict[str, dict]) -> None:
        for lang, data in per_locale.items():
            _write_json(self.locales / lang / "common.json", data)

    def _report(self) -> dict:
        return i18n_progress.collect_report(locales_dir=self.locales, repo_root=self.root)

    def test_identical_values_count_as_untranslated_proxy(self) -> None:
        self._catalogs(
            {
                "en": {"save": "Save", "brand": "GitHub", "hint": "Press Ctrl+N"},
                "es": {"save": "Guardar", "brand": "GitHub", "hint": "Press Ctrl+N"},
            }
        )
        es = next(r for r in self._report()["locales"] if r["locale"] == "es")
        self.assertEqual(es["leaf_keys"], 3)
        self.assertEqual(es["translated"], 1)
        self.assertEqual(es["untranslated_proxy"], 2)
        self.assertAlmostEqual(es["translated_pct"], 100 / 3)

    def test_fully_translated_locale(self) -> None:
        self._catalogs(
            {
                "en": {"a": "x", "b": "y"},
                "es": {"a": "equis", "b": "y griega"},
            }
        )
        es = next(r for r in self._report()["locales"] if r["locale"] == "es")
        self.assertEqual(es["translated_pct"], 100.0)
        self.assertEqual(es["untranslated_proxy"], 0)

    def test_source_locale_row_is_flagged(self) -> None:
        self._catalogs({"en": {"a": "x"}, "es": {"a": "equis"}})
        en = next(r for r in self._report()["locales"] if r["locale"] == "en")
        self.assertTrue(en["is_source"])
        self.assertIsNone(en["translated_pct"])

    def test_missing_source_catalog_degrades_gracefully(self) -> None:
        self._catalogs({"es": {"a": "equis"}})
        report = self._report()
        es = report["locales"][0]
        self.assertIsNone(es["translated_pct"])
        self.assertIsNone(es["translated"])
        self.assertIsNone(report["source_last_commit"])

    def test_missing_keys_are_counted(self) -> None:
        self._catalogs({"en": {"a": "x", "b": "y"}, "es": {"a": "equis"}})
        es = next(r for r in self._report()["locales"] if r["locale"] == "es")
        self.assertEqual(es["missing_keys"], 1)

    def test_extra_keys_not_counted_as_untranslated(self) -> None:
        self._catalogs({"en": {"a": "x"}, "es": {"a": "equis", "extra": "mas"}})
        es = next(r for r in self._report()["locales"] if r["locale"] == "es")
        self.assertEqual(es["translated"], 1)
        self.assertEqual(es["untranslated_proxy"], 0)

    def test_status_from_registry(self) -> None:
        self._catalogs({"en": {"a": "x"}, "es": {"a": "equis"}, "pt": {"a": "equis"}})
        _write(
            self.locales / "registry.ts",
            "export const LOCALE_REGISTRY = [\n"
            "  { code: 'es', label: 'Español', status: 'beta' },\n"
            "  { code: 'en', label: 'English' },\n"
            "] as const;\n",
        )
        rows = {r["locale"]: r for r in self._report()["locales"]}
        self.assertEqual(rows["es"]["status"], "beta")
        self.assertEqual(rows["en"]["status"], "unknown")
        self.assertEqual(rows["pt"]["status"], "unknown")

    def test_no_git_metadata_yields_na(self) -> None:
        # tmp dir is not a git repo → freshness must degrade, not fail.
        self._catalogs({"en": {"a": "x"}, "es": {"a": "equis"}})
        report = self._report()
        for row in report["locales"]:
            self.assertIsNone(row["last_commit"])

    def test_empty_locales_dir(self) -> None:
        self.locales.mkdir(parents=True)
        report = self._report()
        self.assertEqual(report["locales"], [])


@unittest.skipUnless(shutil.which("git"), "git binary required")
class TestGitFreshness(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _git(self, *args: str) -> None:
        subprocess.run(["git", "-C", str(self.root), *args], check=True, capture_output=True)

    def test_last_commit_date(self) -> None:
        rel = "frontend/src/locales/en/common.json"
        _write_json(self.root / rel, {"a": "x"})
        self._git("init", "-q")
        self._git("add", rel)
        self._git(
            "-c",
            "user.name=test",
            "-c",
            "user.email=t@t",
            "commit",
            "-q",
            "-m",
            "init",
        )
        stamp = i18n_progress.git_last_commit(self.root, rel)
        self.assertIsNotNone(stamp)
        self.assertRegex(stamp, r"^\d{4}-\d{2}-\d{2}T")

    def test_untracked_path_returns_none(self) -> None:
        self._git("init", "-q")
        self.assertIsNone(i18n_progress.git_last_commit(self.root, "frontend/src/locales/en/common.json"))


class TestRendering(unittest.TestCase):
    def _report(self) -> dict:
        return {
            "source_locale": "en",
            "source_catalog": "frontend/src/locales/en/common.json",
            "source_last_commit": "2026-01-01T00:00:00+00:00",
            "locales": [
                {
                    "locale": "en",
                    "is_source": True,
                    "status": "unknown",
                    "leaf_keys": 2,
                    "translated": None,
                    "untranslated_proxy": None,
                    "translated_pct": None,
                    "missing_keys": None,
                    "last_commit": "2026-01-01T00:00:00+00:00",
                },
                {
                    "locale": "es",
                    "is_source": False,
                    "status": "beta",
                    "leaf_keys": 2,
                    "translated": 1,
                    "untranslated_proxy": 1,
                    "translated_pct": 50.0,
                    "missing_keys": 0,
                    "last_commit": None,
                },
            ],
        }

    def test_markdown_table(self) -> None:
        table = i18n_progress.render_markdown(self._report())
        self.assertIn("| Locale | Status | Leaf keys |", table)
        self.assertIn("| en | unknown | 2 |", table)
        self.assertIn("| es | beta | 2 | 1 | 1 | 50.0% | n/a |", table)
        self.assertIn("source", table)

    def test_main_json_emits_parseable_payload(self) -> None:
        out = io.StringIO()
        with mock.patch.object(i18n_progress, "collect_report", return_value=self._report()):
            with contextlib.redirect_stdout(out):
                self.assertEqual(i18n_progress.main(["--json"]), 0)
        payload = json.loads(out.getvalue())
        self.assertEqual(payload["source_locale"], "en")
        self.assertEqual(len(payload["locales"]), 2)

    def test_snapshot_writes_markdown_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "docs" / "i18n-status.md"
            with mock.patch.object(i18n_progress, "collect_report", return_value=self._report()):
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(i18n_progress.main(["--snapshot", str(target)]), 0)
            body = target.read_text(encoding="utf-8")
            self.assertIn("| es | beta | 2 | 1 | 1 | 50.0% | n/a |", body)
            self.assertIn("check_i18n.py", body)


if __name__ == "__main__":
    unittest.main()
