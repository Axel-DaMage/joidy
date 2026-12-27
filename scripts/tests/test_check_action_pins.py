# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Unit tests for scripts/check_action_pins.py (#2131)."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import check_action_pins  # noqa: E402

SHA = "a" * 40


def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _workflow(name: str = "w.yml") -> str:
    return f".github/workflows/{name}"


class TestCheckActionPins(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_sha_pinned_with_comment_passes(self) -> None:
        _write(self.root / _workflow(), f"""\
name: w
on: pull_request
permissions:
  contents: read
jobs:
  j:
    steps:
      - uses: actions/checkout@{SHA} # v7.0.1
""")
        self.assertEqual(check_action_pins.check(self.root), [])

    def test_floating_tag_fails(self) -> None:
        _write(self.root / _workflow(), """\
name: w
on: pull_request
permissions:
  contents: read
jobs:
  j:
    steps:
      - uses: actions/checkout@v7
""")
        failures = check_action_pins.check(self.root)
        self.assertTrue(any("not pinned to a full 40-char" in f for f in failures))

    def test_sha_without_version_comment_fails(self) -> None:
        _write(self.root / _workflow(), f"""\
name: w
on: pull_request
permissions:
  contents: read
jobs:
  j:
    steps:
      - uses: actions/checkout@{SHA}
""")
        failures = check_action_pins.check(self.root)
        self.assertTrue(any("version" in f and "comment" in f for f in failures))

    def test_local_action_exempt(self) -> None:
        _write(self.root / _workflow(), """\
name: w
on: pull_request
permissions:
  contents: read
jobs:
  j:
    steps:
      - uses: ./.github/actions/boot-joidy-stack
""")
        self.assertEqual(check_action_pins.check(self.root), [])

    def test_missing_permissions_block_fails(self) -> None:
        _write(self.root / _workflow(), f"""\
name: w
on: pull_request
jobs:
  j:
    steps:
      - uses: actions/checkout@{SHA} # v7.0.1
""")
        failures = check_action_pins.check(self.root)
        self.assertTrue(any("permissions" in f for f in failures))

    def test_write_all_banned(self) -> None:
        _write(self.root / _workflow(), f"""\
name: w
on: pull_request
permissions: write-all
jobs:
  j:
    steps:
      - uses: actions/checkout@{SHA} # v7.0.1
""")
        failures = check_action_pins.check(self.root)
        self.assertTrue(any("write-all" in f for f in failures))

    def test_composite_action_files_scanned(self) -> None:
        _write(self.root / ".github/actions/x/action.yml", """\
name: x
runs:
  using: composite
  steps:
    - uses: docker/build-push-action@v7
""")
        _write(self.root / _workflow(), f"""\
name: w
on: pull_request
permissions:
  contents: read
jobs:
  j:
    steps:
      - uses: actions/checkout@{SHA} # v7.0.1
""")
        failures = check_action_pins.check(self.root)
        self.assertTrue(any("build-push-action" in f for f in failures))

    def test_current_repo_tree_is_clean(self) -> None:
        repo_root = Path(__file__).resolve().parents[2]
        if (repo_root / ".github" / "workflows").exists():
            self.assertEqual(check_action_pins.check(repo_root), [])


if __name__ == "__main__":
    unittest.main()
