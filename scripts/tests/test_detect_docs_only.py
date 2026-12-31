# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Unit tests for .github/actions/detect-docs-only/detect.sh (#2031)."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
SCRIPT = REPO_ROOT / ".github/actions/detect-docs-only/detect.sh"

# Stands in for `gh api`: serves the fixture for the endpoint through the
# real --jq expression, and logs the call.
FAKE_GH = """#!/usr/bin/env bash
echo "$*" >> "$FIXTURES/calls"
case "$*" in
  *"/compare/"*) fixture=compare ;;
  *"/runs"*) fixture=runs ;;
esac
[ -f "$FIXTURES/$fixture.json" ] || exit 1
jq -r "${@: -1}" "$FIXTURES/$fixture.json"
"""


class TestDetectDocsOnly(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
        gh = self.dir / "gh"
        gh.write_text(FAKE_GH, encoding="utf-8")
        gh.chmod(0o755)

    def _detect(
        self,
        files: list[str | dict[str, str]] | None,
        event: str = "pull_request",
        status: str = "ahead",
        last_green: str | None = "green",
    ) -> dict[str, str]:
        for name in ("compare.json", "runs.json", "calls", "output"):
            (self.dir / name).unlink(missing_ok=True)
        if files is not None:
            entries = [{"filename": f} if isinstance(f, str) else f for f in files]
            (self.dir / "compare.json").write_text(json.dumps({"status": status, "files": entries}))
        runs = [{"head_sha": last_green}] if last_green else []
        (self.dir / "runs.json").write_text(json.dumps({"workflow_runs": runs}))
        output = self.dir / "output"
        subprocess.run(
            ["bash", str(SCRIPT)],
            check=True,
            capture_output=True,
            env={
                "PATH": f"{self.dir}{os.pathsep}{os.environ['PATH']}",
                "FIXTURES": str(self.dir),
                "GITHUB_OUTPUT": str(output),
                "GITHUB_EVENT_NAME": event,
                "GITHUB_REPOSITORY": "o/r",
                "GITHUB_REF_NAME": "development",
                "GITHUB_SHA": "head",
                "GITHUB_WORKFLOW_REF": "o/r/.github/workflows/codeql.yml@refs/heads/development",
                "PR_BASE_SHA": "prbase",
                "PR_HEAD_SHA": "prhead",
            },
        )
        return dict(line.split("=", 1) for line in output.read_text().splitlines())

    def _calls(self) -> str:
        return (self.dir / "calls").read_text()

    def test_docs_and_metadata_paths(self) -> None:
        for path in (
            "README.md",
            "docs/adr/img.png",
            "api/README.md",
            "LICENSE",
            "LICENSES/MIT.txt",
            ".github/CODEOWNERS",
            ".github/PULL_REQUEST_TEMPLATE.md",
            ".gitignore",
            ".mailmap",
            ".editorconfig",
            ".trivyignore",
            ".pre-commit-config.yaml",
            "REUSE.toml",
            ".reuse/dep5",
        ):
            with self.subTest(path=path):
                self.assertEqual(self._detect([path])["docs_only"], "true")

    def test_other_paths_need_full_ci(self) -> None:
        for path in (
            "api/main.py",
            "frontend/src/docs/x.ts",
            "scripts/lint.sh",
            "VERSION",
            ".env.example",
            ".github/dependabot.yml",
            ".github/workflows/ci.yml",
            # Distribution artifact, not docs — dist-smoke.yml is the gate (#2327).
            "aur/PKGBUILD",
            ".github/workflows/README.md",
            ".github/actions/detect-docs-only/detect.sh",
        ):
            with self.subTest(path=path):
                self.assertEqual(self._detect(["README.md", path])["docs_only"], "false")

    def test_renaming_code_into_docs_is_not_docs_only(self) -> None:
        renamed = {"filename": "docs/main.md", "previous_filename": "api/main.py"}
        self.assertEqual(self._detect([renamed])["docs_only"], "false")

    def test_unknown_diff_fails_open(self) -> None:
        self.assertEqual(self._detect(None)["docs_only"], "false")
        self.assertEqual(self._detect([])["docs_only"], "false")
        self.assertEqual(self._detect(["README.md"] * 300)["docs_only"], "false")

    def test_pull_request_accepts_diverged_base(self) -> None:
        result = self._detect(["README.md"], status="diverged")
        self.assertEqual(result, {"docs_only": "true", "base": "prbase"})
        self.assertIn("compare/prbase...prhead", self._calls())

    def test_push_compares_against_last_green_run(self) -> None:
        result = self._detect(["README.md"], event="push")
        self.assertEqual(result, {"docs_only": "true", "base": "green"})
        self.assertIn("workflows/codeql.yml/runs", self._calls())
        self.assertIn("compare/green...head", self._calls())

    def test_push_without_usable_base_needs_full_ci(self) -> None:
        self.assertEqual(self._detect(["README.md"], event="push", last_green=None)["docs_only"], "false")
        self.assertEqual(self._detect(["README.md"], event="push", status="diverged")["docs_only"], "false")

    def test_schedule_needs_full_ci(self) -> None:
        self.assertEqual(self._detect(["README.md"], event="schedule")["docs_only"], "false")


if __name__ == "__main__":
    unittest.main()
