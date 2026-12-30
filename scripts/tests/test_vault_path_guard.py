# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Unit tests for scripts/vault_path_guard.sh (#2260)."""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
GUARD = REPO_ROOT / "scripts" / "vault_path_guard.sh"
PLACEHOLDER = "~/Documentos/notas/mi-vault"


class TestVaultPathGuard(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.home = Path(self._tmp.name) / "home"
        self.home.mkdir()
        self.fallback = Path(self._tmp.name) / "internal-vault"
        self.fallback.mkdir()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def run_guard(self, raw: str, fallback: str | None = None) -> subprocess.CompletedProcess[str]:
        env = dict(os.environ)
        env["HOME"] = str(self.home)
        args = ["bash", str(GUARD), raw]
        if fallback is not None:
            args.append(fallback)
        return subprocess.run(args, capture_output=True, text=True, env=env, check=False)

    def test_empty_value_passes_through(self) -> None:
        proc = self.run_guard("")
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout.strip(), "")

    def test_existing_absolute_dir_is_returned(self) -> None:
        vault = self.home / "MiVault"
        vault.mkdir()
        proc = self.run_guard(str(vault))
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout.strip(), str(vault))

    def test_tilde_is_expanded(self) -> None:
        vault = self.home / "Vault"
        vault.mkdir()
        proc = self.run_guard("~/Vault")
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout.strip(), str(vault))

    def test_missing_custom_path_fails_with_candidates(self) -> None:
        vault = self.home / "Documents" / "Notas" / "RealVault"
        (vault / ".obsidian").mkdir(parents=True)
        proc = self.run_guard("~/Documentos/notas/mi-vault-x")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("does not exist", proc.stderr)
        self.assertIn("~/Documents/Notas/RealVault", proc.stderr)

    def test_missing_custom_path_without_candidates(self) -> None:
        proc = self.run_guard(str(self.home / "nope" / "vault"))
        self.assertEqual(proc.returncode, 1)
        self.assertIn("does not exist", proc.stderr)
        self.assertNotIn("candidates found", proc.stderr)

    def test_placeholder_falls_back_to_internal_vault(self) -> None:
        proc = self.run_guard(PLACEHOLDER, str(self.fallback))
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout.strip(), str(self.fallback))
        self.assertIn("placeholder", proc.stderr)

    def test_legacy_placeholder_falls_back_to_internal_vault(self) -> None:
        proc = self.run_guard("/path/to/your/obsidian/vault", str(self.fallback))
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout.strip(), str(self.fallback))
        self.assertIn("placeholder", proc.stderr)

    def test_placeholder_with_real_dir_wins(self) -> None:
        real = self.home / "Documentos" / "notas" / "mi-vault"
        (real / ".obsidian").mkdir(parents=True)
        proc = self.run_guard(PLACEHOLDER, str(self.fallback))
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout.strip(), str(real))
        self.assertNotIn("placeholder", proc.stderr)

    def test_placeholder_with_empty_dir_falls_back(self) -> None:
        # An empty dir at the placeholder path is almost certainly a tree
        # Docker already fabricated — keep using the internal vault (#2260).
        fabricated = self.home / "Documentos" / "notas" / "mi-vault"
        fabricated.mkdir(parents=True)
        proc = self.run_guard(PLACEHOLDER, str(self.fallback))
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout.strip(), str(self.fallback))
        self.assertIn("empty directory", proc.stderr)

    def test_file_instead_of_dir_fails(self) -> None:
        target = self.home / "not-a-dir"
        target.write_text("x", encoding="utf-8")
        proc = self.run_guard(str(target))
        self.assertEqual(proc.returncode, 1)


if __name__ == "__main__":
    unittest.main()
