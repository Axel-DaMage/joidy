# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Unit tests for scripts/check_i18n.py (#2119)."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import check_i18n  # noqa: E402


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


class TestCheckI18n(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.locales = self.root / "frontend" / "src" / "locales"
        self.src = self.root / "frontend" / "src"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _catalogs(self, en: dict, es: dict) -> None:
        _write_json(self.locales / "en" / "common.json", en)
        _write_json(self.locales / "es" / "common.json", es)

    def test_parity_passes(self) -> None:
        self._catalogs({"a": {"b": "x"}}, {"a": {"b": "y"}})
        self.assertEqual(check_i18n.check_parity(self.locales), [])

    def test_parity_drift_fails(self) -> None:
        self._catalogs({"a": {"b": "x", "c": "x"}}, {"a": {"b": "y"}})
        failures = check_i18n.check_parity(self.locales)
        self.assertTrue(any("a.c" in f for f in failures))

    def test_literal_reference_not_orphan(self) -> None:
        self._catalogs({"nav": {"notes": "x"}}, {"nav": {"notes": "y"}})
        _write(self.src / "routes" / "+page.svelte", "<p>{$t('nav.notes')}</p>")
        self.assertEqual(check_i18n.find_orphans(self.locales, self.src), set())

    def test_unreferenced_key_is_orphan(self) -> None:
        self._catalogs({"nav": {"dead": "x"}}, {"nav": {"dead": "y"}})
        _write(self.src / "routes" / "+page.svelte", "<p>{$t('nav.notes')}</p>")
        self.assertEqual(check_i18n.find_orphans(self.locales, self.src), {"nav.dead"})

    def test_template_prefix_counts_as_reference(self) -> None:
        self._catalogs({"a": {"range90": "x", "range365": "z"}}, {"a": {"range90": "y", "range365": "w"}})
        _write(self.src / "x.ts", "label: $t(`a.range${r}`),")
        self.assertEqual(check_i18n.find_orphans(self.locales, self.src), set())

    def test_concat_prefix_counts_as_reference(self) -> None:
        self._catalogs({"items": {"one": "x"}}, {"items": {"one": "y"}})
        _write(self.src / "x.ts", "label: $_('items.' + kind),")
        self.assertEqual(check_i18n.find_orphans(self.locales, self.src), set())

    def test_digit_segments_are_literals(self) -> None:
        self._catalogs({"a": {"rate30d": "x"}}, {"a": {"rate30d": "y"}})
        _write(self.src / "x.svelte", "<span>{$t('a.rate30d')}</span>")
        self.assertEqual(check_i18n.find_orphans(self.locales, self.src), set())

    def test_new_orphan_fails_then_baselines(self) -> None:
        self._catalogs({"nav": {"dead": "x"}}, {"nav": {"dead": "y"}})
        baseline = self.root / "scripts" / "i18n_baseline.txt"
        self.assertEqual(check_i18n.run_checks(self.root, baseline_file=baseline), 1)
        self.assertEqual(check_i18n.run_checks(self.root, baseline_file=baseline, update=True), 0)
        self.assertEqual(check_i18n.run_checks(self.root, baseline_file=baseline), 0)

    def test_stale_baseline_fails(self) -> None:
        self._catalogs({"nav": {"used": "x"}}, {"nav": {"used": "y"}})
        _write(self.src / "x.svelte", "{$t('nav.used')}")
        baseline = self.root / "scripts" / "i18n_baseline.txt"
        _write(baseline, "orphan nav.used\n")
        self.assertEqual(check_i18n.run_checks(self.root, baseline_file=baseline), 1)


if __name__ == "__main__":
    unittest.main()
