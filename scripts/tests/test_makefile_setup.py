# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Unit tests for `make setup` secret generation in Makefile (#2073)."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent


def _read_env_value(env_path: Path, key: str) -> str:
    value = ""
    prefix = f"{key}="
    for line in env_path.read_text(encoding="utf-8").splitlines():
        if line.startswith(prefix):
            value = line[len(prefix) :]
    return value


class TestMakefileSetup(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.workdir = Path(self._tmp.name)
        shutil.copy2(REPO_ROOT / "Makefile", self.workdir / "Makefile")
        shutil.copy2(REPO_ROOT / ".env.example", self.workdir / ".env.example")
        # `make setup` delegates secret generation to scripts/env_bootstrap.sh
        # (#2127) — the harness copies it into the temp tree too.
        (self.workdir / "scripts").mkdir()
        shutil.copy2(
            REPO_ROOT / "scripts" / "env_bootstrap.sh",
            self.workdir / "scripts" / "env_bootstrap.sh",
        )
        shutil.copy2(
            REPO_ROOT / "scripts" / "check_dev_permissions.sh",
            self.workdir / "scripts" / "check_dev_permissions.sh",
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _run_setup(self) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["make", "-C", str(self.workdir), "setup"],
            capture_output=True,
            text=True,
            check=True,
        )

    def test_fresh_setup_populates_internal_secret(self) -> None:
        self._run_setup()
        env_path = self.workdir / ".env"
        self.assertTrue(env_path.is_file())
        self.assertTrue(_read_env_value(env_path, "INTERNAL_SECRET"))
        self.assertTrue(_read_env_value(env_path, "POSTGRES_PASSWORD"))
        self.assertTrue(_read_env_value(env_path, "INTERNAL_API_TOKEN"))

    def test_setup_uncomments_and_populates_commented_internal_secret(self) -> None:
        env_path = self.workdir / ".env"
        env_path.write_text(
            "POSTGRES_PASSWORD=existing\n"
            "#INTERNAL_SECRET=\n"
            "INTERNAL_API_TOKEN=existing\n",
            encoding="utf-8",
        )
        self._run_setup()
        secret = _read_env_value(env_path, "INTERNAL_SECRET")
        self.assertTrue(secret)
        self.assertNotIn("#INTERNAL_SECRET=", env_path.read_text(encoding="utf-8"))

    def test_setup_appends_missing_internal_secret(self) -> None:
        env_path = self.workdir / ".env"
        env_path.write_text(
            "POSTGRES_PASSWORD=existing\nINTERNAL_API_TOKEN=existing\n",
            encoding="utf-8",
        )
        self._run_setup()
        self.assertTrue(_read_env_value(env_path, "INTERNAL_SECRET"))

    def test_setup_preserves_existing_internal_secret(self) -> None:
        env_path = self.workdir / ".env"
        env_path.write_text(
            "POSTGRES_PASSWORD=existing\n"
            "INTERNAL_SECRET=keep-this-value\n"
            "INTERNAL_API_TOKEN=existing\n",
            encoding="utf-8",
        )
        self._run_setup()
        self.assertEqual(
            _read_env_value(env_path, "INTERNAL_SECRET"), "keep-this-value"
        )


if __name__ == "__main__":
    unittest.main()
